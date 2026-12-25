"""Reconcile a coordinated release with the public crates.io sparse index."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import time


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def compact(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def read(*args):
    return subprocess.check_output(args, text=True).strip()


def selection(version, workspace):
    require(not read("git", "status", "--porcelain"), "Expected a clean checkout")
    meta = json.loads(read("cargo", "metadata", "--locked", "--no-deps", "--format-version", "1"))
    default = (meta.get("metadata") or {}).get("release", {}).get("release", True)
    names = []
    for package in meta["packages"]:
        if not workspace and Path(package["manifest_path"]).parent != Path.cwd():
            continue
        registries = package["publish"]
        if registries is not None and "crates-io" not in registries:
            continue
        policy = (package.get("metadata") or {}).get("release", {})
        if not policy.get("release", default) or not policy.get("publish", True):
            continue
        name = package["name"]
        require(package["version"] == version, f"Expected {name} at {version}")
        names.append(name)
    require(names, "No publishable crates selected")
    return sorted(names)


def fetch(url):
    body = read("curl", "--silent", "--show-error", "--retry", "3", "--max-time", "45",
                "--user-agent", "sagikazarmark-actions (https://github.com/sagikazarmark/actions)",
                "--write-out", "\n%{http_code}", url)
    return body.rsplit("\n", 1)


def lookup(name, version):
    key = name.lower()
    if len(key) <= 2:
        prefix = str(len(key))
    elif len(key) == 3:
        prefix = f"3/{key[0]}"
    else:
        prefix = f"{key[:2]}/{key[2:4]}"
    data, status = fetch(f"https://index.crates.io/{prefix}/{key}")
    if status == "404":
        # A missing name is a bootstrap, not the normal missing-version case.
        time.sleep(1)
        error, code = fetch(f"https://crates.io/api/v1/crates/{name}")
        require(code == "404" and json.loads(error).get("errors") ==
                [{"detail": f"crate `{name}` does not exist"}], f"Cannot confirm new name: {name}")
        return None
    require(status == "200", f"Index lookup failed for {name}: HTTP {status}")
    rows = [json.loads(line) for line in data.splitlines()]
    require(rows and all(row["name"] == name for row in rows), f"Invalid index entry: {name}")
    matches = [row for row in rows if row["vers"] == version]
    if not matches:
        return None
    require(len(matches) == 1 and matches[0]["yanked"] is False,
            f"Ambiguous or yanked version: {name} {version}")
    digest = matches[0]["cksum"]
    require(isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest),
            f"Missing or invalid checksum: {name} {version}")
    return digest


def pending(crates, version):
    missing = []
    for name, digest in crates.items():
        actual = lookup(name, version)
        if actual is None:
            missing.append(name)
        else:
            require(actual == digest, f"Checksum conflict: {name} {version}")
            print(f"Verified {name} {version} on crates.io")
    return missing


def package(names, version, sha, approved=None, token=None):
    # Cargo stages the actual publish archives under tmp-crate, distinct from
    # cargo package output. Do not pick up a file left by a previous run.
    args = ["cargo", "publish", "--locked", "--registry", "crates-io"]
    for name in names:
        args += ["-p", name]
    if approved is not None:
        args.append("--no-verify")
    with tempfile.TemporaryDirectory() as target:
        env = dict(os.environ, CARGO_TARGET_DIR=target)
        subprocess.run([*args, "--dry-run"], env=env, check=True)
        digests = {}
        for name in names:
            stem = f"{name}-{version}"
            path = Path(target, "package", "tmp-crate", stem + ".crate")
            with tarfile.open(path, "r:gz") as archive:
                git = json.load(archive.extractfile(f"{stem}/.cargo_vcs_info.json"))["git"]
                require(git["sha1"] == sha and not git.get("dirty"), f"Wrong source: {name}")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            require(approved is None or digest == approved[name], f"Archive changed: {name}")
            digests[name] = digest
        if approved is not None:
            require(token, "Missing crates.io token")
            require(read("git", "rev-parse", "HEAD") == sha and not read("git", "status", "--porcelain"),
                    "Release checkout changed")
            # One coordinated publish lets Cargo order siblings and wait for their index entries.
            subprocess.run(args, env=dict(env, CARGO_REGISTRY_TOKEN=token), check=True)
        return digests


def main():
    token = os.environ.pop("CARGO_REGISTRY_TOKEN", None)
    mode = os.environ["RELEASE_MODE"]
    version = os.environ["RELEASE_VERSION"]
    workspace = os.environ["RELEASE_WORKSPACE"].lower()
    require(mode in ("verify", "check", "publish"), "Unknown mode")
    require(workspace in ("true", "false"), "Expected true or false for workspace")
    sha = read("git", "rev-parse", "HEAD")
    names = selection(version, workspace == "true")
    record = os.environ["RELEASE_RECORD"]
    if mode == "verify":
        require(not record, "Use check to resume an approved release")
        crates = package(names, version, sha)
        record = compact({"sha": sha, "version": version, "crates": crates})
    else:
        require(record, "Original verify record required")
        data = json.loads(record)
        crates = data["crates"]
        require(data["sha"] == sha and data["version"] == version and sorted(crates) == names
                and all(re.fullmatch("[0-9a-f]{64}", digest) for digest in crates.values()),
                "Release record does not match the checkout, version or package selection")
        record = compact(data)

    missing = pending(crates, version)
    skipped = [name for name in names if name not in missing]
    published = []
    if mode == "publish" and missing:
        package(missing, version, sha, crates, token)
        published = missing
        for delay in (0, 2, 4, 8, 16, 30):
            time.sleep(delay)
            missing = pending(crates, version)
            if not missing:
                break
        require(not missing, f"Not visible in index yet: {missing}. Rerun failed jobs.")

    print(f"Verified record: {record}")
    print(f"Pending: {missing}, published: {published}, skipped: {skipped}")
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print(f"record={record}", file=out)
        print(f"pending={compact(missing)}", file=out)
        print(f"published={compact(published)}", file=out)
        print(f"skipped={compact(skipped)}", file=out)


if __name__ == "__main__":
    main()
