"""GitHub state shared by git-tag and github-release. No checkout required."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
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


def pages(path):
    result = subprocess.check_output([
        "gh", "api", "--paginate", "--slurp",
        f"repos/{os.environ['GITHUB_REPOSITORY']}/{path}?per_page=100",
    ])
    return [item for page in json.loads(result) for item in page]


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


def inventory(files):
    assets = {}
    for line in files.splitlines():
        if not line.strip():
            continue
        path = Path(line.strip())
        # Reject names GitHub or gh would transform (including the #label syntax).
        require(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.+-]*", path.name) and "#" not in str(path.absolute()),
                f"Unsupported asset path: {path}")
        require(path.name not in assets and path.is_file(), f"Duplicate or missing asset: {path}")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        assets[path.name] = (path.absolute(), "sha256:" + digest)
    return assets


def find_release(tag, prerelease):
    # List as a writer: the public by-tag endpoint can miss an unfinished draft.
    matches = [r for r in pages("releases") if r["tag_name"] == tag]
    require(len(matches) <= 1, f"Multiple releases for {tag}")
    if not matches:
        return None
    release = matches[0]
    require(release["prerelease"] is prerelease, f"Conflicting prerelease flag on {tag}")
    return release


def missing_assets(release, expected):
    missing = dict(expected)
    for asset in pages(f"releases/{release['id']}/assets"):
        name = asset["name"]
        require(name in missing, f"Unexpected or duplicate asset: {name}")
        _, digest = missing.pop(name)
        require(asset["state"] == "uploaded" and asset.get("digest") == digest,
                f"Incomplete asset or SHA-256 mismatch: {name}")
        print(f"Verified {name} ({digest})")
    return missing


def ensure_release(tag, target):
    def check_tag():
        ref = read_tag(tag)
        require(ref and ref[0] == target, f"Missing tag or wrong commit: {tag}")

    check_tag()
    expected = inventory(os.environ["FILES"])
    prerelease = flag("PRERELEASE")
    release = find_release(tag, prerelease)
    if release is None:
        created = api("releases", "POST", tag_name=tag, target_commitish=target,
                      name=tag, draft=bool(expected), prerelease=prerelease,
                      generate_release_notes=flag("GENERATE_NOTES"))
        release = find_release(tag, prerelease)
        require(release and release["id"] == created["id"], f"Cannot confirm creation of {tag}")
    missing = missing_assets(release, expected)
    require(release["draft"] or not missing, "Published release is missing assets")
    for path, _ in missing.values():
        subprocess.run(["gh", "release", "upload", tag, str(path),
                        "--repo", os.environ["GITHUB_REPOSITORY"]], check=True)
    if missing:
        require(not missing_assets(release, expected), "Upload not confirmed")
    if release["draft"]:
        check_tag()
        api(f"releases/{release['id']}", "PATCH", draft=False,
            make_latest="false" if prerelease else "legacy")
        confirmed = find_release(tag, prerelease)
        require(confirmed and confirmed["id"] == release["id"] and not confirmed["draft"],
                f"Cannot confirm publication of {tag}")
        release = confirmed
        require(not missing_assets(release, expected), "Published release is missing assets")
    output(id=release["id"], url=release["html_url"])
    print(f"Verified {release['html_url']}")


if __name__ == "__main__":
    tag = os.environ["TAG"]
    target = os.environ["TARGET"]
    require(not tag.startswith(("-", "refs/")), "Expected an unqualified tag name")
    subprocess.run(["git", "check-ref-format", "refs/tags/" + tag], check=True)
    require(not target or re.fullmatch("[0-9a-f]{40}", target), "Expected a full commit SHA")
    if sys.argv[1] == "tag":
        ensure_tag(tag, target)
    else:
        ensure_release(tag, target)
