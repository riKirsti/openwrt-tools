"""Run the publisher against an isolated repository and synthetic packages."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "requires the SDK shell")
class Publication(unittest.TestCase):
    def test_provenance_names_and_both_packages_are_required(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tools = root / ".github/scripts"
            tools.mkdir(parents=True)
            script = tools / "publish-apks.sh"
            shutil.copyfile(Path(__file__).with_name(script.name), script)
            (tools / "push-qualified.sh").write_text('test "$1" = main\n')
            def git(*args):
                return subprocess.check_output(["git", *args], cwd=root, text=True).strip()
            git("init", "-q")
            for name in ("a", "b"):
                package = root / "package" / name
                package.mkdir(parents=True)
                (package / "Makefile").write_text("PKG_VERSION:=1.0.0\nPKG_RELEASE:=1\n")
            git("add", ".")
            git("-c", "user.name=fixture", "-c", "user.email=fixture@example.com", "commit", "-qm", "base")
            head = git("rev-parse", "HEAD")
            out = root / "artifacts"
            out.mkdir()
            env = dict(os.environ, GITHUB_SHA=head, APK_DIR=str(out), PUBLISH_BRANCH="main", PATCH_SHA="a"*64)
            def record():
                lines = [head, env["PATCH_SHA"]]
                for path in sorted(out.glob("*.apk")):
                    lines.append(hashlib.sha256(path.read_bytes()).hexdigest() + "  " + path.name)
                (out / "provenance.txt").write_text("\n".join(lines) + "\n")
            def publish(success=False, **overrides):
                result = subprocess.run(["bash", str(script)], env={**env, **overrides}, cwd=root,
                                        capture_output=True)
                self.assertEqual(result.returncode == 0, success, result.stderr)
                if not success:
                    self.assertEqual(git("rev-parse", "HEAD"), head)
                    self.assertFalse((root / "build").exists())
            first = out / "a-1.0.0-r1.apk"
            first.write_bytes(b"one")
            record()
            publish()
            second = out / "b-1.0.0-r2.apk"
            second.write_bytes(b"two")
            record()
            publish()
            second.rename(out / "b-1.0.0-r1.apk")
            record()
            publish(GITHUB_SHA="f"*40)
            publish(PATCH_SHA="b"*64)
            first.write_bytes(b"tampered")
            publish()
            first.write_bytes(b"one")
            publish(success=True)
            self.assertEqual(len(list((root / "build").glob("*.apk"))), 2)
