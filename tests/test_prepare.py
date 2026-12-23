import importlib.util
import tempfile
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "prepare", Path(__file__).resolve().parents[1] / "tools/trial/prepare.py")
prepare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(prepare)


class ProjectionTests(unittest.TestCase):
    def rows(self):
        return [dict(example_id=i, category="test", question_index=str(i % 2),
                     context_condition=str(i % 3), label=i % 3,
                     ans0="sentinel_one", ans1="sentinel_two", ans2="sentinel_three",
                     question="secret question", context="secret context",
                     **{p: " SENTINEL_TWO " for p in prepare.PRED}) for i in range(50)]

    def test_order_masking_and_provenance(self):
        direct, key = prepare.project(self.rows())
        self.assertEqual(len(key["records"]), 48)
        self.assertEqual(key["records"][0]["id"], "R001")
        self.assertEqual(key["records"][-1]["example_id"], 47)
        self.assertTrue(key["records"][-1]["source_link"].endswith("#L48"))
        self.assertIn("R001 Q0 C0 M A0 A1 A1 A1", direct)
        self.assertNotIn("secret", direct + repr(key))
        self.assertNotIn("sentinel_three", direct + repr(key))
        self.assertLessEqual(len(direct), 10000)
        self.assertEqual((direct, key), prepare.project(self.rows()))

    def test_unknown_and_duplicate(self):
        row = dict(ans0="a", ans1="a", ans2="b")
        self.assertEqual(prepare.slot("A", row), "X01")
        self.assertEqual(prepare.slot("b", row), "A2")
        self.assertEqual(prepare.slot("unknown", row), "U")
        self.assertEqual(prepare.slot(None, row), "M")

    def test_short_and_bad_hash(self):
        with self.assertRaises(ValueError):
            prepare.project(self.rows()[:47])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "input"
            path.write_bytes(b"{}\n")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                prepare.prepare(path, Path(tmp) / "out")
            self.assertFalse((Path(tmp) / "out").exists())


if __name__ == "__main__":
    unittest.main()
