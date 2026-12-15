"""ElastiCache probe packaged as an emulated VPC Lambda by the integration lab."""
import socket
import ssl


def handler(event, context):
    endpoint = event['endpoint']
    arguments = [word.encode('utf-8') for word in event['command']]
    request = [b'*%d\r\n' % len(arguments)]
    for word in arguments:
        request.extend([b'$%d\r\n' % len(word), word, b'\r\n'])
    with socket.create_connection((endpoint['Address'], endpoint['Port']), timeout=10) as raw:
        with ssl.create_default_context().wrap_socket(raw, server_hostname=endpoint['Address']) as stream:
            stream.sendall(b''.join(request))
            reader = stream.makefile('rb')
            line = reader.readline().decode('utf-8').rstrip('\r\n')
            if line.startswith('+'):
                return {'value': line[1:]}
            if line.startswith('-'):
                return {'error': line[1:]}
            if line.startswith('$'):
                size = int(line[1:])
                if size == -1:
                    return {'value': None}
                data = reader.read(size)
                if len(data) != size or reader.read(2) != b'\r\n':
                    raise ValueError('Incomplete cache reply')
                return {'value': data.decode('utf-8')}
            raise ValueError('Unexpected cache reply')
