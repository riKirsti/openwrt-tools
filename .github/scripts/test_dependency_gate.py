"""Replay the privileged dependency decision without a token or a live PR."""

import json
import os
from pathlib import Path
import textwrap
import unittest
from unittest.mock import mock_open, patch


class DependencyGate(unittest.TestCase):
    def decision(self, files, branch="github_actions/group", signed=True, changed=None):
        path = Path(__file__).resolve().parents[1] / "workflows/dependency-merge.yml"
        workflow = path.read_text(encoding="utf-8")
        self.assertNotIn("actions/checkout", workflow)
        self.assertNotIn("pull_request_target:", workflow)
        self.assertIn("github.event.workflow_run.head_repository.id == github.event.repository.id", workflow)
        self.assertIn("github.event.workflow_run.actor.id == 49699333", workflow)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", workflow)
        self.assertIn("github.event.workflow_run.event == 'pull_request'", workflow)
        code = textwrap.dedent(workflow.split("run: |", 1)[1])
        sha = "a" * 40
        pr = dict(commits=1, head=dict(sha=sha, ref="dependabot/" + branch), number=7, changed_files=len(files))
        pr.update(user=dict(id=49699333), draft=False, state="open", base=dict(ref="main"))
        pr["head"]["repo"] = dict(full_name="owner/project")
        run = dict(head_sha=sha, head_branch=pr["head"]["ref"])
        current = {**pr, **(changed or {})}
        data = dict(sha=sha, author=dict(id=49699333), parents=[{}], files=files,
                    commit=dict(verification=dict(verified=signed)))
        with (patch.dict(os.environ, GITHUB_EVENT_PATH="event", GITHUB_REPOSITORY="owner/project"),
              patch("builtins.open", mock_open(read_data=json.dumps(dict(workflow_run=run)))),
              patch("subprocess.check_output", side_effect=map(json.dumps, ([pr], current, data))),
              patch("subprocess.run") as merge):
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
        for changed in (dict(draft=True), dict(user=dict(id=1)), dict(state="closed"),
                        dict(head=dict(sha="b"*40)), dict(base=dict(ref="another")),
                        dict(head=dict(sha="a"*40, ref="dependabot/github_actions/group", repo=None))):
            self.assertFalse(self.decision([file], changed=changed))
        for value in ("8.0.0", "7.0.0", "7.1.0\n+  run: false"):
            self.assertFalse(self.decision([dict(file, patch=file["patch"].replace("7.1.0", value))]))

    def test_cli_lock_scope(self):
        branch = "npm_and_yarn/tools/opencode/cli"
        manifest = dict(status="modified", filename="tools/opencode/package.json", changes=2,
                        patch='-  "@opencode/cli": "2.5.0"\n+  "@opencode/cli": "2.5.1"')
        lock = dict(manifest, filename="tools/opencode/package-lock.json")
        self.assertTrue(self.decision([manifest, lock], branch))
        self.assertFalse(self.decision([manifest, dict(lock, patch='+  "scripts": {}')], branch))
