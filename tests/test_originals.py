"""Offline checks. No original artwork or Poppler installation required."""

import hashlib
import importlib.util
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "tools/history/extract_originals.py"
SPEC = importlib.util.spec_from_file_location("extract_originals", SCRIPT)
originals = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(originals)


class OriginalFiguresTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dest = self.root / "out"

    def stub_papers(self):
        hashes = {}
        for name in originals.SHA256:
            data = name.encode()
            (self.root / name).write_bytes(data)
            hashes[name] = hashlib.sha256(data).hexdigest()
        patched = patch.dict(originals.SHA256, hashes)
        patched.start()
        self.addCleanup(patched.stop)

    def test_cli_missing_pdf(self):
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--papers", str(self.root),
             "--dest", str(self.dest)], capture_output=True, text=True, cwd=self.root)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing local PDF", result.stderr)
        self.assertFalse(self.dest.exists())

    def test_one_changed_byte_stops_before_poppler(self):
        self.stub_papers()
        (self.root / "dyt.pdf").write_bytes(b"dyt.pdF")
        with patch.object(subprocess, "check_output") as poppler:
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch: dyt.pdf"):
                originals.extract(self.root, self.dest)
            poppler.assert_not_called()
        self.assertFalse(self.dest.exists())

    def test_seven_local_outputs(self):
        self.stub_papers()
        expected = {
            "resnet-curves.png": b"resnet.pdf:1",
            "resnet-block.png": b"resnet.pdf:2",
            "highway.png": b"highway.pdf:5",
            "lora-block.png": b"lowrank.pdf:1",
            "dyt-ln.png": b"dyt.pdf:3",
            "dyt-tanh.png": b"dyt.pdf:3",
            "dyt-tokens.png": b"dyt.pdf:4",
        }
        seen = set()

        def poppler(command, *, input):
            self.assertEqual(command[:3], ["pdftocairo", "-png", "-singlefile"])
            self.assertEqual(command[-2:], ["-", "-"])
            page = command[command.index("-f") + 1]
            self.assertEqual(page, command[command.index("-l") + 1])
            crop = tuple(int(command[command.index(flag) + 1])
                         for flag in ("-x", "-y", "-W", "-H"))
            seen.add((input, page, crop))
            return (b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + struct.pack(">II", *crop[2:])
                    + input + b":" + page.encode() + b"\0\0\0\0IEND\xaeB\x60\x82")

        with patch.object(subprocess, "check_output", side_effect=poppler):
            originals.extract(self.root, self.dest)
        self.assertEqual(len(seen), 7)
        self.assertEqual({p.name: p.read_bytes()[24:-12] for p in self.dest.iterdir()}, expected)

    def test_invalid_render_leaves_no_outputs(self):
        self.stub_papers()
        with patch.object(subprocess, "check_output", return_value=b"truncated"):
            with self.assertRaisesRegex(ValueError, "Unexpected PNG"):
                originals.extract(self.root, self.dest)
        self.assertFalse(self.dest.exists())

    def test_late_failure_leaves_no_outputs(self):
        self.stub_papers()
        with patch.object(originals, "render", side_effect=[b"ok"] * 6 + [OSError("failed")]):
            with self.assertRaisesRegex(OSError, "failed"):
                originals.extract(self.root, self.dest)
        self.assertFalse(self.dest.exists())

    def test_conflicting_file_protected(self):
        self.stub_papers()
        self.dest.mkdir()
        existing = self.dest / "dyt-tokens.png"
        existing.write_bytes(b"keep")
        with patch.object(originals, "render", return_value=b"new"):
            with self.assertRaises(FileExistsError):
                originals.extract(self.root, self.dest)
        self.assertEqual(list(self.dest.iterdir()), [existing])
        self.assertEqual(existing.read_bytes(), b"keep")


if __name__ == "__main__":
    unittest.main()
