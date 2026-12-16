#!/usr/bin/env python3
"""Check the release pins in an Eksplane app_deploy tfvars file. Standard library only, no network.

    check_release_pins.py FILE.tfvars [--region REGION] [--projects KEY[,KEY]] [--expect-commit SHA]
                                      [--expect-tag TAG] [--promote-from OTHER.tfvars] [--strict] [--json]

Rules 1-6 repeat, with the same wording, the checks Eksplane's own configuration checker
(mcp-server/src/eksplane_mcp/core.py, check_tfvars and _check_codebuild) applies to
codebuild_projects. Rules 7-9 are local additions for cutting and promoting a release.
Rule 6 applies, as in the original, when the map holds exactly one build-image and one deploy-helm project.
A map with several applications needs --projects BUILD_KEY,RELEASE_KEY: rule 6 is then applied to that pair
and rules 7-9 only to the projects named.

 1 error    an input assigned more than once
 2 error    AUTO on an environment variable the platform does not resolve
 3 error    IMAGE_REPOSITORY that is not a private ECR URI
 4 warning  IMAGE_REPOSITORY in another region than the environment
 5 error    a build-image project without privileged_mode = true
 6 error    one build and one release project that differ in source_version, IMAGE_REPOSITORY or IMAGE_TAG
   warning  placeholders left from the example
 7 warning  source_version that is not a full 40-character commit SHA
 8 error    --expect-commit / --expect-tag: a build or release project pinned to something else
 9 error    --promote-from: the release project differs from the tested environment's release project

Exit status: 0 nothing to fix, 1 errors (or warnings with --strict), 2 the file cannot be read or parsed.
Only input names and the pinned values named above are printed.
"""
import argparse
import json
import re
import sys

AUTO_BINDINGS = ["EKS_CLUSTER_NAME", "EKS_KUBECTL_ROLE_ARN", "CLUSTER_REGION", "ARTIFACT_REGION", "ECR_REGISTRY",
                 "NAMESPACE", "ENVIRONMENT"]
ECR_HOST = re.compile(r"^(\d{12})\.dkr\.ecr\.([a-z0-9-]+)\.amazonaws\.com(\.cn)?/")
PLACEHOLDERS = [
    (re.compile(r"REPLACE_WITH_[A-Z0-9_]+"), "placeholder left from the example"),
    (re.compile(r"\b111122223333\b"), "example AWS account ID"),
    (re.compile(r"(^|[.@/])example\.(com|org)\b"), "example domain"),
]
TEMPLATES = ("build-image", "deploy-helm")
PIN_LABELS = ((0, "source_version"), (1, "IMAGE_REPOSITORY"), (2, "IMAGE_TAG"))
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")


class ParseError(ValueError):
    pass


TOKEN = re.compile(r"""
    (?P<space>\s+)
  | (?P<comment>\#[^\n]*|//[^\n]*|/\*.*?\*/)
  | (?P<heredoc><<-?[A-Za-z_])
  | (?P<string>"(?:[^"\\\n]|\\.)*")
  | (?P<number>-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
  | (?P<name>[A-Za-z_][A-Za-z0-9_-]*)
  | (?P<punct>[{}\[\]=,:])
""", re.S | re.X)
ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}


def tokens(text):
    position, found = 0, []
    while position < len(text):
        match = TOKEN.match(text, position)
        line = text.count("\n", 0, position) + 1
        if not match:
            raise ParseError(f"line {line}: unexpected character {text[position]!r}")
        kind = match.lastgroup
        if kind == "heredoc":
            raise ParseError(f"line {line}: heredoc strings are not supported by this checker")
        if kind not in ("space", "comment"):
            found.append((kind, match.group(), line))
        position = match.end()
    return found


