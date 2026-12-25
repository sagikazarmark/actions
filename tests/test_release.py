"""Exercise interrupted writes without GitHub or crates.io credentials."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parents[1] / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


github = load("github_release", "github_release.py")
cargo = load("publish", "cargo-publish/publish.py")
SHA = "1" * 40
TAG = "v1.2.3"


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "output"
        self.enterContext(patch.dict(os.environ, GITHUB_OUTPUT=str(self.out),
                                     GITHUB_REPOSITORY="owner/repo"))


class GitHub(Fixture):
    def test_lost_ref_response_and_conflicts(self):
        os.environ.update(LOOKUP="false", MESSAGE="Release", RECORD='{"ok":true}')
        obj = {"type": "tag", "sha": "2" * 40}
        refs = [{"ref": "refs/tags/v1.2.30", "object": obj}]
        annotation = {"tag": TAG, "message": 'Release\n\n{"ok":true}\n',
                      "object": {"type": "commit", "sha": SHA}}

        def api(path, method="GET", **data):
            if path == "git/tags":
                self.assertEqual(data["message"], annotation["message"].strip())
                return obj
            if path == "git/refs":
                refs.append({"ref": data["ref"], "object": obj})
                raise subprocess.CalledProcessError(1, "gh")
            return refs if path.startswith("git/matching-refs/") else annotation

        with patch.object(github, "api", side_effect=api):
            github.ensure_tag(TAG, SHA)
            github.ensure_tag(TAG, SHA)
            self.assertEqual(len(refs), 2)
            self.assertIn('record={"ok":true}', self.out.read_text())
            with self.assertRaisesRegex(SystemExit, "points to"):
                github.ensure_tag(TAG, "3" * 40)
            os.environ["RECORD"] = "different"
            with self.assertRaisesRegex(SystemExit, "Conflicting"):
                github.ensure_tag(TAG, SHA)

    def test_resume_partial_draft_then_lost_publish_response(self):
        paths = [self.root / name for name in ("app.tar.gz", "app.sha256")]
        for path in paths:
            path.write_bytes(path.name.encode())
        os.environ.update(FILES="\n".join(map(str, paths)), PRERELEASE="false", GENERATE_NOTES="true")
        draft = dict(id=17, tag_name=TAG, prerelease=False, draft=True, html_url="https://example.org")
        releases, assets = [], []
        writes = []

        def upload(args, check):
            path = Path(args[4])
            writes.append(path.name)
            assets.append(dict(name=path.name, state="uploaded",
                               digest="sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()))
            if len(assets) == 1:
                raise subprocess.CalledProcessError(1, "gh")

        def api(path, method, **data):
            writes.append(method)
            if method == "POST":
                self.assertTrue(data["draft"])
                releases.append(draft)
                return draft
            self.assertEqual(path, "releases/17")
            draft.update(data)
            raise subprocess.CalledProcessError(1, "gh")

        self.enterContext(patch.object(github, "read_tag", return_value=(SHA, "", "")))
        self.enterContext(patch.object(github, "api", side_effect=api))
        self.enterContext(patch.object(github, "pages",
                                       side_effect=lambda path: releases if path == "releases" else assets))
        self.enterContext(patch.object(subprocess, "run", side_effect=upload))
        for _ in range(2):
            with self.assertRaises(subprocess.CalledProcessError):
                github.ensure_release(TAG, SHA)
        github.ensure_release(TAG, SHA)
        self.assertIn("id=17", self.out.read_text())
        assets[0]["digest"] = None
        with self.assertRaisesRegex(SystemExit, "mismatch"):
            github.ensure_release(TAG, SHA)
        self.assertEqual(writes, ["POST", "app.tar.gz", "app.sha256", "PATCH"])

    def test_unknown_state_is_not_absence(self):
        os.environ.update(FILES="", PRERELEASE="false")
        with patch.object(github, "read_tag", return_value=(SHA, "", "")), \
                patch.object(github, "pages", side_effect=subprocess.CalledProcessError(1, "gh")), \
                patch.object(github, "api") as write:
            with self.assertRaises(subprocess.CalledProcessError):
                github.ensure_release(TAG, SHA)
            write.assert_not_called()


class Crates(Fixture):
    def setUp(self):
        super().setUp()
        self.crates = {"core": "a" * 64, "app": "b" * 64}
        record = dict(sha=SHA, version="1.2.3", crates=self.crates)
        os.environ.update(RELEASE_MODE="publish", RELEASE_VERSION="1.2.3",
                          RELEASE_WORKSPACE="true", RELEASE_RECORD=json.dumps(record))
        self.enterContext(patch.object(cargo, "selection", return_value=sorted(self.crates)))
        self.enterContext(patch.object(cargo, "read", return_value=SHA))
        self.package = self.enterContext(patch.object(cargo, "package"))

    def test_partial_then_complete_without_token(self):
        registry = {"core": self.crates["core"]}

        def publish(names, version, sha, approved, token):
            self.assertEqual(names, ["app"])
            registry["app"] = approved["app"]

        self.package.side_effect = publish
        with patch.object(cargo, "lookup", side_effect=lambda name, version: registry.get(name)):
            cargo.main()
            cargo.main()
        self.package.assert_called_once()
        self.assertIn('published=["app"]', self.out.read_text())
        self.assertIn('skipped=["app","core"]', self.out.read_text())

    def test_conflict_stops_all_uploads(self):
        with patch.object(cargo, "lookup", side_effect=[None, "c" * 64]):
            with self.assertRaisesRegex(SystemExit, "Checksum conflict"):
                cargo.main()
        os.environ["RELEASE_VERSION"] = "1.2.4"
        with self.assertRaisesRegex(SystemExit, "record"):
            cargo.main()
        self.package.assert_not_called()

    def test_index_errors_and_yanks(self):
        for text in ("Denied\n403", "Slow down\n429", "Unavailable\n503",
                     '{"name":"app","vers":"1.2.3","yanked":true}\n200'):
            with patch.object(cargo, "read", return_value=text):
                with self.assertRaises(SystemExit):
                    cargo.lookup("app", "1.2.3")


if __name__ == "__main__":
    unittest.main()
