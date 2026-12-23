"""Exercise installation using a temporary standalone Git checkout and home."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from install import MARKER, PLUGIN_MANIFEST, RUNTIME, SKILL


SOURCE = Path(__file__).resolve().parents[1]
MAIN = """\
import json
from pathlib import Path
import sys

if sys.argv[1:] == ["doctor"]:
    assert Path.home().name == "home"
    assert Path(__file__).with_name("__init__.py").is_file()
    print("doctor ok")
else:
    print(json.dumps([str(Path.cwd()), sys.argv[1:]]))
"""


class InstallTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="hh install '")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / "checkout"
        self.prefix = self.root / "test home"
        self.cwd = self.root / "research workspace"
        self.repo.mkdir()
        self.cwd.mkdir()
        self.env = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": str(self.root / "home"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
        }
        Path(self.env["HOME"]).mkdir()
        self.git("init", "-q")
        shutil.copyfile(SOURCE / "install.py", self.repo / "install.py")
        shutil.copyfile(SOURCE / "hh", self.repo / "hh").chmod(0o755)
        for part in RUNTIME[1:]:
            self.write(part, MAIN if part.endswith("__main__.py") else "")
        self.write("LICENSE", "Test package license.\n")
        self.write(SKILL, "---\nname: hunchhive\ndescription: Test skill.\n---\n")
        self.write("hunchhive/extra.py", "Tracked outside the allowlist.\n")
        shutil.copyfile(SOURCE / PLUGIN_MANIFEST, self.write(PLUGIN_MANIFEST, ""))
        self.git("add", "--", *RUNTIME, SKILL, PLUGIN_MANIFEST, "hunchhive/extra.py")
        self.target = self.prefix / ".agents" / "skills" / "hunchhive"

    def write(self, relative, content):
        destination = self.repo / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content, encoding="utf-8")
        return destination

    def run_process(self, *command, cwd=None, check=True):
        result = subprocess.run(
            command, cwd=cwd or self.cwd, env=self.env,
            capture_output=True, text=True, timeout=20,
        )
        if check:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def git(self, *args):
        return self.run_process("git", *args, cwd=self.repo)

    def install(self, *args, check=True):
        return self.run_process(
            sys.executable, "-I", "-B", self.repo / "install.py",
            "--prefix", self.prefix, *args, check=check,
        )

    def test_standalone_index_snapshot_and_argument_forwarding(self):
        self.write("hunchhive/__main__.py", "raise SystemExit(99)\n")
        self.write("hunchhive/untracked.py", "Untracked material.\n")
        result = self.install()
        self.assertIn("doctor ok", result.stdout)
        self.assertTrue((self.target / "SKILL.md").is_file())
        self.assertEqual((self.target / "LICENSE").read_text(), "Test package license.\n")
        self.assertFalse((self.target / ".codex-plugin").exists())
        self.assertFalse((self.target / "hunchhive/extra.py").exists())
        self.assertFalse((self.target / "hunchhive/untracked.py").exists())
        args = ["echo", "spaces and 'quotes'", "$HOME", "a;b", "--", ""]
        result = self.run_process(self.target / "hh", *args)
        self.assertEqual(json.loads(result.stdout), [str(self.cwd), args])
        self.assertFalse((self.target / "hunchhive/__pycache__").exists())

    def test_idempotent_update_and_uninstall_preserve_research(self):
        notes = self.prefix / "research.db"
        self.install()
        notes.write_bytes(b"research")
        marker = self.target / MARKER
        before = marker.stat().st_ino, marker.stat().st_mtime_ns
        self.assertIn("Already installed", self.install().stdout)
        self.assertEqual((marker.stat().st_ino, marker.stat().st_mtime_ns), before)
        self.write(SKILL, "Updated skill.\n")
        self.git("add", "--", SKILL)
        self.install()
        self.assertEqual((self.target / "SKILL.md").read_text(), "Updated skill.\n")
        self.install("--uninstall")
        self.install("--uninstall")
        self.assertFalse(self.target.exists())
        self.assertEqual(notes.read_bytes(), b"research")

    def test_doctor_failure_leaves_previous_install(self):
        self.install()
        marker = (self.target / MARKER).read_bytes()
        self.write("hunchhive/__main__.py", "raise SystemExit(17)\n")
        self.git("add", "--", "hunchhive/__main__.py")
        result = self.install(check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("doctor failed with exit status 17", result.stderr)
        self.assertEqual((self.target / MARKER).read_bytes(), marker)
        self.assertIn("doctor ok", self.run_process(self.target / "hh", "doctor").stdout)

    def test_refuses_unmanaged_and_changed_installs(self):
        self.target.mkdir(parents=True)
        notes = self.target / "research.db"
        notes.write_bytes(b"research")
        self.assertIn("unmanaged", self.install(check=False).stderr)
        self.assertIn("unmanaged", self.install("--uninstall", check=False).stderr)
        self.assertEqual(notes.read_bytes(), b"research")
        notes.unlink()
        self.target.rmdir()
        self.install()
        notes.write_bytes(b"research")
        self.assertIn("extra path", self.install("--uninstall", check=False).stderr)
        self.assertEqual(notes.read_bytes(), b"research")
        notes.unlink()
        (self.target / "SKILL.md").write_text("Local notes", encoding="utf-8")
        self.assertIn("changed", self.install(check=False).stderr)
        self.assertEqual((self.target / "SKILL.md").read_text(), "Local notes")

    def test_refuses_symlinked_install_parent_and_source_skill(self):
        self.prefix.mkdir()
        (self.prefix / ".agents").symlink_to(self.cwd, target_is_directory=True)
        self.assertIn("real directory", self.install(check=False).stderr)
        self.assertEqual(list(self.cwd.iterdir()), [])
        (self.prefix / ".agents").unlink()
        skill = self.repo / SKILL
        skill.unlink()
        skill.symlink_to(self.repo / "install.py")
        self.git("add", "--", SKILL)
        self.assertIn("tracked regular file", self.install(check=False).stderr)
        self.assertFalse(self.target.exists())

    def test_requires_staged_entry_point(self):
        self.git("rm", "--cached", "-f", "hunchhive/__main__.py")
        result = self.install(check=False)
        self.assertIn("missing from the Git index: hunchhive/__main__.py", result.stderr)
        self.assertFalse(self.target.exists())

    def test_plugin_marketplace_is_disjoint_from_standalone(self):
        self.install()
        self.install("--plugin")
        marketplace = self.prefix / "hunchhive-marketplace"
        data = json.loads((marketplace / ".agents/plugins/marketplace.json").read_text())
        runtime = marketplace / data["plugins"][0]["source"]["path"]
        manifest = json.loads((runtime / PLUGIN_MANIFEST).read_text())
        self.assertEqual(manifest["name"], "hunchhive")
        self.assertEqual((runtime / SKILL).parent.joinpath("../../hh").resolve(), runtime / "hh")
        self.assertTrue((runtime / SKILL).is_file())
        self.assertEqual((runtime / "LICENSE").read_text(), "Test package license.\n")
        self.assertIn("doctor ok", self.run_process(runtime / "hh", "doctor").stdout)
        self.install("--plugin", "--uninstall")
        self.assertFalse(marketplace.exists())
        self.assertTrue(self.target.is_dir())


if __name__ == "__main__":
    unittest.main()