class Parser:
    """The subset of HCL that tfvars files use: literals, lists and maps. No expressions."""

    def __init__(self, text):
        self.items, self.at = tokens(text), 0

    def peek(self):
        return self.items[self.at] if self.at < len(self.items) else ("end", "", 0)

    def take(self, kind=None, text=None):
        token = self.peek()
        if (kind and token[0] != kind) or (text and token[1] != text):
            wanted = text or kind
            raise ParseError(f"line {token[2] or 'last'}: expected {wanted}, found {token[1] or 'end of file'!r}")
        self.at += 1
        return token

    def document(self):
        values = {}
        while self.peek()[0] != "end":
            name = self.take("name")[1]
            self.take("punct", "=")
            values[name] = self.value()
        return values

    def value(self):
        kind, text, line = self.peek()
        if kind == "string":
            self.at += 1
            return re.sub(r"\\(.)", lambda m: ESCAPES.get(m[1], m[0]), text[1:-1])
        if kind == "number":
            self.at += 1
            return float(text) if re.search(r"[.eE]", text) else int(text)
        if kind == "name" and text in ("true", "false", "null"):
            self.at += 1
            return {"true": True, "false": False, "null": None}[text]
        if text == "[":
            self.at += 1
            items = []
            while self.peek()[1] != "]":
                items.append(self.value())
                if self.peek()[1] == ",":
                    self.at += 1
            self.take("punct", "]")
            return items
        if text == "{":
            self.at += 1
            entries = {}
            while self.peek()[1] != "}":
                key_kind, key, key_line = self.peek()
                if key_kind not in ("name", "string"):
                    raise ParseError(f"line {key_line or 'last'}: expected a map key, found {key or 'end of file'!r}")
                self.at += 1
                if self.peek()[1] not in ("=", ":"):
                    raise ParseError(f"line {key_line}: expected = after {key}")
                self.at += 1
                entries[key[1:-1] if key_kind == "string" else key] = self.value()
                if self.peek()[1] == ",":
                    self.at += 1
            self.take("punct", "}")
            return entries
        raise ParseError(f"line {line or 'last'}: expected a value, found {text or 'end of file'!r}; "
                         "expressions and function calls are not supported by this checker")


def parse(text):
    return Parser(text).document()


def duplicate_assignments(text):
    seen = {}
    for line_no, line in enumerate(text.splitlines(), 1):
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*=", line)
        if match:
            seen.setdefault(match[1], []).append(line_no)
    return [{"input": name, "issue": f"assigned more than once (lines {', '.join(map(str, lines))}); "
                                     "merge the values into one assignment"}
            for name, lines in seen.items() if len(lines) > 1]


def placeholders(value, path, found):
    if isinstance(value, dict):
        for key, item in value.items():
            placeholders(item, f"{path}.{key}", found)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            placeholders(item, f"{path}[{index}]", found)
    elif isinstance(value, str):
        for pattern, label in PLACEHOLDERS:
            if pattern.search(value):
                found.append({"input": path, "issue": f"{label}: {value}"})
                break


def project_pins(projects):
    """name -> (source_version, IMAGE_REPOSITORY, IMAGE_TAG, template) for build-image and deploy-helm projects."""
    pins = {}
    for name, project in (projects or {}).items():
        if not isinstance(project, dict) or project.get("buildspec_template") not in TEMPLATES:
            continue
        env = {item.get("name"): item.get("value") for item in project.get("environment_variables") or []
               if isinstance(item, dict)}
        pins[name] = (project.get("source_version"), env.get("IMAGE_REPOSITORY"), env.get("IMAGE_TAG"),
                      project["buildspec_template"])
    return pins


