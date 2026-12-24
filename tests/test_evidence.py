"""Counterexamples to accepting a measurement or a draft because a role finished."""
from __future__ import annotations
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from hunchhive.engine import Hive, blockers
from hunchhive import dispatch, evidence, presentation

URI = "https://example.invalid/archive"
METRIC = dict(metric="一致行数", scope="预登记片段", unit="行")
CLAIM = "不同条件下的预测可能一致。"
TITLE = "预测的一致性可能与给定条件有关"
TEST = "在另一个片段独立核对。"
REFUTE = "若该片段没有同样的差别，撤销推广判断。"


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.d = home
        self.hive = Hive(home/"db", create=True)
        self.pid = self.hive.new("Fixture only", dict(max_calls=75,max_workers=2,max_minutes=10),
                                 dict(gpus=0,gpu_hours=0,hours=1,assets=[]))["id"]
        for n, kind in enumerate(("record", "paper", "experiment")):
            sid = self.hive.source(self.pid, dict(name=kind,uri=URI+str(n),license="synthetic",
                version="fixture",kind=kind,verification="unit fixture",access="public",status="active"),
                f"observation without proposed value {kind}".encode())["id"]
            self.assertEqual(sid, f"S00{n+1}")
        self.no_live = self.enterContext(patch("hunchhive.runtime.call", side_effect=AssertionError()))
        self.counter = 0

    def spec(self, *, uid="HH-001", expected=17, direct=False, tolerance=0):
        obs = f"共有 {expected} 行预测一致。"
        d = dict(title=TITLE, claim=CLAIM, test=TEST, falsifier=REFUTE,
            evidence=[dict(source="S003" if direct else "S001", locator="第一段", text=obs)],
            measurements=[dict(METRIC, value=expected, denominator=48, tolerance=tolerance, evidence=0)],
            options=[dict(name="核对",gpus=0,gpu_hours=0,hours=1,assets=[],sufficient=True)],
            rationale="本机复核完整观察。",
            card=dict(id=uid, title=TITLE, chapter="比较", status="candidate", kind="conjecture",
                significance="条件可能影响结果", summary=[CLAIM],
                evidence=[dict(title="已登记观察", body=[obs])],
                limitations=[], followups=[dict(question=TEST,body=REFUTE)],
                data=[dict(title="输入",url=URI+("2" if direct else "0"),body="第一段")],
                references=[], disclosure="", figures=[]))
        if direct:
            d["direct"]="S003"
            d["card"]["experiment"] = [obs]
        if tolerance:
            d["measurements"][0]["precision"]="只在指定的读图精度内比较"
        return d

    def task(self, role, response, *, lid="HH-001", version=1, model="test", actual="test", **kw):
        self.counter += 1
        job = dict(role=role, model=model, lead=lid, version=version, **kw)
        def invoke(text, name, **options):
            self.request = json.loads(text.rsplit("\n\n",1)[-1])
            return dict(status="complete", requested_model=name, actual_model=actual,
                        result=dict(summary="定向检查的替身回执", verdict="support") | response,
                        thread="test-"+str(self.counter))
        return dispatch.run(self.hive,self.pid,job,invoke=invoke)

    def measure(self, value, **kw):
        rec = dict(METRIC, value=value, denominator=48)
        rec.update(kw)
        return self.task("re-measurer", dict(measurements=[rec]), sources=["S001"], focus="独立复算")

    def other_reviews(self, **kwargs):
        self.task("librarian",dict(novelty="variant",citations=[dict(source="S002", locator="一")]),
                  sources=["S002"], **kwargs)
        self.task("peer-reviewer",{}, **kwargs)
        self.task("auditor",dict(checks=dict.fromkeys(evidence.CHECKS,True)), **kwargs)
        for _ in range(2):
            self.task("mock-grader",dict(scientific=3,technical=4,probability=.6), **kwargs)

    def lead(self):
        return self.hive.get(self.pid)["leads"]["HH-001"]

    def nominate(self):
        return self.hive.decide(self.pid,"HH-001",1,"nominate","已检查依据与其他解释")

    def test_reproduce_17_vs_23_without_red_team(self):
        self.hive.propose(self.pid,self.spec())
        self.assertEqual(self.measure(23)["status"],"complete")
        self.assertEqual(self.request["targets"],[METRIC])
        self.assertNotIn("17",str(self.request))
        self.assertNotIn("48",str(self.request))
        self.other_reviews()
        with self.assertRaisesRegex(ValueError,"复测冲突.*17 与 23"):
            self.nominate()
        self.assertEqual(self.lead()["reviews"][0]["comparison"][0]["status"],"conflict")
        self.measure(17)
        self.assertIn("复测冲突"," ".join(blockers(self.lead())))
        self.assertEqual(presentation.publishable(self.hive,self.hive.get(self.pid)),[])

    def test_verdict_without_structured_result_is_not_correspondence(self):
        self.hive.propose(self.pid,self.spec())
        self.task("re-measurer",{},sources=["S001"],focus="独立复算")
        self.other_reviews()
        with self.assertRaisesRegex(ValueError,"尚无同口径复测"):
            self.nominate()
        self.measure(17,denominator=49)
        self.measure(17,scope="其他片段")
        self.measure(17,unit="百分比")
        with self.assertRaisesRegex(ValueError,"尚无同口径复测"):
            self.nominate()

    def test_tolerance_requires_precision_and_can_match(self):
        spec = self.spec(tolerance=.1)
        spec["measurements"][0].pop("precision")
        with self.assertRaisesRegex(ValueError,"依据"):
            self.hive.propose(self.pid,spec)
        self.hive.propose(self.pid,self.spec(tolerance=.1))
        self.measure(16.9)
        self.other_reviews()
        self.assertEqual(self.nominate()["status"],"candidate")

    def test_no_typed_target_does_not_silently_skip_numbers(self):
        spec = self.spec()
        del spec["measurements"]
        spec["requires_measurement"] = False
        self.hive.propose(self.pid,spec)
        self.other_reviews()
        with self.assertRaisesRegex(ValueError, "预登记"):
            self.nominate()

    def test_unbound_or_incomplete_text_is_not_recommended(self):
        patches = [dict(evidence=[]),dict(data=[]),dict(followups=[]),dict(summary=["另一种说法"]),
            dict(article_title="强得多的结论"),dict(experiment="尚未进行的实验被写成了结果"),
            dict(outcome="未经实验的结论"),dict(experimental_claim="虚构的实验"),
            dict(data=[dict(title="记录",url=URI+"0",body="找不到具体位置")]),
            dict(evidence=[dict(title="新主张",body=["没有登记的观察"])])]
        for i,changes in enumerate(patches,1):
            uid=f"HH-{i:03d}"
            with self.subTest(uid=uid):
                spec=self.spec(uid=uid)
                spec["card"].update(changes)
                self.hive.propose(self.pid,spec)
                self.other_reviews(lid=uid)
                # Inject a successful measurement to isolate manuscript integrity.
                rec=dict(METRIC,value=17,denominator=48)
                self.task("re-measurer",{"measurements":[rec]},lid=uid,sources=["S001"],focus="核对")
                reasons=blockers(self.hive.get(self.pid)["leads"][uid])
                self.assertTrue(any(t in " ".join(reasons) for t in ("正文","证据","摘要","推翻","来源","实验")))
        self.no_live.assert_not_called()

    def test_finding_needs_matching_experiment_and_human_decision(self):
        self.hive.propose(self.pid,self.spec(direct=True))
        self.other_reviews()
        self.task("re-measurer",dict(measurements=[dict(METRIC,value=17,denominator=48)]),
                  sources=["S003"],focus="独立复算")
        self.nominate()
        for choice in ("endorse","finding"):
            with self.assertRaises(ValueError):
                self.hive.decide(self.pid,"HH-001",1,choice,"无确认")
            result=self.hive.decide(self.pid,"HH-001",1,choice,"测试记录",human=True)
        self.assertEqual(result["status"],"finding")

    def test_model_mismatch_has_no_credit(self):
        self.hive.propose(self.pid,self.spec())
        result=self.task("peer-reviewer",{},actual="other")
        self.assertEqual(result["status"],"failed")
        self.assertFalse(self.lead()["reviews"])
        self.assertEqual(self.hive.get(self.pid)["tasks"][result["id"]]["identity"],"mismatch")
        result=self.task("peer-reviewer",{},actual=None)
        self.assertEqual(result["status"],"complete")
        self.assertEqual(self.hive.get(self.pid)["tasks"][result["id"]]["identity"],"unverified")
        result=self.task("peer-reviewer",{},actual=None,require_identity=True)
        self.assertEqual(result["status"],"failed")
        self.assertIn("未提供实际型号",result["summary"])


    def test_external_opinion_reopens_candidate_and_is_retained_at_selection(self):
        from hunchhive import controls, selection
        self.hive.propose(self.pid,self.spec())
        self.measure(17)
        self.other_reviews()
        self.nominate()
        self.assertIn("selection", self.lead()["decisions"][-1])
        receipt=controls.external_review(self.hive,self.pid,"HH-001",1,
                                        {"provider":"dsh","text":"fixture only","status":"complete"})
        self.assertEqual(self.lead()["status"],"open")
        with self.assertRaisesRegex(ValueError, "外审"):
            self.nominate()
        args=(self.hive,self.pid,"HH-001",1,receipt["review_id"],"no-objection","Confirmed after inspection")
        with self.assertRaises(ValueError):
            selection.adjudicate(*args)
        selection.adjudicate(*args,human=True)
        self.nominate()
        recorded=self.lead()["decisions"][-1]["selection"]
        self.assertEqual(recorded["external"][0]["verdict"],"no-objection")
        self.assertEqual(len(recorded["impact"]),2)
        self.assertEqual(len(recorded["subjective_chance"]),2)
        self.assertEqual(recorded["novelty"][0]["answer"]["novelty"],"variant")
        self.assertTrue(recorded["evidence_quality"]["checks"])
        self.assertFalse(self.lead()["decisions"][0]["selection"]["external"])
        with self.assertRaises(ValueError):
            selection.adjudicate(*args,human=True)
        other=controls.external_review(self.hive,self.pid,"HH-001",1,
                                       {"provider":"dsh","text":"fixture disagrees","status":"complete"})
        selection.adjudicate(*args[:4], other["review_id"],"challenge","Confirmed challenge",human=True)
        with self.assertRaisesRegex(ValueError,"反证"):
            self.nominate()

    def test_measurement_audit_is_substantive(self):
        self.hive.propose(self.pid,self.spec())
        self.measure(17)
        self.task("librarian",dict(novelty="variant",citations=[dict(source="S002",locator="intro")]),
                  sources=["S002"])
        self.task("peer-reviewer",{})
        self.task("auditor",{})
        for _ in range(2):
            self.task("mock-grader",dict(scientific=3,technical=4,probability=.6))
        with self.assertRaisesRegex(ValueError, "审计"):
            self.nominate()
        self.task("auditor", {"checks": dict.fromkeys(evidence.CHECKS, True) | {"title":False}})
        with self.assertRaisesRegex(ValueError, "审计"):
            self.nominate()

    def linked(self):
        meta = dict(name="aux",uri="https://example.invalid/aux",license="synthetic",version="fixture",
                    verification="test material",access="public",kind="paper",status="active")
        sid = self.hive.source(self.pid,meta,b"auxiliary publication")["id"]
        doc = self.spec()
        doc["card"]["data"][0]["links"]=[{"title":"补充资料","url":meta["uri"]+"#page=4"}]
        return sid, doc

    def test_nested_links_need_active_declarations(self):
        sid,doc = self.linked()
        with self.assertRaisesRegex(ValueError,"链接"):
            self.hive.propose(self.pid,doc)
        self.hive.invalidate(self.pid,sid,"withdrawn","withdrawn before registration")
        with self.assertRaisesRegex(ValueError,"链接"):
            self.hive.propose(self.pid,doc)
        with self.assertRaisesRegex(ValueError,"失效"):
            self.hive.propose(self.pid,dict(doc,supporting_sources=[sid]))

    def test_retracted_nested_links_invalidate_nomination(self):
        sid,doc = self.linked()
        self.hive.propose(self.pid,dict(doc,supporting_sources=[sid]))
        self.measure(17)
        self.other_reviews()
        self.nominate()
        before=presentation.export(self.hive,self.pid,self.d/"before","catalog")
        self.assertIn("aux#page=4",(before.parent/"HH-001.html").read_text())
        self.hive.invalidate(self.pid,sid,"retracted","retraction after nomination")
        self.assertEqual(self.lead()["status"],"invalid")
        after=presentation.export(self.hive,self.pid,self.d/"after","catalog")
        self.assertFalse((after.parent/"HH-001.html").exists())
        self.assertNotIn("aux#page=4",(after.parent/"assets"/"search.js").read_text())
        self.hive.verify()

    def test_legacy_untracked_links_fail_export(self):
        sid,doc = self.linked()
        self.hive.propose(self.pid,dict(doc,supporting_sources=[sid]))
        self.measure(17)
        self.other_reviews()
        self.nominate()
        legacy=self.hive.get(self.pid)
        legacy["sources"][sid]["status"]="withdrawn"
        with self.assertRaisesRegex(ValueError,"链接"):
            presentation.publishable(self.hive,legacy)

    def test_retraction_during_render_never_releases_stale_copy(self):
        sid,doc = self.linked()
        self.hive.propose(self.pid,dict(doc,supporting_sources=[sid]))
        self.measure(17)
        self.other_reviews()
        self.nominate()
        render=presentation.render_catalog
        def change_source(*args,**kwargs):
            file=render(*args,**kwargs)
            self.hive.invalidate(self.pid,sid,"withdrawn","withdrawal during rendering")
            return file
        with patch.object(presentation,"render_catalog",side_effect=change_source):
            with self.assertRaisesRegex(ValueError,"发生变化"):
                presentation.export(self.hive,self.pid,self.d/"during","catalog")
        self.assertFalse((self.d/"during").exists())


    def test_measurement_cannot_recycle_summaries_or_forum_posts(self):
        self.hive.propose(self.pid,self.spec())
        p=self.hive.get(self.pid)
        def add(raw,kind="record",*,view=None,parents=()):
            n=len(self.hive.get(self.pid)["sources"])+1
            meta=dict(name=f"item{n}",uri=URI+str(n),license="synthetic",
                version="fixture",access="public",status="active",kind=kind,
                verification="synthetic unit",parents=list(parents),transformation="row positions")
            return self.hive.source(self.pid,meta,raw,view=view)["id"]
        note=b"summary of an invented measurement: seventeen rows"
        s=add(note,"analysis")
        self.hive.post(self.pid,"invented forum answer")
        bad=[
            add(note,parents=[s]), add(note),
            add(b"different data",view=note),
            add(b"indirect projection from result",parents=[s]),
            add(b"invented forum answer"),
            add(b"row data",view=b" invented forum answer\n"),
            add(p["leads"]["HH-001"]["claim"].encode()),
        ]
        for i,sid in enumerate(bad,2):
            uid=f"HH-{i:03d}"
            spec=self.spec(uid=uid)
            spec.pop("card")
            spec["evidence"][0]["source"]=sid
            self.hive.propose(self.pid,spec)
            job=dict(lead=uid,version=1,model="fixture",role="re-measurer",
                     sources=[sid],focus="Count the rows")
            for call in (dispatch.preview,dispatch.run):
                with self.subTest(sid=sid),self.assertRaises(ValueError):
                    call(self.hive,self.pid,job)
        self.assertFalse(self.hive.get(self.pid)["tasks"])
        self.no_live.assert_not_called()
        source=add(b"row,number\n1,9\n2,5\n3,2")
        derived=add(b"1,9\n2,5\n3,2",parents=[source])
        spec=self.spec(uid="HH-009")
        spec.pop("card")
        spec["evidence"][0]["source"]=derived
        self.hive.propose(self.pid,spec)
        packet=dispatch.preview(self.hive,self.pid,{**job,"lead":"HH-009","sources":[derived]})
        self.assertIn(r"1,9\n2,5\n3,2",packet["prompt"])

    def test_later_registration_of_the_same_input_preserves_prior_delivery(self):
        raw = b"observation without proposed value record"
        self.hive.post(self.pid, raw.decode(), sources=["S001"])
        self.hive.propose(self.pid, self.spec())
        self.measure(17)
        self.other_reviews()
        self.nominate()
        self.assertTrue(presentation.export(self.hive,self.pid,self.d/"first","catalog").is_file())
        other = self.hive.new("other", dict(max_calls=4,max_workers=2,max_minutes=5), {})["id"]
        self.hive.source(other,dict(name="record",uri=URI+"0",license="synthetic",
                version="fixture",kind="record",verification="unit fixture",access="public",status="active"),raw)
        self.assertTrue(presentation.export(self.hive,self.pid,self.d/"after","catalog").is_file())
        self.hive.decide(self.pid, "HH-001", 1, "endorse", "fixture",human=True)
        self.assertEqual(self.hive.get(self.pid)["leads"]["HH-001"]["status"],"endorsed")

    def test_new_copy_of_analysis_revokes_independence_at_delivery(self):
        self.hive.propose(self.pid,self.spec())
        self.measure(17)
        self.other_reviews()
        self.nominate()
        self.hive.source(self.pid,dict(name="previous result",uri="urn:test:earlier",
            license="test",version="fixture",verification="test",access="public",
            status="active",kind="analysis"),b"observation without proposed value record")
        with self.assertRaisesRegex(ValueError,"非原始记录"):
            presentation.export(self.hive,self.pid,self.d/"stale","catalog")
        self.assertFalse((self.d/"stale").exists())


    def test_optional_controlled_rechecks_are_blind_and_chronological(self):
        from hunchhive import selection
        for n,cohort,score in [(1,"high-rated",4),(2,"sampled-lower-rated",2)]:
            lid=f"HH-{n:03d}"
            self.hive.propose(self.pid,self.spec(uid=lid))
            with self.assertRaises(ValueError):
                self.task("peer-reviewer",{},lid=lid,blind_check=True)
            for _ in range(2):
                self.task("mock-grader",dict(scientific=score,technical=2,probability=.4),lid=lid)
            with self.assertRaises(ValueError):
                self.task("peer-reviewer",{},lid=lid,blind_check=True,focus="the grades")
            pair=[]
            for _ in range(2):
                pair.append(self.task("peer-reviewer",{},lid=lid,blind_check=True)["id"])
                self.assertEqual(set(self.request),{"claim","evidence"})
            payload=dict(cohort=cohort,selection_reason="fixture only",review_tasks=pair)
            args=self.hive,self.pid,lid,1
            with self.assertRaises(ValueError):
                selection.record_audit(*args,dict(payload,review_tasks=pair[:1]))
            wrong="high-rated" if n==2 else "sampled-lower-rated"
            with self.assertRaises(ValueError):
                selection.record_audit(*args,dict(payload,cohort=wrong))
            report=selection.record_audit(*args,payload)
            self.assertEqual(report["review_tasks"],pair)
            with self.assertRaises(ValueError):
                selection.record_audit(*args,payload)

    def test_blind_check_is_not_full_peer_review(self):
        from hunchhive import selection
        self.hive.propose(self.pid,self.spec())
        self.measure(17)
        self.task("librarian",dict(novelty="variant",citations=[dict(source="S002",locator="intro")]),
                  sources=["S002"])
        self.task("auditor",dict(checks=dict.fromkeys(evidence.CHECKS,True)))
        for _ in range(2):
            self.task("mock-grader",dict(scientific=4,technical=3,probability=.5))
        pair=[]
        for _ in range(2):
            pair.append(self.task("peer-reviewer",{},blind_check=True)["id"])
            with self.assertRaisesRegex(ValueError,"peer-reviewer"):
                self.nominate()
        selection.record_audit(self.hive,self.pid,"HH-001",1,dict(
            cohort="high-rated",selection_reason="fixture",review_tasks=pair))
        with self.assertRaisesRegex(ValueError,"peer-reviewer"):
            self.nominate()
        self.task("peer-reviewer",{})
        self.assertIn("draft",self.request)
        self.nominate()

    def test_second_failing_check_cannot_hide_behind_positive_audit(self):
        self.hive.propose(self.pid,self.spec())
        self.measure(17)
        self.other_reviews()
        self.nominate()
        checks = dict.fromkeys(evidence.CHECKS,True)
        result = self.task("auditor",dict(checks=checks | {"measurements":False}))
        self.assertEqual(result["status"], "complete")
        self.assertEqual(self.lead()["status"],"open")
        for _ in range(2):
            with self.assertRaisesRegex(ValueError,"未通过项.*measurements"):
                self.nominate()
            self.task("auditor",dict(checks=checks))
        self.assertEqual(presentation.publishable(self.hive,self.hive.get(self.pid)),[])

    def test_unusable_later_alias_quarantines_tool_and_its_children(self):
        n=0
        def add(kind,raw,**kw):
            nonlocal n
            n+=1
            return self.hive.source(self.pid,dict(kind=kind,name=kind,uri=f"urn:materials:{n}",
                version="1",verification="fixture",access="public",status="active",
                license="test",**kw),raw)["id"]
        raw=add("record",b"row input")
        code=add("code",b"code fixture")
        control=add("benchmark",b"validation record")
        tool=add("tool-output",b"product",parents=[raw,code,control],
                 check="passed",code=code,benchmark=control)
        child=add("analysis",b"next",parents=[tool])
        doc=self.spec()
        doc.pop("card")
        doc["evidence"][0]["source"]=child
        self.hive.propose(self.pid,doc)
        job=dict(role="compare",model="test",sources=[tool])
        self.assertIn("product",dispatch.preview(self.hive,self.pid,job)["prompt"])
        add("analysis",b"validation record")
        for sid in (tool,child):
            self.assertEqual(self.hive.get(self.pid)["sources"][sid]["status"],"blocked")
            with self.assertRaises(ValueError):
                dispatch.preview(self.hive,self.pid,dict(role="captain",model="test",sources=[sid]))
        self.assertEqual(self.lead()["status"],"invalid")
        with self.assertRaises(ValueError):
            dispatch.preview(self.hive,self.pid,job)
        with self.assertRaises(ValueError):
            dispatch.run(self.hive,self.pid,job)
        self.no_live.assert_not_called()

    def test_missing_or_corrupt_transitive_inputs_prevent_delivery(self):
        parent = self.hive.source(self.pid,dict(name="base",uri="urn:fixture:root",
            license="test",version="1",verification="fixture",access="public",
            kind="record",status="active",transformation="public projection"),
            b"archived input",view=b"selected input")["id"]
        child = self.hive.source(self.pid,dict(name="derived",uri="urn:fixture:derived",
            license="test",version="1",verification="fixture",access="public",
            kind="analysis",status="active",parents=[parent]),b"initial analysis")["id"]
        # The direct parent below is intact. The raw row is two hops away.
        source = self.hive.source(self.pid,dict(name="extract",uri="https://example.invalid/analysis",
            license="test",version="1",verification="fixture",access="public",
            kind="analysis",status="active",parents=[child]),b"analysis excerpt")["id"]
        spec=self.spec()
        spec["card"]["data"][0]["url"]="https://example.invalid/analysis"
        spec["evidence"][0].update(source=source,text="A qualitative contrast.",kind="qualitative")
        spec["card"]["evidence"][0]["body"]=["A qualitative contrast."]
        spec.pop("measurements")
        self.hive.propose(self.pid,spec)
        self.other_reviews()
        job=dict(role="revisit",model="fixture",sources=[source])
        p=self.hive.get(self.pid)
        blobs=self.hive.path/"blobs"
        original=blobs/p["sources"][parent]["raw"]
        view=blobs/p["sources"][parent]["view"]
        saved,seen=original.read_bytes(),view.read_bytes()
        original.write_bytes(b"altered")
        with self.assertRaisesRegex(ValueError,parent):
            dispatch.preview(self.hive,self.pid,job)
        with self.assertRaisesRegex(ValueError,parent):
            self.nominate()
        original.write_bytes(saved)
        self.nominate()
        view.unlink()
        with self.assertRaisesRegex(ValueError,parent):
            presentation.export(self.hive,self.pid,self.d/"bad","catalog")
        self.assertFalse((self.d/"bad").exists())
        view.write_bytes(seen)
        # Unrelated data is outside the active selection closure.
        unrelated=blobs/p["sources"]["S001"]["raw"]
        saved_unrelated=unrelated.read_bytes()
        try:
            unrelated.write_bytes(b"not used")
            self.assertTrue(presentation.export(self.hive,self.pid,self.d/"clean","catalog").exists())
        finally:
            unrelated.write_bytes(saved_unrelated)

    def test_prior_direct_observation_is_suspended_on_identity_conflict(self):
        def register(kind,uri,data,view=None):
            meta=dict(kind=kind,uri="urn:test:"+uri,license="test",version="1",
                      name=uri,access="public",status="active",verification="fixture")
            if view:
                meta.update(transformation="mapping")
            return self.hive.source(self.pid,meta,data,masked=view is not None,view=view)["id"]
        answer=dict(summary="An observation",observations=[dict(text="An observation",locator="a",interest=2)])
        def submit(rawdata,alias,timing):
            sid=register("raw","record"+timing,rawdata,alias)
            job=dict(role="observer",model="test",sources=[sid])
            def invoke(*a,**k):
                if timing=="before":
                    register("analysis","conflict"+timing,alias)
                return dict(result=answer,status="complete",requested_model="test",thread=timing,usage={})
            result=dispatch.run(self.hive,self.pid,job,invoke=invoke)
            task=result["id"]
            state=self.hive.get(self.pid)
            ta=state["tasks"][task]
            self.assertIn("receipt",ta)
            if timing=="after":
                self.assertEqual(result["status"],"complete")
                self.assertTrue(ta["valid"])
                self.hive.post(self.pid,answer["summary"],task=task)
                lead = dict(self.spec(),origin=[task])
                self.hive.propose(self.pid,lead)
                register("analysis","conflict"+timing,alias)
                self.assertEqual(self.lead()["status"],"invalid")
                self.assertFalse(self.hive.get(self.pid)["messages"][0]["valid"])
            else:
                self.assertNotEqual(result["status"],"complete")
            p=self.hive.get(self.pid)
            self.assertFalse(p["tasks"][task]["valid"])
            self.assertEqual(self.hive.load(ta["receipt"]),self.hive.load(p["tasks"][task]["receipt"]))
            with self.assertRaises(ValueError):
                dispatch.preview(self.hive,self.pid,job)
            with self.assertRaises(ValueError):
                dispatch.preview(self.hive,self.pid,dict(role="captain",model="test",parents=[task]))
            with self.assertRaises(ValueError):
                self.hive.propose(self.pid,dict(self.spec(),origin=[task]))
            self.hive.verify()
        submit(b"raw-1",b"input-1","before")
        submit(b"raw-2",b"input-2","after")


    def test_calibration_cannot_recite_this_submission_through_the_cli_worker(self):
        from hunchhive import selection
        self.hive.propose(self.pid,self.spec())
        record=selection.appraise(self.hive,self.pid,"HH-001",1,
            dict(independent=True,scientific=5,technical=4,probability=.77,
                 rationale="Earlier evaluation of this submission."),human=True)
        def example(raw,view,n):
            return self.hive.source(self.pid,dict(kind="human-calibration",uri="urn:test:"+n,license="test",
                reference=dict(lead="other/"+n,version=1),version="c1",name=n,access="public",
                status="active",verification="synthetic",transformation="fixture"),
                raw,masked=True,view=view)["id"]
        job=dict(model="test",role="mock-grader",lead="HH-001",version=1)
        own=example(json.dumps(record).encode(),record["rationale"].encode(),"old")
        with self.assertRaisesRegex(ValueError,"校准"):
            dispatch.preview(self.hive,self.pid,dict(job,calibration=own))
        first=self.task("mock-grader",dict(technical=4,scientific=3,probability=.6))
        grade=example(json.dumps(self.lead()["grades"][0]).encode(),
                      json.dumps(first["answer"],indent=2).encode(),"answer")
        with self.assertRaisesRegex(ValueError,"校准"):
            dispatch.run(self.hive,self.pid,dict(job,calibration=grade))
        unrelated=example(b"Separately graded material",b"Example with its own context.","clean")
        ok=self.task("mock-grader",dict(technical=3,scientific=2,probability=.4),calibration=unrelated)
        self.assertEqual(ok["status"],"complete")
        self.assertEqual(len(self.lead()["grades"]),2)
        self.assertEqual(self.lead()["grades"][1]["reference"]["lead"],"other/clean")
        self.no_live.assert_not_called()

    def test_authentic_review_files_needed_before_and_after_nomination(self):
        self.hive.propose(self.pid,self.spec())
        self.measure(17)
        self.other_reviews()
        jobs=self.hive.get(self.pid)["tasks"]
        self.assertEqual(len(jobs),6)
        for phase in ["nomination","export"]:
            if phase=="export":
                self.nominate()
            for tid,task in jobs.items():
                for what in ["receipt","prompt"]:
                    with self.subTest(task=tid,phase=phase,blob=what):
                        path=self.hive.path/"blobs"/task[what]
                        raw=path.read_bytes()
                        path.write_bytes(b"changed bytes")
                        try:
                            if phase=="nomination":
                                with self.assertRaisesRegex(ValueError,what):
                                    self.nominate()
                            else:
                                with self.assertRaisesRegex(ValueError,what):
                                    presentation.export(self.hive,self.pid,self.d/"stale","catalog")
                                self.assertFalse((self.d/"stale").exists())
                        finally:
                            path.write_bytes(raw)
        self.assertTrue(presentation.export(self.hive,self.pid,self.d/"final","catalog").is_file())
        self.hive.verify()

    def test_chained_or_forwarded_answers_need_their_initial_receipts(self):
        def invoke(prompt,model,**kw):
            self.counter+=1
            return dict(status="complete",requested_model=model,thread=str(self.counter),
                        result=dict(summary="draft discussion",next="check further"))
        job=dict(role="coordinator",model="test")
        parent=dispatch.run(self.hive,self.pid,job,invoke=invoke)
        forwarded=self.hive.post(self.pid,"draft discussion",task=parent["id"])
        child=dispatch.run(self.hive,self.pid,dict(job,messages=[forwarded["id"]]),invoke=invoke)
        paths=self.hive.get(self.pid)["tasks"]
        prompt=self.hive.path/"blobs"/paths[parent["id"]]["prompt"]
        prompt.unlink()
        with self.assertRaisesRegex(ValueError,"prompt"):
            self.hive.propose(self.pid,dict(self.spec(),origin=[child["id"]]))
        with self.assertRaisesRegex(ValueError,"prompt"):
            dispatch.preview(self.hive,self.pid,dict(job,parents=[child["id"]]))
        with self.assertRaisesRegex(ValueError,"prompt"):
            self.hive.post(self.pid,"draft discussion",task=parent["id"])

    def test_input_and_result_cannot_be_swapped_between_current_review_tasks(self):
        from hunchhive.receipts import confirm
        self.hive.propose(self.pid,self.spec())
        self.measure(17)
        self.other_reviews()
        for field in ("receipt","prompt","answer","thread","role","sources"):
            with self.subTest(field=field):
                p=self.hive.get(self.pid)
                a,b=p["tasks"]["T0001"],p["tasks"]["T0002"]
                a[field],b[field]=b[field],a[field]
                with self.assertRaises(ValueError):
                    confirm(self.hive,p,p["leads"]["HH-001"])
        self.nominate()

    def test_unrelated_receipt_damage_does_not_block_other_task(self):
        def invoke(prompt,model,**kw):
            return dict(status="complete",requested_model=model,thread="unrelated",
                        result=dict(summary="unrelated message",next="nothing"))
        dispatch.run(self.hive,self.pid,dict(role="captain",model="test"),invoke=invoke)
        self.hive.propose(self.pid,self.spec())
        self.measure(17)
        self.other_reviews()
        old=self.hive.get(self.pid)["tasks"]["T0001"]
        (self.hive.path/"blobs"/old["receipt"]).unlink()
        self.assertEqual(self.nominate()["status"],"candidate")
        self.assertTrue(presentation.export(self.hive,self.pid,self.d/"pass","catalog").is_file())
