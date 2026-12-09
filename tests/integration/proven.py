"""Tie every check the run makes to a plain statement of what it proves (proven.json)."""
import json
import re
from pathlib import Path

CATALOGUE = Path(__file__).with_name('proven.json')


def behaviours():
    return json.loads(CATALOGUE.read_text())['behaviours']


def describe(assertions):
    """Group a run's checks under the behaviour each one proves.

    Returns (rows, problems). A row is a behaviour with the number of its checks that ran
    and passed. A problem is a check no behaviour describes, a check two behaviours claim,
    or, when `complete` checks are expected, a behaviour nothing exercised.
    """
    rows = [dict(item, ran=0, passed=0) for item in behaviours()]
    problems = []
    for assertion in assertions:
        owners = [row for row in rows if any(re.search(pattern, assertion['name']) for pattern in row['checks'])]
        if len(owners) != 1:
            problems.append(('not described: ' if not owners else 'described twice: ') + assertion['name'])
            continue
        owners[0]['ran'] += 1
        owners[0]['passed'] += bool(assertion['passed'])
    return rows, problems


def verify_complete(assertions, suite='all'):
    """Every check described once, and every behaviour that belongs to this suite exercised."""
    rows, problems = describe(assertions)
    problems += ['nothing exercised: ' + row['proves'] for row in rows
                 if not row['ran'] and row.get('suite', 'all') == suite]
    if problems:
        raise AssertionError('tests/integration/proven.json is out of step with the run:\n  ' + '\n  '.join(problems))
    return [row for row in rows if row['ran']]
