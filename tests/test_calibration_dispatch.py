"""Calibration through the real ledger and dispatcher, with offline worker replies."""
import json
import unittest
from unittest.mock import patch

from hunchhive import dispatch, evidence, presentation, selection

if __package__:
    from . import test_evidence as fixtures
else:
    import test_evidence as fixtures


class CalibrationDispatchTests(unittest.TestCase):
    def setUp(self):
        # Reuse the fully reviewable manuscript, snapshots and stub worker.
        self.case = fixtures.EvidenceTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.hive, self.pid = self.case.hive, self.case.pid
        self.hive.propose(self.pid, self.case.spec())

    def reference(self, source="S003", *, pid=None, revise=False):
        spec = dict(title="Spelling variants", claim="Some variants may be transcription errors.",
                    test="Ask two annotators to compare the originals.", options=[],
                    evidence=[dict(source=source, text="Two spellings appear.", locator="row A")])
        change = dict(lid="HH-002", version=1, reason="Re-check the scope") if revise else {}
        return self.hive.propose(pid or self.pid, spec, **change)

    def appraisal(self, version=1, *, pid=None):
        return selection.appraise(
            self.hive, pid or self.pid, "HH-002", version,
            dict(independent=True, scientific=3, technical=2, probability=.4,
                 rationale=f"Compare spelling variants against a second transcription, round {version}."),
            human=True)

    def example(self, record, *, lid="HH-002", version=1, name="sample", **meta):
        fields = dict(kind="human-calibration", name=name, version="c1", uri="urn:example:" + name,
                      access="public", license="fixture", verification="synthetic", status="active",
                      transformation="omit names and identifiers", reference=dict(lead=lid, version=version))
        fields.update(meta)
        return self.hive.source(self.pid, fields, json.dumps(record).encode(), masked=True,
                                view=record["rationale"].encode())["id"]

    def job(self, sid):
        return dict(role="mock-grader", model="test", lead="HH-001", version=1, calibration=sid)

    def candidate(self, sid):
        c = self.case
        c.measure(17)
        c.task("librarian", dict(novelty="variant", citations=[dict(source="S002", locator="A")]),
               sources=["S002"])
        c.task("peer-reviewer", {})
        c.task("auditor", dict(checks=dict.fromkeys(evidence.CHECKS, True)))
        for _ in range(2):
            result = c.task("mock-grader", dict(scientific=4, technical=3, probability=.6), calibration=sid)
            self.assertEqual(result["status"], "complete", result["summary"])
        self.assertEqual(c.nominate()["status"], "candidate")
        self.assertEqual(len(presentation.publishable(self.hive, self.hive.get(self.pid))), 1)
        c.no_live.assert_not_called()

    def test_same_source_without_parents_and_explicit_union(self):
        self.reference("S001")
        record = self.appraisal()
        for name, lid, meta in (("bare", "HH-002", {}), ("qualified", "P001/HH-002", dict(parents=["S003"]))):
            sid = self.example(record, name=name, lid=lid, **meta)
            parents = self.hive.get(self.pid)["sources"][sid]["parents"]
            self.assertCountEqual(parents, ["S001", *meta.get("parents", [])])
            with self.assertRaisesRegex(ValueError, "同源材料"):
                dispatch.preview(self.hive, self.pid, self.job(sid))

    def test_independent_human_example_and_withdrawal(self):
        self.reference()
        record = self.appraisal()
        sid = self.example(record, lid="p001/hh-002")
        self.assertEqual(self.hive.get(self.pid)["sources"][sid]["parents"], ["S003"])
        packet = dispatch.preview(self.hive, self.pid, self.job(sid))
        self.assertIn(record["rationale"], packet["prompt"])
        self.assertNotIn("HH-002", packet["prompt"])
        self.assertNotIn("S003", packet["sources"])
        self.candidate(sid)
        self.hive.invalidate(self.pid, "S003", "withdrawn", "Fixture withdrawn")
        p = self.hive.get(self.pid)
        self.assertEqual(p["sources"][sid]["status"], "blocked")
        for lead in p["leads"].values():
            self.assertEqual(lead["status"], "invalid")
        self.assertEqual(len(p["leads"]["HH-001"]["history"][0]["grades"]), 2)
        self.assertEqual(presentation.publishable(self.hive, p), [])
        after = presentation.export(self.hive, self.pid, self.case.d / "after", "catalog")
        self.assertFalse((after.parent / "HH-001.html").exists())

    def test_legacy_candidate_cannot_republish_after_reference_changes(self):
        self.reference()
        sid = self.example(self.appraisal())
        with self.hive.transaction() as db:
            p = self.hive.read(db, self.pid)
            p["sources"][sid].pop("parents", None)
            self.hive.save(db, p, "fixture", "Older registration without parents")
        self.candidate(sid)
        self.hive.invalidate(self.pid, "S003", "withdrawn", "Fixture withdrawn")
        p = self.hive.get(self.pid)
        self.assertEqual(p["leads"]["HH-001"]["status"], "candidate")
        self.assertEqual(p["leads"]["HH-002"]["status"], "invalid")
        with self.assertRaisesRegex(ValueError, "校准参考"):
            presentation.export(self.hive, self.pid, self.case.d / "withdrawn", "catalog")
        self.assertFalse((self.case.d / "withdrawn").exists())

    def test_version_change_while_grading_and_relabelled_archived_appraisal(self):
        self.reference()
        old = self.appraisal()
        sid = self.example(old)

        def revise_during_call(prompt, model, **kwargs):
            self.reference(revise=True)
            return dict(status="complete", requested_model=model, actual_model=model, thread="offline",
                        result=dict(summary="Independent returned grade.", verdict="support",
                                    scientific=4, technical=3, probability=.6))

        result = dispatch.run(self.hive, self.pid, self.job(sid), invoke=revise_during_call)
        self.assertEqual(result["status"], "failed")
        self.assertIn("版本", result["summary"])
        self.assertFalse(self.case.lead()["grades"])
        with self.assertRaisesRegex(ValueError, "版本"):
            self.example(old, name="stale")
        # A new URI, fresh version label and stripped raw record do not make
        # the archived human rationale a new appraisal.
        for label, lid in (("relabeled", "HH-002"), ("external", "practice/other")):
            copied = self.example(dict(rationale=json.dumps({label: old["rationale"]})),
                                  lid=lid, version=2, name=label)
            with self.assertRaisesRegex(ValueError, "人工评价"):
                dispatch.preview(self.hive, self.pid, self.job(copied))
        fresh = self.example(self.appraisal(2), version=2, name="fresh")
        dispatch.preview(self.hive, self.pid, self.job(fresh))

    def test_grant_does_not_erase_shared_ancestor(self):
        base = dict(name="Extract", kind="record", version="1", status="active",
                    license="fixture", verification="synthetic")
        raw = b"Extract of the target observations"
        self.hive.source(self.pid, dict(base, uri="urn:fixture:local", access="local", parents=["S001"]), raw)
        copy = self.hive.source(self.pid, dict(base, uri="urn:fixture:granted", access="public"), raw,
                                authorization=b"Explicit fixture grant for this extract", human=True)["id"]
        self.assertTrue(self.hive.get(self.pid)["sources"][copy]["grant"]["overrides"])
        self.reference(copy)
        sid = self.example(self.appraisal())
        with self.assertRaisesRegex(ValueError, "同源材料"):
            dispatch.preview(self.hive, self.pid, self.job(sid))

    def test_reused_public_copy_and_foreign_revision_during_export(self):
        other = self.hive.new("Separate case", dict(max_calls=5, max_workers=1, max_minutes=10), {})["id"]
        meta = dict(name="Variants", kind="record", version="1", uri="urn:fixture:variants",
                    status="active", access="public", license="fixture", verification="fixture")
        local, foreign = [self.hive.source(pid, meta, b"Public example")["id"] for pid in (self.pid, other)]
        self.assertEqual(self.hive.share(other, self.pid, foreign)["id"], local)
        self.reference(foreign, pid=other)
        sid = self.example(self.appraisal(pid=other))
        self.assertEqual(self.hive.get(self.pid)["sources"][sid]["parents"], [local])
        self.candidate(sid)
        render = presentation.render_catalog

        def revise(*args, **kwargs):
            result = render(*args, **kwargs)
            self.reference(foreign, pid=other, revise=True)
            return result

        destination = self.case.d / "stale"
        with patch.object(presentation, "render_catalog", side_effect=revise):
            with self.assertRaisesRegex(ValueError, "校准参考条目版本"):
                presentation.export(self.hive, self.pid, destination, "catalog")
        self.assertFalse(destination.exists())

    def test_cross_project_requires_public_import(self):
        other = self.hive.new("Separate case", dict(max_calls=5, max_workers=1, max_minutes=10),
                              dict(gpus=0, gpu_hours=0, hours=1, assets=[]))["id"]
        meta = dict(name="Variants", kind="record", version="1", uri="urn:fixture:variants",
                    status="active", access="public", license="fixture", verification="fixture")
        root = self.hive.source(other, meta, b"Unrelated spelling case")["id"]
        self.reference(root, pid=other)
        record = self.appraisal(pid=other)
        with self.assertRaisesRegex(ValueError, "共享"):
            self.example(record)
        local = self.hive.share(other, self.pid, root)["id"]
        sid = self.example(record, lid=f"{other}/HH-002")
        self.assertEqual(self.hive.get(self.pid)["sources"][sid]["parents"], [local])
        dispatch.preview(self.hive, self.pid, self.job(sid))
        restricted = self.hive.source(other, dict(meta, uri="urn:fixture:restricted", access="authorized"),
                                      b"Authorized for the other project only")["id"]
        self.reference(restricted, pid=other, revise=True)
        with self.assertRaisesRegex(ValueError, "公开"):
            self.example(self.appraisal(2, pid=other), version=2, name="restricted")
        with self.assertRaisesRegex(ValueError, "版本"):
            dispatch.preview(self.hive, self.pid, self.job(sid))


if __name__ == "__main__":
    unittest.main()
