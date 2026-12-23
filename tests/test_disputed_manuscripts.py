"""The index of observations is not the identity of a submission."""
from copy import deepcopy
import unittest

from hunchhive import presentation, selection, revisions
import test_revisions as base


class SubmissionFixture:
    add_index = True
    setUp = base.RevisionTests.setUp
    lead = base.RevisionTests.lead
    spec = base.RevisionTests.spec
    check = base.RevisionTests.check
    revise = base.RevisionTests.revise
    nominate = base.RevisionTests.nominate
    task = base.RevisionTests.task
    measure = base.RevisionTests.measure
    external = base.RevisionTests.external
    adjudicate = base.RevisionTests.adjudicate
    new_observation = base.RevisionTests.new_observation

    def create(self):
        first = self.spec()
        first["card"]["evidence"][0]["body"].append("片段按原有次序排列。")
        self.hive.propose(self.pid, first)
        self.check()
        twin = deepcopy(first)
        twin["card"]["id"] = "HH-002"
        if self.add_index:
            twin["evidence"].append(dict(source="S001",locator="第一段",text="片段按原有次序排列。"))
        return twin

    def twin(self, spec):
        self.hive.propose(self.pid, spec)
        self.check(lid="HH-002")

    def blocked(self):
        for stage in ("before", "after"):
            if stage == "after":
                self.hive.merge(self.pid,"HH-002","HH-001","Group the two submissions.")
            p = self.hive.get(self.pid)
            original, twin = p["leads"]["HH-001"], p["leads"]["HH-002"]
            self.assertTrue(revisions._same(original,twin))
            self.assertEqual(dict(original["card"],id=twin["id"]),twin["card"])
            with self.assertRaisesRegex(ValueError, "HH-001"):
                self.nominate("HH-002")
            row = next(r for r in selection.slate(p) if r["id"]=="HH-002")
            self.assertTrue(any("HH-001" in reason
                                for reason in row["related_holds"]+row["related_objections"]))
            self.assertIn("HH-001",str(presentation.inspect(self.hive,self.pid,"HH-002")["issues"]))
            dest = self.d / stage
            presentation.export(self.hive,self.pid,dest,"catalog")
            self.assertFalse((dest/"HH-002.html").exists())
            self.assertEqual(self.hive.verify()["integrity"],"ok")
            self.no_live.assert_not_called()


class PairedCases(SubmissionFixture):
    def test_held(self):
        twin=self.create()
        self.hive.decide(self.pid,"HH-001",1,"hold","Wait for the researcher",human=True)
        self.twin(twin)
        self.blocked()
        self.hive.merge(self.pid,"HH-002","HH-001","Return to the original",undo=True)
        self.hive.decide(self.pid,"HH-001",1,"reopen","Research decision",human=True)
        self.assertEqual(self.nominate("HH-002")["status"],"candidate")

    def test_rejected(self):
        twin=self.create()
        self.hive.decide(self.pid,"HH-001",1,"reject","Research decision",human=True)
        self.twin(twin)
        self.blocked()

    def test_unread_external(self):
        twin=self.create()
        self.external()
        self.twin(twin)
        self.blocked()

    def test_challenged_external(self):
        twin=self.create()
        self.adjudicate(self.external())
        self.twin(twin)
        self.blocked()

    def test_conflicting_measurement(self):
        twin=self.create()
        self.measure(23)
        self.twin(twin)
        self.blocked()

    def test_known(self):
        twin=self.create()
        self.task("librarian",dict(novelty="known",citations=[dict(source="S002",locator="一")]),
                  sources=["S002"])
        self.twin(twin)
        self.blocked()

    def test_reopened_with_adverse_review(self):
        twin=self.create()
        self.hive.decide(self.pid,"HH-001",1,"hold","Revisit with new evidence")
        self.task("grave-digger",{"verdict":"challenge"},sources=[self.new_observation()])
        self.hive.decide(self.pid,"HH-001",1,"reopen","Read the contrary material")
        self.twin(twin)
        self.blocked()

    def test_uncontested_same_card_can_be_exported_even_if_merged(self):
        twin=self.create()
        self.twin(twin)
        self.nominate("HH-002")
        dest = self.d / "original"
        presentation.export(self.hive,self.pid,dest,"catalog")
        self.assertTrue((dest/"HH-002.html").is_file())
        self.hive.merge(self.pid,"HH-002","HH-001","No objections")
        dest = self.d / "merged"
        presentation.export(self.hive,self.pid,dest,"catalog")
        self.assertTrue((dest/"HH-002.html").is_file())


class RenumberedOnly(PairedCases, unittest.TestCase):
    add_index = False


class AdditionalIndex(PairedCases, unittest.TestCase):
    add_index = True


class ManuscriptTests(SubmissionFixture, unittest.TestCase):
    def test_index_only_change_preserves_dispute_on_same_number(self):
        twin=self.create()
        key=self.external()
        self.adjudicate(key)
        twin["card"]["id"]="HH-001"
        twin["responses"]={key:"Only indexing an existing sentence"}
        self.revise(twin)
        self.check(decisions={key:True})
        with self.assertRaisesRegex(ValueError,"实质修订"):
            self.nominate()

    def test_measurement_follows_target_not_the_claim_or_number(self):
        twin=self.create()
        key=self.measure(23)["id"]
        twin["claim"] = "另一项完全不同的主张。"
        twin["card"]["summary"]=[twin["claim"]]
        twin["card"]["title"]=twin["title"]="另一份稿件"
        twin["measurements"][0]["value"]=17.0
        twin["measurements"][0]["tolerance"]=20
        twin["measurements"][0]["precision"]="Changed tolerance"
        self.twin(twin)
        with self.assertRaisesRegex(ValueError,key):
            self.nominate("HH-002")
        corrected=self.spec(uid="HH-002",expected=23)
        corrected["claim"]=twin["claim"]
        corrected["card"]["summary"]=[twin["claim"]]
        self.hive.propose(self.pid,corrected,lid="HH-002",version=1,reason="Correct the count")
        self.check(23,lid="HH-002")
        self.assertEqual(self.nominate("HH-002")["status"],"candidate")

    def test_conflict_does_not_attach_to_an_unrelated_scope(self):
        twin=self.create()
        self.measure(23)
        twin["claim"]="另一份切片的结果。"
        twin["card"]["summary"]=[twin["claim"]]
        twin["measurements"][0]["scope"]="第二个独立片段"
        self.hive.propose(self.pid,twin)
        p=self.hive.get(self.pid)
        self.assertEqual(revisions.duplicate_issues(p,p["leads"]["HH-002"]),[])

    def test_unchanged_claim_and_source_remain_linked_across_index_changes(self):
        twin=self.create()
        self.hive.decide(self.pid,"HH-001",1,"hold","Human hold",human=True)
        twin["card"]["summary"].append("补充引言。")
        twin["card"]["evidence"][0]["body"].append("补充说明。")
        self.twin(twin)
        with self.assertRaisesRegex(ValueError,"研究者"):
            self.nominate("HH-002")

    def test_freshly_disputed_card_stops_new_exports_even_if_other_number_was_already_nominated(self):
        twin=self.create()
        self.twin(twin)
        self.nominate("HH-002")
        self.measure(23)
        with self.assertRaisesRegex(ValueError,"重新核查"):
            presentation.export(self.hive,self.pid,self.d/"stale","catalog")
        self.assertFalse((self.d/"stale").exists())