def check_codebuild(projects, region, errors, warnings):
    if not isinstance(projects, dict):
        return
    for name, project in projects.items():
        if not isinstance(project, dict):
            continue
        env = {item.get("name"): item.get("value") for item in project.get("environment_variables") or []
               if isinstance(item, dict)}
        for var, value in env.items():
            if value == "AUTO" and var not in AUTO_BINDINGS:
                errors.append({"input": f"codebuild_projects.{name}", "issue": f"{var} = AUTO is not resolved; AUTO "
                               f"works only for {', '.join(AUTO_BINDINGS)}"})
        repo = env.get("IMAGE_REPOSITORY")
        if isinstance(repo, str):
            match = ECR_HOST.match(repo)
            if not match:
                errors.append({"input": f"codebuild_projects.{name}",
                               "issue": "IMAGE_REPOSITORY must be a private ECR URI "
                                        "(<account>.dkr.ecr.<region>.amazonaws.com/<name>)"})
            elif region and match[2] != region:
                warnings.append({"input": f"codebuild_projects.{name}",
                                 "issue": f"IMAGE_REPOSITORY is in {match[2]} but this environment is in {region}"})
        if project.get("buildspec_template") == "build-image" and not project.get("privileged_mode"):
            errors.append({"input": f"codebuild_projects.{name}",
                           "issue": "build-image needs privileged_mode = true to run Docker"})
    pins = project_pins(projects)
    builds = {n: p for n, p in pins.items() if p[3] == "build-image"}
    releases = {n: p for n, p in pins.items() if p[3] == "deploy-helm"}
    if len(builds) == 1 and len(releases) == 1:
        (b_name, b), (r_name, r) = next(iter(builds.items())), next(iter(releases.items()))
        for index, label in PIN_LABELS:
            if b[index] != r[index]:
                errors.append({"input": "codebuild_projects",
                               "issue": f"{b_name} and {r_name} use different {label}; the release deploys the "
                                        "image the build pushed, so they must match"})


def region_from_path(path):
    """config/<class>/<environment>/<region>/<file> names the target, as the deploy scripts read it."""
    parts = path.replace("\\", "/").split("/")
    if "config" in parts:
        rest = parts[parts.index("config") + 1:]
        if len(rest) == 4:
            return rest[2]
    return None


def local_checks(pins, expect_commit, expect_tag, errors, warnings):
    for name, (source, _repo, tag, _template) in pins.items():
        where = f"codebuild_projects.{name}"
        if isinstance(source, str) and not FULL_SHA.match(source) and not source.startswith("REPLACE_WITH_"):
            warnings.append({"input": where, "issue": f"source_version {source!r} is not a full 40-character commit "
                             "SHA; a branch or short SHA can move between the build and the release"})
        if expect_commit and source != expect_commit:
            errors.append({"input": where, "issue": f"source_version is {source!r} but the commit to release is "
                                                    f"{expect_commit!r}"})
        if expect_tag and tag != expect_tag:
            errors.append({"input": where, "issue": f"IMAGE_TAG is {tag!r} but the release tag is {expect_tag!r}"})


def pair_check(pins, errors):
    """Rule 6 for the pair named with --projects; skipped when the original rule already covered it."""
    builds = {n: p for n, p in pins.items() if p[3] == "build-image"}
    releases = {n: p for n, p in pins.items() if p[3] == "deploy-helm"}
    if len(builds) != 1 or len(releases) != 1:
        return
    (b_name, b), (r_name, r) = next(iter(builds.items())), next(iter(releases.items()))
    for index, label in PIN_LABELS:
        issue = (f"{b_name} and {r_name} use different {label}; the release deploys the "
                 "image the build pushed, so they must match")
        if b[index] != r[index] and not any(e["issue"] == issue for e in errors):
            errors.append({"input": "codebuild_projects", "issue": issue})


