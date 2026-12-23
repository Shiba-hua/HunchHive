"""Selection and appraisal tests with synthetic ledger records."""
import json
from tempfile import TemporaryDirectory
import unittest

from hunchhive import selection
from hunchhive.store import Store


def fixture(lid="HH-001"):
    grades = [
        dict(task="T0001", scientific=2, technical=3, score=3, summary="Uses a simple comparison.",
             probability=0.25, calibration="S002"),
        dict(task="T0002", scientific=2, technical=1, score=2, summary="Limited to the observed cases.",
             probability=0.5, calibration=None),
        dict(task="T0000", scientific=5, technical=4, score=5, summary="Previous version.",
             probability=0.9, calibration=None),
    ]
    reviews = [
        dict(task="T0000", role="mock-grader", version=1, answer={"verdict": "support"}),
        dict(task="T0001", role="mock-grader", version=2, answer={"verdict": "support"}),
        dict(task="T0002", role="mock-grader", version=2, answer={"verdict": "uncertain"}),
        dict(task="T0003", role="librarian", version=2,
             answer=dict(verdict="support", summary="The cited method has a narrower scope.", novelty="variant",
                         citations=[dict(source="S003", locator="Methods")])),
        dict(task="T0004", role="red-team", version=2,
             answer=dict(verdict="challenge", summary="Group membership might explain the difference.")),
        dict(task="T0005", role="re-measurer", version=2, comparison=[
            dict(status="conflict", expected=17, observed=23, unit="records")],
             answer=dict(verdict="support", summary="Independent count completed.")),
        dict(task="T0006", role="peer-reviewer", version=2,
             answer=dict(verdict="uncertain", summary="The comparison needs a matched control.")),
    ]
    external = [
        dict(version=2, provider="dsh", status="complete",
             text="The effect may disappear after stratifying on group."),
        dict(version=2, provider="zcode", status="complete", verdict="challenge",
             text="A matching counterexample exists."),
        dict(version=2, provider="kimi-code", status="unavailable", reason="bridge_timeout"),
        dict(version=1, provider="dsh", status="complete", text="For the earlier claim."),
    ]
    return dict(id=lid, title="Check a difference between groups", claim="The comparison may generalize.",
                version=2, status="open", evidence=[dict(source="S001", locator="Table A", text="A gap.")],
                grades=grades, reviews=reviews, external=external, decisions=[])


class SelectionTests(unittest.TestCase):
    def test_snapshot_keeps_four_aspects_and_contrary_results(self):
        lead = fixture()
        record = selection.snapshot(lead)
        self.assertEqual(json.loads(json.dumps(record, allow_nan=False)), record)
        self.assertEqual(record["id"], lead["id"])
        self.assertEqual(record["version"], 2)
        self.assertEqual([(g["scientific"], g["technical"], g["score"]) for g in record["impact"]],
                         [(2, 3, 3), (2, 1, 2)])
        self.assertEqual([g["probability"] for g in record["subjective_chance"]], [0.25, 0.5])
        self.assertEqual([g["used_human_examples"] for g in record["calibration"]], [True, False])
        self.assertEqual(record["calibration"][0]["source"], "S002")
        self.assertEqual(record["novelty"][0]["answer"]["citations"], [{"source": "S003", "locator": "Methods"}])
        quality = record["evidence_quality"]
        self.assertEqual([r["task"] for r in quality["contrary"]], ["T0004", "T0005"])
        self.assertEqual(quality["contrary"][1]["comparison"][0]["observed"], 23)
        self.assertEqual(quality["checks"][-1]["answer"]["verdict"], "uncertain")
        self.assertEqual(record["independent_reviews"], lead["reviews"][1:])
        self.assertIn("stratifying", record["external"][0]["text"])
        self.assertEqual(quality["external_challenges"], [lead["external"][1]])
        self.assertEqual(record["external"][-1]["status"], "unavailable")
        self.assertEqual(record["human_appraisals"], [])
        self.assertEqual(record["audits"], [])

    def test_slate_includes_unrated_and_held_leads(self):
        rated = fixture()
        unrated = dict(fixture("HH-002"), grades=[], status="hold")
        merged = dict(fixture("HH-003"), merged_into=rated["id"])
        invalid = dict(fixture("HH-004"), status="invalid")
        p = {"leads": {lead["id"]: lead for lead in (invalid, unrated, merged, rated)}}
        self.assertEqual(selection.slate(p), [selection.snapshot(rated), selection.snapshot(unrated)])

    def test_nomination_snapshot_is_detached(self):
        lead = fixture()
        decision = dict(action="nominate", human=False, reason="Examine the size of the difference.",
                        selection=selection.snapshot(lead))
        lead["decisions"].append(decision)
        lead["status"] = "candidate"
        literature = next(r for r in lead["reviews"] if r["role"] == "librarian")
        literature["answer"]["citations"][0]["locator"] = "Changed"
        lead["external"][0]["text"] = "Later comment."
        lead["evidence"][0]["text"] = "New observation."
        self.assertEqual(decision["selection"], selection.snapshot(fixture()))
        self.assertNotIn("decisions", selection.snapshot(lead))


class AppraisalLedgerTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(self.enterContext(TemporaryDirectory()), create=True)
        self.pid = "P001"
        self.lid = "HH-001"
        with self.store.transaction() as db:
            self.store.save(db, dict(id=self.pid, leads={self.lid: fixture()}, events=[], blobs=[]),
                            "fixture", self.lid)
        self.appraisal = {"independent": True, "rationale": "Compare within each group before pursuing the claim."}

    def test_appraisal_requires_explicit_human_independence_and_current_version(self):
        original = self.store.get(self.pid)
        invalid_cases = [
            (2, self.appraisal, False),
            (2, self.appraisal, 1),
            (2, dict(self.appraisal, independent=False), True),
            (2, dict(self.appraisal, independent=1), True),
            (2, dict(self.appraisal, rationale="  "), True),
            (2, dict(self.appraisal, probability=float("nan")), True),
            (2, dict(self.appraisal, technical=True), True),
            (1, self.appraisal, True),
            (2.0, self.appraisal, True),
        ]
        for version, payload, human in invalid_cases:
            with self.subTest(version=version, payload=payload, human=human):
                with self.assertRaises(ValueError):
                    selection.appraise(self.store, self.pid, self.lid, version, payload, human=human)
        self.assertEqual(self.store.get(self.pid), original)

    def test_optional_appraisals_are_appended_and_excluded_from_later_versions(self):
        item = selection.appraise(self.store, self.pid, self.lid, 2, self.appraisal, human=True)
        following = selection.appraise(
            self.store, self.pid, self.lid, 2,
            dict(self.appraisal, scientific=2, technical=3, probability=0.1, novelty="Narrower application.",
                 evidence_quality="A matched comparison is missing."),
            human=True,
        )
        p = self.store.get(self.pid)
        self.assertEqual([r["version"] for r in (item, following)], [2, 2])
        self.assertIs(item["human"], True)
        self.assertEqual(selection.slate(p)[0]["human_appraisals"], [item, following])
        lead = p["leads"][self.lid]
        self.assertEqual((lead["status"], lead["decisions"]), ("open", []))
        later = selection.snapshot(dict(lead, version=3))
        self.assertEqual(later["human_appraisals"], [])
        self.assertEqual(later["impact"], [])
        self.assertEqual(self.store.verify()["integrity"], "ok")

    def test_audit_records_both_cohorts_and_references_independent_checks(self):
        payload = dict(cohort="high-rated", selection_reason="Highest group in the registered cohort.",
                       review_tasks=["T0004", "T0005"])
        high = selection.record_audit(self.store, self.pid, self.lid, 2, payload)
        lower = selection.record_audit(
            self.store, self.pid, self.lid, 2,
            dict(payload, cohort="sampled-lower-rated", selection_reason="Drawn from the lower group in a second round.",
                 review_tasks=["T0006"]),
        )
        state = self.store.get(self.pid)
        for tasks in (["T0000"], ["T0001"], ["T9999"], ["T0004", "T0004"], []):
            with self.subTest(tasks=tasks):
                with self.assertRaises(ValueError):
                    selection.record_audit(self.store, self.pid, self.lid, 2, dict(payload, review_tasks=tasks))
        self.assertEqual(self.store.get(self.pid), state)
        record = selection.slate(state)[0]
        self.assertEqual(record["audits"], [high, lower])
        self.assertEqual(high["screening_tasks"], ["T0001", "T0002"])
        self.assertEqual(high["review_tasks"], ["T0004", "T0005"])
        self.assertEqual(selection.snapshot(dict(state["leads"][self.lid], version=3))["audits"], [])
        self.assertEqual(self.store.verify()["integrity"], "ok")
