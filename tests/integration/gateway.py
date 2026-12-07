"""Narrow, observable corrections for the pinned AWS Emulator transport."""
import http.server
import json
import re
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET

from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.exceptions import ClientError

from lab import ACCOUNT, REGION


def start_gateway(lab):
    tls = ssl.create_default_context(cafile=str(lab.ca))
    group_file = lab.private / 'mount-target-groups.json'
    mount_groups = json.loads(group_file.read_text()) if group_file.exists() else {}
    normalized = []
    lab.started_projects = []
    lock = threading.Lock()

    def record(action, **detail):
        with lock:
            normalized.append({'action': action, **detail})
            (lab.logs / 'transport-corrections.json').write_text(json.dumps(normalized, indent=2))

    class Gateway(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.forward()

        def do_PUT(self):
            self.forward()

        def do_DELETE(self):
            self.forward()

        def do_POST(self):
            self.forward()

        def do_HEAD(self):
            self.forward()

        def forward(self):
            body = self.rfile.read(int(self.headers.get('Content-Length', '0')))
            original = body
            authorization = self.headers.get('Authorization', '')
            match = re.search(r'Credential=[^/]+/[^/]+/([^/]+)/([^/]+)/aws4_request', authorization)
            region, service = match.groups() if match else (REGION, '')
            target = self.headers.get('X-Amz-Target', '')
            fields = urllib.parse.parse_qs(body.decode(errors='replace')) if service in ['ec2', 'elasticloadbalancing'] else {}
            action = fields.get('Action', [''])[0]
            if action in ['RevokeSecurityGroupIngress', 'RevokeSecurityGroupEgress']:
                for key, value in list(fields.items()):
                    if key.endswith('.IpProtocol') and value == ['-1']:
                        prefix = key.rsplit('.', 1)[0]
                        fields.pop(prefix + '.FromPort', None)
                        fields.pop(prefix + '.ToPort', None)
                body = urllib.parse.urlencode(fields, doseq=True).encode()
            if action == 'RunInstances' and not fields.get('Placement.AvailabilityZone', [''])[0]:
                subnet_id = next((value[0] for key, value in fields.items()
                                  if key == 'SubnetId' or key.endswith('.SubnetId')), None)
                if subnet_id:
                    subnet = lab.client('ec2').describe_subnets(SubnetIds=[subnet_id])['Subnets'][0]
                    fields['Placement.AvailabilityZone'] = [subnet['AvailabilityZone']]
                    body = urllib.parse.urlencode(fields, doseq=True).encode()
            if target == 'CodeBuild_20161006.DeleteProject':
                data = json.loads(body)
                name = data.get('name', '')
                prefix = f'arn:aws:codebuild:{REGION}:{ACCOUNT}:project/'
                if name.startswith(prefix):
                    data['name'] = name[len(prefix):]
                    body = json.dumps(data).encode()
                    record('DeleteProject', normalization='local project ARN to name')
            headers = {k: v for k, v in self.headers.items()
                       if k.lower() not in ['connection', 'content-length', 'transfer-encoding']}
            url = 'https://127.0.0.1:9297' + self.path
            if body != original:
                for key in list(headers):
                    if key.lower() in ['authorization', 'host', 'x-amz-date', 'x-amz-security-token', 'x-amz-content-sha256']:
                        del headers[key]
                signed = AWSRequest(method=self.command, url=url, data=body, headers=headers)
                SigV4Auth(lab.session.get_credentials().get_frozen_credentials(), service, region).add_auth(signed)
                headers = dict(signed.headers)
                record(action or target, normalization='documented request-field correction')
            request = urllib.request.Request(url, data=body if self.command not in ['GET', 'HEAD'] else None,
                                             headers=headers, method=self.command)
            try:
                response = urllib.request.urlopen(request, context=tls, timeout=60)
            except urllib.error.HTTPError as exc:
                response = exc
            payload = response.read()
            status = response.status
            content_type = response.headers.get('Content-Type', 'application/json')
            if target == 'CodeBuild_20161006.StartBuild' and status == 200:
                lab.started_projects.append(json.loads(original)['projectName'])
            if service == 'ec2' and status == 200 and action in ['AttachVolume', 'DetachVolume']:
                callback = getattr(lab, 'block_attachment', None)
                if callback:
                    callback(action, {key: value[0] for key, value in fields.items()})
            if service == 'elasticfilesystem':
                if self.command == 'POST' and self.path.endswith('/mount-targets') and status < 300:
                    created = json.loads(payload)
                    with lock:
                        mount_groups[created['MountTargetId']] = json.loads(original).get('SecurityGroups', [])
                        group_file.write_text(json.dumps(mount_groups))
                lookup = re.fullmatch(r'/2015-02-01/mount-targets/([^/]+)/security-groups', self.path)
                if lookup and self.command == 'GET' and status >= 400 and lookup[1] in mount_groups:
                    payload = json.dumps({'SecurityGroups': mount_groups[lookup[1]]}).encode()
                    status = 200
                    record('DescribeMountTargetSecurityGroups', source='groups from successful CreateMountTarget')
            if service == 'elasticloadbalancing' and status == 200 and action in ['CreateLoadBalancer', 'DescribeLoadBalancers']:
                xml = ET.fromstring(payload)
                for member in xml.findall('.//{*}LoadBalancers/{*}member'):
                    dns, name = member.find('{*}DNSName'), member.find('{*}LoadBalancerName')
                    if dns is not None and ':' in (dns.text or ''):
                        dns.text = f'{name.text}.{REGION}.elb.amazonaws.com'
                        record(action, normalization='local listener endpoint to canonical DNS hostname')
                payload = ET.tostring(xml)
            if action == 'DescribeTags' and status == 400 and b'RuleNotFound' in payload:
                try:
                    descriptions = []
                    for key, value in sorted(fields.items()):
                        if not key.startswith('ResourceArns.'):
                            continue
                        arn = value[0]
                        try:
                            descriptions.extend(lab.client('elbv2').describe_tags(ResourceArns=[arn])['TagDescriptions'])
                        except ClientError as error:
                            if error.response['Error']['Code'] != 'RuleNotFound' or ':listener-rule/' not in arn:
                                raise
                            listener = arn.replace(':listener-rule/', ':listener/').rsplit('/', 1)[0]
                            rules = lab.client('elbv2').describe_rules(ListenerArn=listener)['Rules']
                            if not any(rule['RuleArn'] == arn and rule['IsDefault'] for rule in rules):
                                raise
                            descriptions.append({'ResourceArn': arn, 'Tags': []})
                    xml = ET.Element('DescribeTagsResponse', xmlns='http://elasticloadbalancing.amazonaws.com/doc/2015-12-01/')
                    output = ET.SubElement(ET.SubElement(xml, 'DescribeTagsResult'), 'TagDescriptions')
                    for description in descriptions:
                        member = ET.SubElement(output, 'member')
                        ET.SubElement(member, 'ResourceArn').text = description['ResourceArn']
                        tags = ET.SubElement(member, 'Tags')
                        for tag in description['Tags']:
                            item = ET.SubElement(tags, 'member')
                            ET.SubElement(item, 'Key').text = tag['Key']
                            ET.SubElement(item, 'Value').text = tag.get('Value', '')
                    ET.SubElement(ET.SubElement(xml, 'ResponseMetadata'), 'RequestId').text = str(uuid.uuid4())
                    payload, status = ET.tostring(xml), 200
                    record('DescribeTags', normalization='confirmed default listener rule has no tags')
                except ClientError:
                    pass
            self.send_response(status)
            for key, value in response.headers.items():
                if key.lower() not in ['connection', 'content-length', 'transfer-encoding', 'content-type', 'server', 'date']:
                    self.send_header(key, value)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            # Presigned URLs are credentials, so access logs are intentionally disabled.
            pass

    server = http.server.ThreadingHTTPServer(('0.0.0.0', 9298), Gateway)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    lab.gateway = server