def promotion_checks(pins, tested_pins, tested_path, errors):
    releases = {n: p for n, p in pins.items() if p[3] == "deploy-helm"}
    tested = {n: p for n, p in tested_pins.items() if p[3] == "deploy-helm"}
    if len(releases) == 1 and next(iter(releases)) in tested:
        tested = {name: tested[name] for name in releases}
    if len(releases) != 1 or len(tested) != 1:
        errors.append({"input": "codebuild_projects", "issue": "promotion needs exactly one deploy-helm project in "
                       f"each file; found {len(releases)} here and {len(tested)} in {tested_path}"})
        return
    (name, here), (_, there) = next(iter(releases.items())), next(iter(tested.items()))
    for index, label in PIN_LABELS:
        if here[index] != there[index]:
            errors.append({"input": f"codebuild_projects.{name}",
                           "issue": f"{label} is {here[index]!r} but {tested_path} released {there[index]!r}; "
                                    "promotion deploys the image that was tested, without rebuilding it"})


def load(path):
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError as exc:
        print(f"ERROR    Cannot read {path}: {exc.strerror}", file=sys.stderr)
        raise SystemExit(2) from None
    try:
        return text, parse(text)
    except ParseError as exc:
        print(f"ERROR    {path}: Not valid HCL: {exc}", file=sys.stderr)
        raise SystemExit(2) from None


def check(path, region=None, expect_commit=None, expect_tag=None, promote_from=None, only=None):
    text, values = load(path)
    errors, warnings = duplicate_assignments(text), []
    projects = values.get("codebuild_projects")
    found = []
    placeholders(projects, "codebuild_projects", found)
    warnings.extend(found)
    region = region or values.get("aws_region") or region_from_path(path)
    check_codebuild(projects, region, errors, warnings)
    pins = project_pins(projects if isinstance(projects, dict) else {})
    if only:
        for name in only:
            if name not in pins:
                errors.append({"input": f"codebuild_projects.{name}",
                               "issue": "no build-image or deploy-helm project with this key"})
        pins = {name: pin for name, pin in pins.items() if name in only}
        pair_check(pins, errors)
    local_checks(pins, expect_commit, expect_tag, errors, warnings)
    if promote_from:
        _, tested = load(promote_from)
        tested_projects = tested.get("codebuild_projects")
        promotion_checks(pins, project_pins(tested_projects if isinstance(tested_projects, dict) else {}),
                         promote_from, errors)
    return {"file": path, "region": region, "ok": not errors, "errors": errors, "warnings": warnings,
            "pins": {name: {"source_version": p[0], "IMAGE_REPOSITORY": p[1], "IMAGE_TAG": p[2],
                            "buildspec_template": p[3]} for name, p in pins.items()}}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Check the release pins in an Eksplane app_deploy tfvars file.")
    parser.add_argument("file")
    parser.add_argument("--region", help="the environment's region; default: aws_region in the file, then the "
                                         "config/<class>/<environment>/<region>/ directory")
    parser.add_argument("--projects", metavar="KEY[,KEY]",
                        help="the project keys this release is about, when the map holds several applications")
    parser.add_argument("--expect-commit", help="full commit SHA every build and release project must pin")
    parser.add_argument("--expect-tag", help="image tag every build and release project must pin")
    parser.add_argument("--promote-from", metavar="OTHER.tfvars",
                        help="tfvars of the environment where the release was tested")
    parser.add_argument("--strict", action="store_true", help="fail on warnings too")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_args(argv)
    only = [key for key in (args.projects or "").split(",") if key]
    result = check(args.file, args.region, args.expect_commit, args.expect_tag, args.promote_from, only)
    failed = bool(result["errors"]) or (args.strict and bool(result["warnings"]))
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for name, pin in result["pins"].items():
            print(f"PIN      {name} ({pin['buildspec_template']}): source_version={pin['source_version']} "
                  f"IMAGE_REPOSITORY={pin['IMAGE_REPOSITORY']} IMAGE_TAG={pin['IMAGE_TAG']}")
        if not result["pins"]:
            print("PIN      no build-image or deploy-helm project in codebuild_projects")
        for level, items in (("ERROR", result["errors"]), ("WARNING", result["warnings"])):
            for item in items:
                print(f"{level:<8} {item['input']}: {item['issue']}")
        print("FAILED" if failed else "OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
