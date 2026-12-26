"""Offline recovery tests for cargo-publish."""

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "cargo-publish"))
import publish


class Release(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, RELEASE_VERSION="1.2.3", RELEASE_WORKSPACE="true",
                                     CARGO_REGISTRY_TOKEN="test"))
        self.packages = [dict(name=name, version="1.2.3", publish=None) for name in ("core", "app")]
        self.packages.append(dict(name="private", version="0.0.0", publish=[]))
        self.enterContext(patch.object(publish, "read", side_effect=lambda cmd, *_:
                                       "" if cmd == "git" else json.dumps(dict(packages=self.packages))))
        self.upload = self.enterContext(patch.object(subprocess, "run"))
        self.index = self.enterContext(patch.object(publish, "fetch"))

    def test_partial_then_complete_without_token(self):
        registry = {"core"}

        def lookup(url):
            name = url.split("/")[-1]
            version = "1.2.3" if name in registry else "1.2.2"
            return json.dumps(dict(name=name, vers=version, yanked=False)), "200"

        self.index.side_effect = lookup
        self.upload.side_effect = lambda *a, **kw: registry.add("app")
        publish.main()
        publish.main()
        self.upload.assert_called_once()
        self.assertEqual(self.upload.call_args.kwargs["env"]["CARGO_REGISTRY_TOKEN"], "test")
        args = self.upload.call_args.args[0]
        self.assertEqual(args[args.index("-p"):], ["-p", "app"])

    def test_unknown_yanked_or_mismatched_selection_stops_all_writes(self):
        for status in ("403", "429", "503", "200"):
            self.index.return_value = ('{"name":"app","vers":"1.2.3","yanked":true}', status)
            with self.assertRaises(SystemExit):
                publish.main()
        self.packages[0]["version"] = "1.2.4"
        with self.assertRaisesRegex(SystemExit, "Expected core"):
            publish.main()
        self.packages.clear()
        with self.assertRaisesRegex(SystemExit, "No publishable"):
            publish.main()
        self.upload.assert_not_called()

    def test_cargo_failure_is_not_an_empty_pending_set(self):
        self.index.side_effect = lambda url: (json.dumps(dict(name=url.split("/")[-1], vers="1.2.2")), "200")
        self.upload.side_effect = subprocess.CalledProcessError(2, "cargo")
        with self.assertRaises(subprocess.CalledProcessError):
            publish.main()
        self.upload.assert_called_once()


if __name__ == "__main__":
    unittest.main()
