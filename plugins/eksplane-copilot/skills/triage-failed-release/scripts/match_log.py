#!/usr/bin/env python3
"""Find Eksplane's own failure messages in a build, release or deploy-script log. Standard library only.

    match_log.py LOGFILE            # or: ... | match_log.py -
    match_log.py LOGFILE --json
    match_log.py --list             # print every known message with its source file

Each known message is a guard written in the Eksplane repository (deployment/buildspecs/*.yml, the workload
chart templates, aws/terraform/deploy_environment.sh); signatures.json next to this script holds them with
the file each one comes from. The first match in log order is the earliest guard that stopped the run.

Exit status: 0 at least one known message was found, 1 none was found (read the phase table in
references/decision-table.md instead), 2 the log could not be read.
Only line numbers and the known message are printed, never other log content: logs can hold secrets.
"""
import json
import os
import re
import sys


def signatures():
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "signatures.json"), encoding="utf-8") as handle:
        return json.load(handle)["signatures"]


def find(text):
    known = [(re.compile(item["match"]), item) for item in signatures()]
    found, seen = [], set()
    for number, line in enumerate(text.splitlines(), 1):
        for pattern, item in known:
            match = pattern.search(line)
            if match and item["id"] not in seen:
                seen.add(item["id"])
                found.append({"line": number, "message": match.group(), **{k: item[k] for k in
                              ("id", "where", "stage", "source", "cause", "fix")}})
    return found


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in args
    if "--list" in args:
        for item in signatures():
            print(f"{item['id']}\t{item['source']}\t{item['quote']}")
        return 0
    paths = [a for a in args if a != "--json"]
    if len(paths) != 1 or (paths[0].startswith("--")):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    try:
        text = sys.stdin.read() if paths[0] == "-" else open(paths[0], encoding="utf-8", errors="replace").read()
    except OSError as exc:
        print(f"Cannot read {paths[0]}: {exc.strerror}", file=sys.stderr)
        return 2
    found = find(text)
    if as_json:
        print(json.dumps({"matched": bool(found), "findings": found}, indent=2))
    elif not found:
        print("No known Eksplane message in this log. Use the failed phase: references/decision-table.md.")
    else:
        for index, item in enumerate(found):
            print(("FIRST    " if index == 0 else "ALSO     ") + f"line {item['line']}: {item['message']}")
            print(f"         where: {item['where']}, {item['stage']} ({item['source']})")
            print(f"         cause: {item['cause']}")
            print(f"         fix:   {item['fix']}")
    return 0 if found else 1


if __name__ == "__main__":
    sys.exit(main())
