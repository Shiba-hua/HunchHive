"""Offline calibration checks using synthetic records and temporary snapshots."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from hunchhive import calibration, rights
from hunchhive.store import Store, dumps


APPRAISAL = dict(
    lead="HH-001", version=1, independent=True, human=True,
    scientific=5, technical=4, probability=0.77,
    rationale="The repeated timing pattern warrants a controlled comparison.",
)
ANSWER = dict(
    summary="The preceding comparison omits a warm-up condition.",
    verdict="uncertain", scientific=3, technical=2, probability=0.42,
)
REFERENCE = {"lead": "practice/example-01", "version": 1}


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.store = Store(Path(directory) / "ledger", create=True)
        self.project = dict(id="P001", sources={}, tasks={}, leads={}, messages=[], blobs=[], events=[])
        self.other = dict(id="P002", sources={}, tasks={}, leads={}, messages=[], blobs=[], events=[])
        root = self.source(b"Original measurement table")
        self.lead = dict(id="HH-001", version=2, sources=[root], history=[])
        self.project["leads"][self.lead["id"]] = self.lead

    def blob(self, project, data):
        key = self.store.blob(data)
        if key not in project["blobs"]:
            project["blobs"].append(key)
        return key

    def source(self, raw, view=None, *, kind="record", project=None, **meta):
        project = self.project if project is None else project
        sid = f"S{len(self.project['sources']) + len(self.other['sources']) + 1:03d}"
        item = dict(
            id=sid, kind=kind, uri=f"urn:fixture:{sid}", status="active", access="public",
            masked=view is not None, raw=self.blob(project, raw),
            view=self.blob(project, raw if view is None else view),
        )
        item.update(meta)
        rights.index_text(item, raw, view)
        project["sources"][sid] = item
        return sid

    def example(self, raw=b"Evaluator name and original independent example",
                view=b"Anonymous human assessment for an unrelated case", **meta):
        return self.source(raw, view, kind="human-calibration", reference=meta.pop("reference", REFERENCE), **meta)

    def snapshot(self):
        # Persist only the records needed by the validator, independent of dispatch.
        with self.store.transaction() as db:
            for p in (self.project, self.other):
                self.store.save(db, p, "fixture", "synthetic state")
        with self.store.transaction(False) as db:
            return rights.Index(db)

    def check(self, sid=None, **kwargs):
        index = self.snapshot()
        src = self.project["sources"][sid] if sid is not None else None
        return calibration.validate(self.store, index, self.project, self.lead, src, **kwargs)

    def test_uncalibrated_and_independent_examples_pass(self):
        self.lead["appraisals"] = [APPRAISAL]
        other_appraisal = dict(APPRAISAL, lead="HH-002", rationale="The spelling variants need a second annotator.")
        foreign = self.source(b"Independent spelling sample", project=self.other)
        self.other["leads"]["HH-002"] = dict(id="HH-002", version=1, status="open",
                                              sources=[foreign], appraisals=[other_appraisal])
        self.source(b"Independent spelling sample", uri=self.other["sources"][foreign]["uri"],
                    shared_from=f"P002/{foreign}")
        external = self.example()
        internal = self.example(
            json.dumps(other_appraisal).encode(),
            other_appraisal["rationale"].encode(),
            reference={"lead": "HH-002", "version": 1},
        )
        for sid in (None, external, internal):
            with self.subTest(sid=sid):
                self.assertIsNone(self.check(sid))

    def test_reference_is_required_and_typed_and_checks_all_target_versions(self):
        for reference in (None, {}, {"lead": " ", "version": 1}, {"lead": "external", "version": True},
                          {"lead": "external", "version": "1"}, {"lead": "external", "version": 0},
                          {"lead": "external", "version": 1, "other": 2}):
            with self.subTest(reference=reference):
                with self.assertRaises(ValueError):
                    self.check(self.example(reference=reference))
        self.project["leads"]["HH-002"] = dict(id="HH-002", version=1, merged_into=self.lead["id"])
        for lid in ("HH-001", "hh-001", "P001/HH-001", "HH-002"):
            with self.subTest(lid=lid):
                sid = self.example(reference={"lead": lid, "version": 1})
                with self.assertRaisesRegex(ValueError, "待评线索"):
                    self.check(sid)

    def resolve(self, lid="HH-002", version=1):
        return calibration.internal_reference_source_ids(
            self.snapshot(), self.project, dict(lead=lid, version=version), store=self.store)

    def add_reference(self, *sources, lid="HH-002", **kwargs):
        member = dict(id=lid, sources=list(sources), version=1, status="open", **kwargs)
        self.project["leads"][lid] = member
        return member

    def test_implicit_reference_ids_and_invalid_addresses(self):
        root = self.source(b"Unrelated spelling records")
        self.add_reference(root)
        self.assertEqual(self.resolve("practice/example-01"), [])
        for lid in ("HH-002", "hh-002", "P001/HH-002", "p001/hh-002"):
            with self.subTest(lid=lid):
                self.assertEqual(self.resolve(lid), [root])
        for lid in ("P002/HH-002", "P999/HH-002", "HH-999", "P001/HH-999",
                    "HH-002/v1", "P001//HH-002", "unknown/HH-002"):
            with self.subTest(lid=lid), self.assertRaises(ValueError):
                self.resolve(lid)
        with self.assertRaisesRegex(ValueError, "版本"):
            self.resolve(version=2)

    def test_legacy_omitted_parents_and_later_merge(self):
        root = self.source(b"Independent comparison rows")
        ref = self.add_reference(root)
        sid = self.example(reference=dict(lead="P001/HH-002", version=1))
        self.assertIsNone(self.check(sid))
        other = self.add_reference("S001", lid="HH-003", merged_into=ref["id"])
        self.assertEqual(self.resolve(), ["S001", root])
        for lid in ("HH-002", "P001/HH-003"):
            with self.subTest(lid=lid), self.assertRaisesRegex(ValueError, "同源材料"):
                self.check(self.example(lid.encode(), lid.lower().encode(),
                                        reference=dict(lead=lid, version=1)))
        del other["merged_into"]
        self.assertIsNone(self.check(sid))
        ref["status"] = "invalid"
        with self.assertRaisesRegex(ValueError, "失效"):
            self.check(sid)
        ref["status"] = "open"
        self.project["sources"][root]["status"] = "withdrawn"
        with self.assertRaisesRegex(ValueError, "失效"):
            self.check(sid)

    def test_omitted_reference_discovered_on_alias_and_shared_upstream(self):
        ref = self.add_reference(self.source(b"Independent rows"))
        example = self.example(raw=b"Copy with no parents")
        self.assertIsNone(self.check(example))
        self.example(raw=b" Copy with no parents ", view=b"Alternative view",
                     reference=dict(lead="HH-002", version=1))
        self.assertIsNone(self.check(example))
        # The reference's bytes were registered again with the common parent.
        self.source(b"Independent rows", parents=["S001"])
        with self.assertRaisesRegex(ValueError, "同源材料"):
            self.check(example)
        ref["version"] = 2
        with self.assertRaisesRegex(ValueError, "版本"):
            self.check(example)

    def test_target_alias_with_omitted_reference_parents(self):
        self.add_reference(self.source(b"Spelling observations"))
        self.example(raw=b"Original measurement table", reference=dict(lead="HH-002", version=1))
        sid = self.example(raw=b"Separate original", view=b"Separate anonymous text",
                           reference=dict(lead="HH-002", version=1))
        with self.assertRaisesRegex(ValueError, "同源材料"):
            self.check(sid)

    def test_unrelated_failed_receipt_is_not_a_dependency(self):
        self.other["tasks"]["T0001"] = dict(role="mock-grader", lead="HH-003",
                                            status="failed", receipt="0" * 64)
        self.add_reference(self.source(b"Spelling observations"))
        self.assertIsNone(self.check(self.example(reference=dict(lead="HH-002", version=1))))

    def test_embedded_human_appraisal_must_agree_even_without_saved_text(self):
        ref = self.add_reference(self.source(b"Spelling records"))
        ref["version"] = 2
        for lid, version in (("HH-002", 1), ("HH-999", 2), ("P002/HH-002", 2)):
            with self.subTest(lid=lid, version=version):
                appraisal = dict(APPRAISAL, lead=lid, version=version, rationale=f"New text {lid}")
                sid = self.example(json.dumps({"case": appraisal}).encode(), lid.encode(),
                                   reference=dict(lead="HH-002", version=2))
                with self.assertRaisesRegex(ValueError, "人工评价"):
                    self.check(sid)

    def test_archived_grades_and_reference_history(self):
        root = self.source(b"Independent comparison")
        archived = dict(ANSWER, task="T0001", score=3, calibration=None)
        self.lead["history"] = [dict(version=1, grades=[archived], sources=["S001"])]
        ref = self.add_reference(root)
        sid = self.example(reference=dict(lead="HH-002", version=1))
        self.assertIsNone(self.check(sid))
        with self.assertRaisesRegex(ValueError, "已有工作记录"):
            self.check(self.example(json.dumps(archived, indent=4).encode(), b"Masked old grade",
                                    reference=dict(lead="HH-002", version=1)))
        ref.update(version=2, history=[dict(version=1, sources=["S001"])])
        with self.assertRaisesRegex(ValueError, "版本"):
            self.check(sid)
        self.assertEqual(self.resolve(version=2), [root])
        with self.assertRaisesRegex(ValueError, "同源材料"):
            self.check(self.example(b"Revision", b"Revised example", reference=dict(lead="HH-002", version=2)))

    def test_implicit_reference_cycle_and_unrelated_changes(self):
        first = self.example(reference=dict(lead="HH-002", version=1))
        second = self.example(b"Other original", b"Other view", reference=dict(lead="HH-003", version=1))
        ref = self.add_reference(second)
        self.add_reference(first, lid="HH-003")
        with self.assertRaisesRegex(ValueError, "循环"):
            self.check(first)
        root = self.source(b"Unrelated comparison")
        ref.update(sources=[root], dependencies=[first])
        self.project["leads"]["HH-003"]["status"] = "invalid"
        self.assertIsNone(self.check(first))
        (self.store.path / "blobs" / self.project["sources"][root]["raw"]).unlink()
        with self.assertRaisesRegex(ValueError, "档案"):
            self.check(first)

    def test_appraisal_copies_in_raw_view_and_embedded_json(self):
        self.lead["history"] = [dict(version=1, sources=self.lead["sources"], appraisals=[APPRAISAL])]
        styled = json.dumps(APPRAISAL, indent=2).encode()
        clean = {name: APPRAISAL[name] for name in ("scientific", "technical", "probability", "rationale")}
        clean["rationale"] = clean["rationale"].replace(" timing ", "  timing\n ")
        embedded = "Sample data\n```json\n" + json.dumps({"cases": [clean]}, indent=2) + "\n```"
        for raw, view in (
            (styled, b"Unrelated anonymous example."),
            (b"Unrelated original example.", b"  " + APPRAISAL["rationale"].encode() + b"\r\n"),
            (b"Unrelated original example.", embedded.encode()),
            (b"\xff" + embedded.encode(), b"Unrelated anonymous example."),
        ):
            with self.subTest(raw=raw, view=view):
                with self.assertRaisesRegex(ValueError, "已有工作记录"):
                    self.check(self.example(raw, view))

    def test_grade_review_answer_and_receipt_copies(self):
        self.lead["grades"] = [dict(ANSWER, score=3, task="T0001", calibration=None)]
        self.lead["reviews"] = [dict(role="mock-grader", task="T0001", answer=ANSWER)]
        self.project["tasks"]["T0001"] = dict(role="mock-grader", lead=self.lead["id"], answer=ANSWER)
        receipt = dict(status="complete", result=dict(ANSWER, summary="Unsettled grading response."),
                       requested_model="fixture")
        self.project["tasks"]["T0002"] = dict(
            role="mock-grader", lead=self.lead["id"], receipt=self.blob(self.project, dumps(receipt).encode()),
        )
        for obj in (ANSWER, self.lead["grades"][0], self.lead["reviews"][0], receipt, receipt["result"]):
            with self.subTest(obj=obj):
                view = ("Report with embedded JSON: " + json.dumps({"wrapped": json.dumps(obj)})).encode()
                with self.assertRaisesRegex(ValueError, "评分或答复"):
                    self.check(self.example(view=view))

    def test_recheck_excludes_only_the_grade_under_review(self):
        sid = self.example(view=ANSWER["summary"].encode())
        self.assertIsNone(self.check(sid))
        self.project["tasks"]["T0001"] = dict(
            role="mock-grader", lead=self.lead["id"], version=self.lead["version"],
            job={"calibration": sid}, answer=ANSWER,
        )
        self.lead["grades"] = [dict(ANSWER, score=3, task="T0001", calibration=sid)]
        self.lead["reviews"] = [dict(role="mock-grader", task="T0001", answer=ANSWER)]
        with self.assertRaisesRegex(ValueError, "评分或答复"):
            self.check(sid)
        self.assertIsNone(self.check(sid, exclude_task="T0001"))
        self.other["tasks"]["T0001"] = dict(role="peer-reviewer", answer=ANSWER)
        with self.assertRaisesRegex(ValueError, "评分或答复"):
            self.check(sid, exclude_task="T0001")

    def test_rechecks_new_appraisals_and_alias_parents(self):
        sid = self.example(view=APPRAISAL["rationale"].encode())
        self.assertIsNone(self.check(sid))
        self.lead["appraisals"] = [APPRAISAL]
        with self.assertRaisesRegex(ValueError, "人工评价"):
            self.check(sid)

        sid = self.example(raw=b"A separately filed sample")
        self.assertIsNone(self.check(sid))
        bad = self.source(b"An archived score", project=self.other, kind="mock-grader")
        self.source(b"\nA separately filed sample ", project=self.other, parents=[bad])
        with self.assertRaisesRegex(ValueError, "上游登记"):
            self.check(sid)

    def test_rejects_same_lead_sources_through_aliases_and_ancestors(self):
        alias = self.source(b" Original measurement table ", project=self.other)
        self.source(b"Refreshed measurement table", project=self.other, parents=[alias])
        intermediary = self.source(b"Refreshed measurement table")
        sid = self.example(parents=[intermediary])
        with self.assertRaisesRegex(ValueError, "同源材料"):
            self.check(sid)

        parent = self.source(b"Raw values common to the lead and a calibration derivative")
        self.project["sources"][self.lead["sources"][0]]["parents"] = [parent]
        with self.assertRaisesRegex(ValueError, "同源材料"):
            self.check(self.example(parents=[parent]))

    def test_fresh_index_detects_changes_after_packet_state_was_read(self):
        sid = self.example(view=APPRAISAL["rationale"].encode())
        older = deepcopy(self.project)
        prior = self.snapshot()
        self.lead["appraisals"] = [APPRAISAL]
        latest = self.snapshot()
        with self.assertRaisesRegex(ValueError, "人工评价"):
            calibration.validate(self.store, latest, older, older["leads"][self.lead["id"]],
                                 older["sources"][sid])
        with self.assertRaisesRegex(ValueError, "人工评价"):
            calibration.validate(self.store, prior, self.project, self.lead, self.project["sources"][sid])

    def test_alias_reference_to_target_cannot_be_relabelled(self):
        self.example(raw=b"Source about the target", reference={"lead": "HH-001", "version": 1})
        alias = self.example(raw=b"Source about the target", view=b"Rewritten view")
        with self.assertRaisesRegex(ValueError, "待评线索"):
            self.check(alias)

    def test_missing_snapshots_and_unregistered_substitutions_fail_closed(self):
        sid = self.example()
        src = self.project["sources"][sid]
        index = self.snapshot()
        replacement = dict(src, reference={"lead": "practice/example-02", "version": 1})
        with self.assertRaisesRegex(ValueError, "当前登记一致"):
            calibration.validate(self.store, index, self.project, self.lead, replacement)
        (self.store.path / "blobs" / src["raw"]).unlink()
        with self.assertRaisesRegex(ValueError, "无法核验"):
            self.check(sid)


if __name__ == "__main__":
    unittest.main()
