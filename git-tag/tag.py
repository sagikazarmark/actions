"""Create or verify an annotated Git tag without a checkout."""

import json
import os
import re
import subprocess
from urllib.parse import quote


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def output(**values):
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        for key, value in values.items():
            require("\n" not in str(value) and "\r" not in str(value), "Invalid output")
            print(f"{key}={value}", file=out)


def flag(name):
    value = os.environ[name].lower()
    require(value in ("true", "false"), f"Expected true or false for {name}")
    return value == "true"


def api(path, method="GET", **data):
    args = ["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/{path}", "-X", method]
    if data:
        args += ["--input", "-"]
    return json.loads(subprocess.check_output(args, input=json.dumps(data).encode() if data else None))


def read_tag(tag):
    # A successful empty list means absent. A 403/404 or failed request does not.
    refs = api("git/matching-refs/tags/" + quote(tag, safe="/"))
    matches = [r for r in refs if r["ref"] == f"refs/tags/{tag}"]
    if not matches:
        return None
    ref, = matches
    obj = ref["object"]
    subject = record = ""
    if obj["type"] == "tag":
        annotation = api("git/tags/" + obj["sha"])
        require(annotation["tag"] == tag, f"Unexpected annotation for {tag}")
        subject, _, record = annotation["message"].rstrip("\n").partition("\n\n")
        obj = annotation["object"]
    require(obj["type"] == "commit", f"{tag} does not directly tag a commit")
    return obj["sha"], subject, record


def ensure_tag(tag, target):
    lookup = flag("LOOKUP")
    message = os.environ["MESSAGE"]
    record = os.environ["RECORD"]
    require(lookup or target, "A full target SHA is required to create a tag")
    require(not re.search(r"[\r\n]", message + record), "Expected single-line message and record")
    existing = read_tag(tag)
    created = False
    if existing is None:
        require(not lookup, f"Missing tag {tag}")
        text = (message or tag) + ("\n\n" + record if record else "")
        annotation = api("git/tags", "POST", tag=tag, message=text, object=target, type="commit")
        try:
            api("git/refs", "POST", ref=f"refs/tags/{tag}", sha=annotation["sha"])
            created = True
        except subprocess.CalledProcessError:
            # A competing writer or a lost response: check instead of force-updating.
            existing = read_tag(tag)
            if existing is None:
                raise
        else:
            existing = read_tag(tag)
    require(existing is not None, f"Cannot confirm tag {tag}")
    sha, subject, body = existing
    require(not target or sha == target, f"{tag} points to {sha}, expected {target}")
    require(not message or message == subject, f"Unexpected annotation on {tag}")
    require(not record or record == body, f"Conflicting release record on {tag}")
    output(sha=sha, record=body, created=str(created).lower())
    print(f"{'Created' if created else 'Verified'} {tag} at {sha}")


if __name__ == "__main__":
    tag = os.environ["TAG"]
    target = os.environ["TARGET"]
    require(not tag.startswith(("-", "refs/")), "Expected an unqualified tag name")
    subprocess.run(["git", "check-ref-format", "refs/tags/" + tag], check=True)
    require(not target or re.fullmatch("[0-9a-f]{40}", target), "Expected a full commit SHA")
    ensure_tag(tag, target)
