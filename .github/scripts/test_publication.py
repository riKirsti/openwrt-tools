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
    def test_combine_same_base_with_sdk_overlap(self):
        source = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("apply-update.sh", "combine-updates.sh", "validate-candidate.py", "sdk.env"):
                dest = root / ".github/scripts" / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / dest.relative_to(root), dest)
            recipes = []
            for name in ("protun-openwrt", "tailscale-rs"):
                recipe = root / "package" / name / "Makefile"
                recipe.parent.mkdir(parents=True)
                recipe.write_text(f"PKG_NAME:={name}\nPKG_VERSION:=1.0.0\nPKG_RELEASE:=1\n"
                                  f"PKG_SOURCE_COMMIT:={'a'*40}\nPKG_HASH:={'b'*64}\n")
                recipes.append(recipe)
            def git(*args):
                return subprocess.check_output(["git", *args], cwd=root)
            git("init", "-q")
            git("add", ".")
            git("-c", "user.name=fixture", "-c", "user.email=fixture@example.com", "commit", "-qm", "base")
            sdk = root / ".github/scripts/sdk.env"
            series = sdk.read_text().splitlines()[0].rsplit(".", 1)
            sdk.write_text(f"{series[0]}.{int(series[1])+1}\n" + sdk.read_text().split("\n", 1)[1])
            for recipe in recipes:
                recipe.write_text(recipe.read_text().replace("RELEASE:=1", "RELEASE:=2"))
            standard = git("diff", "--binary")
            git("restore", ".")
            recipe.write_text(recipe.read_text().replace("1.0.0", "1.0.1").replace("a"*40, "c"*40)
                              .replace("b"*64, "d"*64))
            tailscale = git("diff", "--binary")
            git("restore", ".")
            (root / "one").write_bytes(standard)
            (root / "two").write_bytes(tailscale)
            env = dict(os.environ, GITHUB_SHA=git("rev-parse", "HEAD").decode().strip(), GITHUB_OUTPUT="outputs",
                       STANDARD_SHA=hashlib.sha256(standard).hexdigest(), TAILSCALE_SHA=hashlib.sha256(tailscale).hexdigest())
            command = ["bash", ".github/scripts/combine-updates.sh", "one", "two", "combined"]
            self.assertNotEqual(subprocess.run(command, cwd=root, env=dict(env, STANDARD_SHA="0"*64),
                                               capture_output=True).returncode, 0)
            subprocess.run(command, cwd=root, env=env, check=True)
            self.assertEqual((root / "combined").read_bytes(), git("diff", "--cached", "--binary"))
            self.assertIn("PKG_RELEASE:=2", recipes[0].read_text())
            self.assertIn("PKG_VERSION:=1.0.1", recipes[1].read_text())
            self.assertIn("PKG_RELEASE:=1", recipes[1].read_text())

    def test_provenance_names_and_both_packages_are_required(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tools = root / ".github/scripts"
            tools.mkdir(parents=True)
            script = tools / "publish-apks.sh"
            shutil.copyfile(Path(__file__).with_name(script.name), script)
            (tools / "push-qualified.sh").write_text('test "$1" = main\n', newline='\n')
            def git(*args):
                return subprocess.check_output(["git", *args], cwd=root, text=True).strip()
            git("init", "-q")
            for name in ("a", "b"):
                package = root / "package" / name
                package.mkdir(parents=True)
                (package / "Makefile").write_text("PKG_VERSION:=1.0.0\nPKG_RELEASE:=1\n", newline="\n")
            git("add", ".")
            git("-c", "user.name=fixture", "-c", "user.email=fixture@example.com", "commit", "-qm", "base")
            head = git("rev-parse", "HEAD")
            out = root / "artifacts"
            out.mkdir()
            env = dict(os.environ, GITHUB_SHA=head, APK_DIR=out.as_posix(), PUBLISH_BRANCH="main", PATCH_SHA="a"*64)
            (out / "toolchain.txt").write_text("ghcr.io/openwrt/sdk@sha256:" + "a"*64 + "\n1.99.0\n" + "b"*40 + "\n", newline="\n")
            def record():
                lines = [head, env["PATCH_SHA"]]
                for path in sorted(out.glob("*.apk")):
                    lines.append(hashlib.sha256(path.read_bytes()).hexdigest() + "  " + path.name)
                (out / "provenance.txt").write_text("\n".join(lines) + "\n", newline="\n")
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
            self.assertEqual(len((root / "build/SHA256SUMS").read_text().splitlines()), 2)
            self.assertEqual(len(list((root / "build").glob("*.apk"))), 2)
