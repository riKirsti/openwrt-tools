"""Replay the privileged dependency decision without a token or a live PR."""

import json
import os
from pathlib import Path
import textwrap
import unittest
from unittest.mock import mock_open, patch


class DependencyGate(unittest.TestCase):
    def decision(self, files, branch="github_actions/group", signed=True):
        path = Path(__file__).resolve().parents[1] / "workflows/dependency-merge.yml"
        workflow = path.read_text(encoding="utf-8")
        self.assertNotIn("actions/checkout", workflow)
        self.assertIn("github.event.pull_request.head.repo.full_name == github.repository", workflow)
        self.assertIn("github.actor == 'dependabot[bot]'", workflow)
        code = textwrap.dedent(workflow.split("run: |", 1)[1])
        sha = "a" * 40
        pr = dict(commits=1, head=dict(sha=sha, ref="dependabot/" + branch), number=7, changed_files=len(files))
        data = dict(sha=sha, author=dict(id=49699333), parents=[{}], files=files,
                    commit=dict(verification=dict(verified=signed)))
        with (patch.dict(os.environ, GITHUB_EVENT_PATH="event", GITHUB_REPOSITORY="owner/project"),
              patch("builtins.open", mock_open(read_data=json.dumps(dict(pull_request=pr)))),
              patch("subprocess.check_output", return_value=json.dumps(data)), patch("subprocess.run") as merge):
            try:
                exec(code, {})
            except SystemExit as stop:
                self.assertEqual(stop.code, 0)
            if merge.called:
                self.assertEqual(merge.call_args.args[0][-2:], ["--match-head-commit", sha])
            return merge.called

    def test_signed_pins_only(self):
        line = "  - uses: actions/checkout@" + "a" * 40 + " # v7.0.1"
        file = dict(status="modified", filename=".github/workflows/test.yml", changes=2,
                    patch="-" + line + "\n+" + line.replace("a"*40, "b"*40).replace("7.0.1", "7.1.0"))
        self.assertTrue(self.decision([file]))
        self.assertFalse(self.decision([file], signed=False))
        for value in ("8.0.0", "7.1.0\n+  run: false"):
            self.assertFalse(self.decision([dict(file, patch=file["patch"].replace("7.1.0", value))]))

    def test_cli_lock_scope(self):
        branch = "npm_and_yarn/tools/opencode/cli"
        manifest = dict(status="modified", filename="tools/opencode/package.json", changes=2,
                        patch='-  "@opencode/cli": "2.5.0"\n+  "@opencode/cli": "2.5.1"')
        lock = dict(manifest, filename="tools/opencode/package-lock.json")
        self.assertTrue(self.decision([manifest, lock], branch))
        self.assertFalse(self.decision([manifest, dict(lock, patch='+  "scripts": {}')], branch))
