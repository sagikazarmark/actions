"""Publish only missing versions from a previously verified checkout."""

import json
import os
from pathlib import Path
import subprocess
import time


def read(*args):
    return subprocess.check_output(args, text=True).strip()


def selection(version, workspace):
    meta = json.loads(read("cargo", "metadata", "--locked", "--no-deps", "--format-version", "1"))
    default = (meta.get("metadata") or {}).get("release", {}).get("release", True)
    names = []
    for package in meta["packages"]:
        if not workspace and Path(package["manifest_path"]).parent != Path.cwd():
            continue
        if package["publish"] is not None and "crates-io" not in package["publish"]:
            continue
        policy = (package.get("metadata") or {}).get("release", {})
        if not policy.get("release", default) or not policy.get("publish", True):
            continue
        if package["version"] != version:
            raise SystemExit(f"Expected {package['name']} at {version}, got {package['version']}")
        names.append(package["name"])
    if not names:
        raise SystemExit("No publishable crates selected")
    return sorted(names)


def fetch(url):
    result = read("curl", "-sS", "--retry", "3", "--max-time", "45",
                  "--user-agent", "sagikazarmark-actions (https://github.com/sagikazarmark/actions)",
                  "--write-out", "\n%{http_code}", url)
    return result.rsplit("\n", 1)


def published(name, version):
    key = name.lower()
    prefix = {1: "1", 2: "2", 3: f"3/{key[0]}"}.get(len(key), f"{key[:2]}/{key[2:4]}")
    body, status = fetch(f"https://index.crates.io/{prefix}/{key}")
    if status == "404":
        # Confirm a first publication separately from a missing version.
        time.sleep(1)
        error, code = fetch(f"https://crates.io/api/v1/crates/{name}")
        if code == "404" and json.loads(error).get("errors") == [{"detail": f"crate `{name}` does not exist"}]:
            return False
    if status != "200":
        raise SystemExit(f"Cannot confirm {name} on crates.io: HTTP {status}")
    rows = [json.loads(line) for line in body.splitlines()]
    if not rows or any(row["name"] != name for row in rows):
        raise SystemExit(f"Invalid index entry: {name}")
    matches = [row for row in rows if row["vers"] == version]
    if matches and (len(matches) != 1 or matches[0]["yanked"] is not False):
        raise SystemExit(f"Yanked or ambiguous version: {name} {version}")
    return bool(matches)


def main():
    token = os.environ.pop("CARGO_REGISTRY_TOKEN", None)
    mode, version = os.environ["RELEASE_MODE"], os.environ["RELEASE_VERSION"]
    workspace = os.environ["RELEASE_WORKSPACE"].lower()
    if mode not in ("check", "publish") or workspace not in ("true", "false"):
        raise SystemExit("Invalid mode or workspace input")
    if read("git", "status", "--porcelain"):
        raise SystemExit("Expected a clean checkout")
    names = selection(version, workspace == "true")
    missing = [name for name in names if not published(name, version)]
    print(f"{version}: {len(names) - len(missing)}/{len(names)} published; pending: {missing}", flush=True)
    if mode == "publish" and missing:
        if not token:
            raise SystemExit("Missing crates.io token")
        # cargo-release orders dependencies. Never interpret an arbitrary exit 2 as success.
        args = ["cargo", "release", "publish", "--allow-branch", "HEAD", "--no-verify", "--execute", "--no-confirm"]
        for name in missing:
            args.extend(["-p", name])
        subprocess.run(args, env=dict(os.environ, CARGO_REGISTRY_TOKEN=token), check=True)
        for delay in (0, 2, 4, 8, 16, 30):
            time.sleep(delay)
            missing = [name for name in missing if not published(name, version)]
            if not missing:
                break
        if missing:
            raise SystemExit(f"Not visible in index yet: {missing}. Rerun failed jobs.")
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print(f"pending={json.dumps(missing)}", file=out)


if __name__ == "__main__":
    main()
