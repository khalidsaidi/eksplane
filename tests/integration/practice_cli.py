#!/usr/bin/env python3
"""eksplane-lab: act on the practice environment from inside it.

  eksplane-lab status                         what is running and where to look
  eksplane-lab build PROJECT [KEY=VALUE ...]  run one CodeBuild project (image or release), with optional overrides
  eksplane-lab onboard NAME [options]         build and release your own application from /apps/NAME into dev
      --dockerfile PATH   default Dockerfile      --context PATH   default .
      --chart PATH        your chart; default: the platform's workload chart is supplied
      --values PATH       your values file; default: a minimal one for --port
      --port N            the port your container listens on (default 8080)
  eksplane-lab open NAMESPACE TARGET [PORT]   show a service or deployment on the visitor port, e.g. dev service/myapp 80
"""
import json
import sys
import time
import uuid
from pathlib import Path

HOME = Path('/run/eksplane')


def ask(request):
    if not (HOME / 'state.json').exists():
        raise SystemExit('The practice environment is not ready yet.')
    name = f'{int(time.time())}-{uuid.uuid4().hex[:6]}'
    (HOME / 'requests' / f'{name}.json').write_text(json.dumps(request))
    answer, progress, shown = HOME / 'requests' / f'{name}.result', HOME / 'requests' / f'{name}.progress', 0
    while not answer.exists():
        if progress.exists():
            lines = progress.read_text().splitlines()
            for line in lines[shown:]:
                print('  ' + line, flush=True)
            shown = len(lines)
        time.sleep(1)
    return json.loads(answer.read_text())


def main(argv):
    if not argv or argv[0] in ('-h', '--help', 'help'):
        raise SystemExit(__doc__)
    command, rest = argv[0], argv[1:]
    if command == 'status':
        state = json.loads((HOME / 'state.json').read_text()) if (HOME / 'state.json').exists() else {'ready': False}
        print(json.dumps(state, indent=2))
        return 0
    if command == 'build' and rest:
        overrides = dict(item.split('=', 1) for item in rest[1:])
        result = ask({'action': 'build', 'project': rest[0], 'overrides': overrides})
    elif command == 'onboard' and rest:
        request, options = {'action': 'onboard', 'name': rest[0]}, rest[1:]
        while options:
            key = options.pop(0)
            if key not in ('--dockerfile', '--context', '--chart', '--values', '--port') or not options:
                raise SystemExit(__doc__)
            request[key[2:]] = options.pop(0)
        result = ask(request)
    elif command == 'open' and len(rest) >= 2:
        result = ask({'action': 'open', 'namespace': rest[0], 'target': rest[1], 'port': rest[2] if len(rest) > 2 else 80})
    else:
        raise SystemExit(__doc__)
    added = result.pop('projects_added', None)
    print(json.dumps(result, indent=2))
    if added:
        print('\nThe projects added to ' + result['config_file'] + ' (on AWS, use your Git URL as repository_url):')
        print(json.dumps(added, indent=2))
    return 0 if result.get('status') == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
