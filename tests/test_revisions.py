"""A new version starts a fresh review. It cannot erase an unresolved objection."""
import unittest

import test_evidence as fixtures
from hunchhive import controls, evidence, presentation, selection
from hunchhive.engine import blockers


class RevisionTests(unittest.TestCase):
    setUp = fixtures.EvidenceTests.setUp
    spec = fixtures.EvidenceTests.spec
    lead = fixtures.EvidenceTests.lead
    task = fixtures.EvidenceTests.task
    measure = fixtures.EvidenceTests.measure
    other_reviews = fixtures.EvidenceTests.other_reviews

    def start(self):
        self.hive.propose(self.pid, self.spec())
        self.measure(17)
        self.other_reviews()
        self.assertEqual(blockers(self.lead()), [])

    def external(self):
        rec = controls.external_review(self.hive, self.pid, "HH-001", 1, dict(
            provider="dsh", status="complete", text="PRIVATE original external notes"))
        return rec["review_id"]

    def adjudicate(self, key, verdict="challenge", human=True):
        return selection.adjudicate(self.hive, self.pid, "HH-001", 1, key, verdict,
                                    "Researcher assessed the original reply", human=human)

    def revise(self, spec):
        return self.hive.propose(self.pid, spec, lid="HH-001", version=self.lead()["version"],
                                 reason="PRIVATE internal coordination note")

    def check(self, value=17, decisions=None, lid="HH-001"):
        v = self.hive.get(self.pid)["leads"][lid]["version"]
        args = dict(lid=lid, version=v)
        row = dict(fixtures.METRIC, value=value, denominator=48)
        self.task("re-measurer", dict(measurements=[row]), **args, sources=["S001"], focus="Count")
        self.assertNotIn("revision_responses", self.request)
        self.task("librarian", dict(novelty="variant",citations=[dict(source="S002", locator="一")]),
                  sources=["S002"], **args)
        self.task("peer-reviewer", {}, **args)
        reply = dict(checks=dict.fromkeys(evidence.CHECKS, True))
        if decisions is not None:
            reply["resolutions"] = decisions
        audit = self.task("auditor", reply, **args)
        self.assertEqual(audit["status"], "complete", audit)
        self.assertNotIn("PRIVATE", str(self.request))
        if decisions:
            self.assertEqual(set(self.request["revision_responses"]), set(decisions))
            self.assertEqual(set(self.request["issue_types"]), set(decisions))
        for _ in range(2):
            self.task("mock-grader", dict(scientific=3, technical=4, probability=.6), **args)
            self.assertNotIn("revision_responses", self.request)
            self.assertNotIn("PRIVATE", str(self.request))

    def nominate(self, lid="HH-001"):
        lead = self.hive.get(self.pid)["leads"][lid]
        return self.hive.decide(self.pid, lid, lead["version"], "nominate", "Rechecked independently")

    def assert_stopped(self, key):
        v = self.lead()["version"]
        why = presentation.inspect(self.hive, self.pid, "HH-001")["issues"]
        self.assertTrue(any(key in msg for msg in why), why)
        with self.assertRaisesRegex(ValueError, key):
            self.nominate()
        snap = selection.slate(self.hive.get(self.pid))[0]
        self.assertIn(key, {i["key"] for i in snap["prior_issues"] if not i["resolved"]})
        self.assertEqual(presentation.publishable(self.hive, self.hive.get(self.pid)), [])
        dest = self.d / f"v{v}"
        presentation.export(self.hive, self.pid, dest, "catalog")
        self.assertFalse((dest/"HH-001.html").exists())

    def narrower(self, key):
        spec = self.spec()
        spec["claim"] = "观察仅限于本次预登记片段。"
        spec["card"]["summary"] = [spec["claim"]]
        spec["responses"] = {key: "原范围过宽，已缩至预登记的第一段，参看该段的独立复测。"}
        return spec

    def test_unread_external_reply_across_multiple_revisions_and_late_classification(self):
        self.start()
        key = self.external()
        original = self.lead()["external"]
        self.revise(self.spec())
        self.check()
        self.assert_stopped(key)
        self.revise(self.spec())
        self.check()
        self.assert_stopped(key)
        with self.assertRaisesRegex(ValueError, "研究者"):
            self.adjudicate(key, "no-objection", human=False)
        self.adjudicate(key, "no-objection")
        self.assertEqual(self.lead()["history"][0]["external"], original)
        with self.assertRaisesRegex(ValueError, "已处置"):
            self.adjudicate(key, "challenge")
        self.assertEqual(self.nominate()["status"], "candidate")
        snap = self.lead()["decisions"][-1]["selection"]
        self.assertEqual(snap["archived_dispositions"][0]["version"], 1)
        self.assertEqual(snap["archived_dispositions"][0]["recorded_in"], 3)

    def test_external_challenge_does_not_expire_with_identical_resubmission(self):
        self.start()
        key = self.external()
        self.adjudicate(key)
        self.revise(self.spec())
        self.check()
        self.assert_stopped(key)
        same = self.spec()
        same["title"] = same["card"]["title"] = "修订版标题"
        same["claim"] += " "
        same["card"]["summary"] = [same["claim"]]
        same["responses"] = {key: "Cosmetic only"}
        self.revise(same)
        self.check(decisions={key:True})
        self.assert_stopped(key)
        self.revise(self.narrower(key))
        self.check(decisions={key:True})
        self.assertEqual(self.nominate()["status"], "candidate")
        issue = self.lead()["decisions"][-1]["selection"]["prior_issues"][0]
        self.assertEqual(issue["version"], 1)
        self.assertEqual(issue["claim"], fixtures.CLAIM)
        self.assertTrue(issue["resolved"])
        self.assertTrue(issue["disposition"]["human"])

    def test_archived_challenge_cannot_be_reclassified_and_draft_requires_its_own_recheck(self):
        self.start()
        key = self.external()
        with self.assertRaisesRegex(ValueError,"未读"):
            self.revise(self.narrower(key))
        self.revise(self.spec())
        self.adjudicate(key)
        with self.assertRaisesRegex(ValueError,"已处置"):
            self.adjudicate(key, "no-objection")
        self.revise(self.narrower(key))
        self.check(decisions={key:False})
        self.task("auditor", dict(checks=dict.fromkeys(evidence.CHECKS, True),resolutions={key:True}),version=3)
        self.assert_stopped(key)

    def test_correction_requires_both_actual_change_and_fresh_auditor(self):
        self.start()
        key = self.measure(23)["id"]
        self.revise(self.spec())
        self.check()
        self.assert_stopped(key)
        same = self.narrower(key)
        same["measurements"][0].update(tolerance=7, precision="Attempt to waive the conflict")
        self.revise(same)
        self.check(decisions={key:True})
        self.assert_stopped(key)
        changed = self.spec(expected=23)
        changed["responses"] = {key:"The row count was copied incorrectly. Recounting the 48 records gave 23."}
        self.revise(changed)
        self.check(23)
        self.assert_stopped(key)
        self.revise(changed)
        self.check(23, {key: True})
        self.assertEqual(self.nominate()["status"],"candidate")
        dest = self.d / "ok"
        presentation.export(self.hive, self.pid, dest, "catalog")
        self.assertTrue((dest/"HH-001.html").is_file())
        self.assertEqual(self.hive.verify()["integrity"], "ok")

    def test_renumbering_and_merging_do_not_hide_the_conflicting_twin(self):
        self.start()
        key = self.measure(23)["id"]
        lid = self.hive.propose(self.pid,self.spec(uid="HH-002"))["id"]
        self.check(lid=lid)
        with self.assertRaisesRegex(ValueError,key):
            self.nominate(lid)
        self.hive.merge(self.pid,lid,"HH-001","Regroup for display")
        with self.assertRaisesRegex(ValueError,key):
            self.nominate(lid)

    def test_prior_challenge_visible_on_board_and_unrelated_states_are_not_candidates(self):
        self.start()
        key = self.external()
        self.adjudicate(key)
        self.revise(self.spec())
        for action, expected in ((None,"open"),("hold","hold"),("reopen","open"),("reject","reject")):
            if action:
                self.hive.decide(self.pid,"HH-001",2,action,"Test projection")
            view = presentation.snapshot(self.hive)["projects"][0]["leads"][0]
            self.assertEqual(view["card"]["status"],expected)
            self.assertEqual(view["selection"]["prior_issues"][0]["key"],key)
            self.assertFalse(view["selection"]["prior_issues"][0]["resolved"])

    def test_known_or_uncertain_objection_and_supplied_response_id(self):
        self.start()
        key = self.task("librarian", dict(novelty="known",citations=[dict(source="S002",locator="一")]),
                        sources=["S002"])["id"]
        fake = self.narrower("invented")
        with self.assertRaisesRegex(ValueError,"旧版"):
            self.revise(fake)
        self.revise(self.spec(expected=23) | {"responses": {key: "Only a new measurement."}})
        self.check(23,{key:True})
        self.assert_stopped(key)
        self.revise(self.narrower(key))
        self.check(decisions={key:True})
        self.assertEqual(self.nominate()["status"],"candidate")

    def test_archived_objection_requires_intact_original_after_correction(self):
        self.start()
        key = self.measure(23)["id"]
        changed = self.spec(expected=23)
        changed["responses"] = {key: "The 48 rows were recounted. The corrected total is 23."}
        self.revise(changed)
        self.check(23, {key: True})
        record = self.hive.get(self.pid)["tasks"][key]
        raw = self.hive.path / "blobs" / record["receipt"]
        original = raw.read_bytes()
        raw.write_bytes(b"lost")
        with self.assertRaisesRegex(ValueError, "快照"):
            self.nominate()
        raw.write_bytes(original)
        self.nominate()
        raw.write_bytes(b"lost")
        with self.assertRaisesRegex(ValueError, "快照"):
            presentation.export(self.hive, self.pid, self.d/"broken", "catalog")
        self.assertFalse((self.d/"broken").exists())

    def test_identical_material_disputed_after_nomination_prevents_fresh_export(self):
        self.start()
        self.nominate()
        other = self.hive.propose(self.pid, self.spec(uid="HH-002"))["id"]
        self.task("red-team", {"verdict":"challenge"}, lid=other)
        with self.assertRaisesRegex(ValueError, "重新核查"):
            presentation.export(self.hive, self.pid, self.d/"disputed", "catalog")
        self.assertFalse((self.d/"disputed").exists())

    def test_researchers_hold_applies_to_twins_before_after_merge_and_until_reopened(self):
        self.start()
        self.hive.decide(self.pid,"HH-001",1,"hold","Researcher requests a pause.",human=True)
        twin = self.hive.propose(self.pid,self.spec(uid="HH-002"))["id"]
        self.check(lid=twin)
        with self.assertRaisesRegex(ValueError, "研究者"):
            self.nominate(twin)
        self.hive.merge(self.pid,twin,"HH-001","Same claim and evidence")
        with self.assertRaisesRegex(ValueError, "研究者"):
            self.nominate(twin)
        row = selection.slate(self.hive.get(self.pid))[0]
        self.assertIn("HH-001",row["related_holds"][0])
        board = presentation.snapshot(self.hive)["projects"][0]["leads"]
        self.assertEqual(next(l for l in board if l["id"]==twin)["selection"]["related_holds"],
                         row["related_holds"])
        self.hive.merge(self.pid,twin,"HH-001","Recheck original",undo=True)
        for authority in (False, "false", 1):
            with self.assertRaisesRegex(ValueError, "研究者"):
                self.hive.decide(self.pid,"HH-001",1,"reopen","No decision.",human=authority)
        self.hive.decide(self.pid,"HH-001",1,"reopen","Researcher requests reconsideration.",human=True)
        self.assertEqual(self.nominate(twin)["status"],"candidate")

    def test_researcher_rejects_already_nominated_twin(self):
        self.start()
        twin = self.hive.propose(self.pid,self.spec(uid="HH-002"))["id"]
        self.check(lid=twin)
        self.nominate(twin)
        self.hive.decide(self.pid,"HH-001",1,"reject","Not for release.",human=True)
        with self.assertRaisesRegex(ValueError,"研究者"):
            self.hive.decide(self.pid,twin,1,"endorse","Review",human=True)
        for state in ("before", "merged"):
            if state == "merged":
                self.hive.merge(self.pid,twin,"HH-001","Same")
            with self.assertRaisesRegex(ValueError, "重新核查"):
                presentation.export(self.hive,self.pid,self.d/state,"catalog")
            self.assertFalse((self.d/state).exists())

    def test_rejection_survives_whitespace_and_renaming_but_respects_distinct_work(self):
        self.start()
        self.hive.decide(self.pid,"HH-001",1,"reject","Wait.",human=True)
        duplicate = self.spec(uid="HH-002")
        duplicate["claim"] += " "
        duplicate["card"]["summary"] = [duplicate["claim"]]
        duplicate["title"] = duplicate["card"]["title"] = "Alternative title"
        self.hive.propose(self.pid,duplicate)
        self.check(lid="HH-002")
        with self.assertRaisesRegex(ValueError,"研究者"):
            self.nominate("HH-002")
        separate = self.spec(uid="HH-003")
        separate["claim"] = "现在仅解释首次观测。"
        separate["card"]["summary"] = [separate["claim"]]
        self.hive.propose(self.pid,separate)
        self.check(lid="HH-003")
        self.assertEqual(self.nominate("HH-003")["status"],"candidate")

    def new_observation(self):
        return self.hive.source(self.pid, dict(kind="record", access="public", status="active",
            name="second observation", uri="urn:observation:second", version="1", license="fixture",
            verification="dry run"),b"Independent record on a different sample")["id"]

    def test_grave_digger_is_reviewed_and_cannot_discard_a_challenge(self):
        self.start()
        self.nominate()
        self.hive.decide(self.pid,"HH-001",1,"hold","PRIVATE other lead rationale")
        source = self.new_observation()
        r = self.task("grave-digger", {"verdict":"challenge"}, sources=[source])
        self.assertEqual(r["status"], "complete")
        self.assertNotIn("PRIVATE", str(self.request))
        self.assertNotIn("alternatives", str(self.request))
        self.assertEqual([d["action"] for d in self.request["previous_decisions"]], ["nominate","hold"])
        self.assertIn(source,self.lead()["dependencies"])
        self.hive.decide(self.pid,"HH-001",1,"reopen","Review the new report")
        with self.assertRaisesRegex(ValueError,r["id"]):
            self.nominate()
        self.assertEqual(selection.snapshot(self.lead())["evidence_quality"]["contrary"][0]["task"],r["id"])
        self.assertEqual(presentation.publishable(self.hive, self.hive.get(self.pid)), [])
        self.revise(self.spec())
        self.check()
        self.assert_stopped(r["id"])

    def test_reopened_review_depends_on_new_material_and_cannot_replace_peer(self):
        self.hive.propose(self.pid,self.spec())
        self.hive.decide(self.pid,"HH-001",1,"reject","Await a genuinely different record")
        with self.assertRaisesRegex(ValueError,"新依据"):
            self.task("grave-digger", {}, sources=["S001"])
        source = self.new_observation()
        self.task("grave-digger", {}, sources=[source])
        self.assertEqual(self.lead()["status"], "reject")
        self.hive.decide(self.pid,"HH-001",1,"reopen","Return to the current claim")
        self.measure(17)
        with self.assertRaisesRegex(ValueError,"peer-reviewer"):
            self.nominate()
        self.other_reviews()
        self.assertEqual(self.nominate()["status"], "candidate")
        self.hive.invalidate(self.pid,source,"withdrawn","Withdrawn after review")
        self.assertEqual(self.lead()["status"], "invalid")

    def test_missing_completed_review_cannot_pass_an_integrity_check_silently(self):
        self.start()
        self.hive.decide(self.pid,"HH-001",1,"hold","Investigate")
        r = self.task("grave-digger", {"verdict":"challenge"}, sources=[self.new_observation()])
        self.hive.decide(self.pid,"HH-001",1,"reopen","Reassess")
        with self.hive.transaction() as db:
            p = self.hive.read(db,self.pid)
            self.assertEqual(p["leads"]["HH-001"]["reviews"].pop()["task"],r["id"])
            self.hive.save(db,p,"fixture","Simulate earlier incomplete ledger")
        with self.assertRaisesRegex(ValueError,"核查清单"):
            self.nominate()
