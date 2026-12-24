"""Exercise the ledger with invented records and in-process dispatch replies."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from itertools import count
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from hunchhive import controls, dispatch, engine, evidence, presentation, roles, store
from hunchhive.engine import Hive


QUESTION = "What might explain differences in these invented queue records?"
RAW = b"row,group,wait\n1,A,2\n2,A,4\n3,B,6\n4,B,8"
MASKED = b"row,group,wait\n1,X,2\n2,X,4\n3,Y,6\n4,Y,8"
BLIND_FOCUS = "How many records have a wait greater than four?"
TITLE = "A follow-up on the invented queue records"
OBSERVATION = "2 of 4 rows have a wait greater than four. These are rows 3 and 4."
MEASURE = dict(metric="wait greater than four", unit="rows", scope="fixture")
FALSIFIER = "If the waits are unchanged, discard this explanation."
CLAIM = "The queue rule may account for the higher waits in this example."
SOURCE_LOCATOR = "CSV rows 1–4"
VALIDATION = {"gpus": 0, "gpu_hours": 0, "hours": 1, "assets": ["queue records"]}
OPTION = {"name": "Local comparison", **VALIDATION, "sufficient": True}
MODEL = "test-model"
TOKENS = {"input_tokens": 7, "output_tokens": 3}


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.hive = Hive(self.root / "ledger", create=True)
        self.instant = datetime(2030, 1, 1, tzinfo=timezone.utc)
        for module in (engine, dispatch, store):
            self.enterContext(patch.object(module, "now", lambda: self.instant.isoformat()))
        self.enterContext(patch("hunchhive.runtime.call", side_effect=AssertionError(
            "Lifecycle tests must inject a fake dispatch invocation"
        )))
        self.threads = count(1)
        self.invoked_roles = set()
        self.pid = self.project()
        self.raw = self.source("queue-records", "record", RAW, view=MASKED)

    def project(self, **limits):
        budget = {"max_workers": 2, "max_calls": 40, "max_minutes": 30, **limits}
        return self.hive.new(QUESTION, budget, VALIDATION)["id"]

    def source(self, name, kind, payload, *, pid=None, view=None, **extra):
        meta = {
            "name": name, "uri": f"https://example.invalid/{name}", "kind": kind,
            "version": "fixture-v1", "license": "CC0-1.0", "verification": "invented fixture",
            "access": "public", "status": "active", **extra,
        }
        if view is not None:
            meta["transformation"] = "Replace the fixture's group labels."
        return self.hive.source(pid or self.pid, meta, payload, view=view, masked=view is not None)["id"]

    def advance(self, seconds):
        self.instant += timedelta(seconds=seconds)

    def spec(self, *, source=None, **extra):
        return {
            "title": TITLE, "claim": CLAIM, "test": "Compare waits with the queue rule varied.",
            "evidence": [{"source": source or self.raw, "locator": SOURCE_LOCATOR, "text": OBSERVATION}],
            "options": [OPTION], "rationale": "One hour and the records cover the proposed comparison.",
            **extra,
        }

    def card(self, lead):
        return {
            "id": lead, "title": TITLE, "chapter": "Queue fixtures", "kind": "conjecture",
            "status": "candidate", "significance": "The rule could explain the observed gap.",
            "summary": [CLAIM],
            "evidence": [{"title": "Queue records", "body": [OBSERVATION]}],
            "limitations": ["The comparison has yet to be run."],
            "data": [{"title": "Queue records", "body": "The invented rows used for this fixture. " + SOURCE_LOCATOR,
                      "url": "https://example.invalid/queue-records"}],
            "followups": [{"question": "Compare waits with the queue rule varied.", "body": FALSIFIER}],
            "references": [], "disclosure": "", "figures": [],
        }

    def receipt(self, answer, *, thread=None, **extra):
        return {
            "status": "complete", "reason": "ok", "result": answer,
            "requested_model": MODEL, "actual_model": MODEL,
            "thread": thread or f"fixture-thread-{next(self.threads)}",
            "usage": TOKENS, "returncode": 0, **extra,
        }

    def send(self, role, answer, *, pid=None, inspect_material=None, **job):
        pid = pid or self.pid
        seen = []

        def invoke(prompt, model, *, effort, timeout, on_start, cancelled):
            self.assertEqual(model, MODEL)
            self.assertFalse(cancelled())
            on_start(os.getpid())
            seen.append(prompt)
            material = json.loads(prompt.rsplit("\n\n", 1)[-1])
            if inspect_material is not None:
                inspect_material(material)
            self.invoked_roles.add(role)
            return self.receipt(answer(material) if callable(answer) else answer)

        result = dispatch.run(self.hive, pid, {"role": role, "model": MODEL, **job}, invoke=invoke)
        self.assertEqual(result["status"], "complete", result)
        self.assertEqual(len(seen), 1)
        task = presentation.inspect(self.hive, pid, result["id"], packet=True)
        self.assertEqual(task["sent"], seen[0])
        self.assertEqual(task["answer"], result["answer"])
        return task

    def refuse_dispatch(self, job, *, pid=None, reason):
        pid = pid or self.pid
        before = self.hive.get(pid)
        with self.assertRaisesRegex(ValueError, reason):
            dispatch.run(self.hive, pid, {"model": MODEL, **job}, invoke=self.unexpected_invocation)
        self.assertEqual(self.hive.get(pid), before)

    def unexpected_invocation(self, *args, **kwargs):
        self.fail("A blocked job reached the invocation boundary")

    def test_investigation_with_all_roles_candidate_and_withdrawal(self):
        paper = self.source("queue-memo", "paper", b"Fictional memo: only one queue group was considered.")
        prior = self.source("queue-summary", "analysis", b"An invented summary of the first group.")
        locator_check = self.source("comparison-check", "record", b"Independent toy check: two positives.")
        code = self.source("comparison-design", "code", b"Count rows whose wait is greater than four.")
        output = self.source(
            "comparison-output", "tool-output", b"Invented output: two positive rows.",
            parents=[self.raw, locator_check, code], code=code, benchmark=locator_check, check="passed",
        )
        self.refuse_dispatch({"role": "observer", "sources": [self.raw], "focus": BLIND_FOCUS},
                             reason="匿名观察材料")
        observed = {"summary": OBSERVATION,
                    "observations": [{"locator": SOURCE_LOCATOR, "text": OBSERVATION, "interest": 3}]}
        observation = self.send(
            "observer", observed, sources=[self.raw],
            inspect_material=lambda material: self.assertEqual(material, {"material": MASKED.decode()}),
        )
        for role, source in (("revisit", prior), ("compare", output)):
            with self.subTest(route=role):
                self.send(role, observed, sources=[source])

        discussion = {"summary": "Check the proposed rule.", "next": "Count waits above four."}
        self.send("researcher", dict(discussion,posts=[]), sources=[self.raw])
        coordinator = self.send("coordinator", discussion, parents=[observation["id"]])
        initial = self.spec(claim="The queue rule could explain higher waits across queue groups.",
                            origin=[observation["id"]])
        lead = self.hive.propose(self.pid, initial)["id"]
        v1 = {"lead": lead, "version": 1}
        captain = self.send("captain", discussion, parents=[coordinator["id"]], **v1)
        post = self.hive.post(self.pid, captain["answer"]["summary"], lid=lead, task=captain["id"])
        reply = self.hive.post(self.pid, "Check the two queue groups separately.", reply=post["id"], human=True)
        self.assertEqual((reply["lead"], reply["version"], reply["reply"]), (lead, 1, post["id"]))
        self.send(
            "tool-builder", discussion, parents=[captain["id"]], messages=[reply["id"]], **v1,
            inspect_material=lambda material: self.assertEqual(material["discussion"], [reply["body"]]),
        )
        challenge = self.send("red-team", {"summary": "Group labels could confound the comparison.",
                                           "verdict": "challenge"}, **v1)
        with self.assertRaisesRegex(ValueError, "待处理的反证"):
            self.hive.decide(self.pid, lead, 1, "nominate", "Check the objections.")
        self.hive.decide(self.pid, lead, 1, "hold", "Review the grouping first.", human=True)
        self.refuse_dispatch({"role": "peer-reviewer", **v1}, reason="旧案复查员")
        self.send("grave-digger", {"summary": "Limit the comparison to this example.", "verdict": "support"},
                  sources=[prior], **v1)
        with self.assertRaisesRegex(ValueError, "研究者"):
            self.hive.decide(self.pid, lead, 1, "reopen", "Ready.")
        self.hive.decide(self.pid, lead, 1, "reopen", "Narrow the claim.", human=True)

        spec = self.spec(card=self.card(lead), requires_measurement=True, origin=[observation["id"]],
                         falsifier=FALSIFIER, measurements=[dict(MEASURE, value=2, tolerance=0,
                                                               denominator=4, evidence=0)])
        spec["responses"] = {challenge["id"]: "Group labels could confound the comparison. Limit the claim to the observed sample."}
        current = self.hive.propose(self.pid, spec, lid=lead, version=1, reason="Limit the scope.")
        self.assertEqual((current["version"], current["resources"]["status"]), (2, "feasible"))
        v2 = {"lead": lead, "version": 2}
        self.refuse_dispatch({"role": "auditor", **v1}, reason="版本")
        self.refuse_dispatch({"role": "captain", "messages": [reply["id"]], **v2}, reason="旧版本")
        self.refuse_dispatch({"role": "captain", "parents": [captain["id"]], **v2}, reason="旧版本")
        current = presentation.inspect(self.hive, self.pid, lead, history=True)
        self.assertEqual(current["reviews"], [])
        self.assertEqual(current["history"][0]["reviews"][0]["task"], challenge["id"])
        with self.assertRaisesRegex(ValueError, "盲评"):
            self.hive.decide(self.pid, lead, 2, "nominate", "Too soon.")

        support = {"summary": "The supplied fixture supports the limited claim.", "verdict": "support"}
        self.send("librarian", {**support, "novelty": "variant",
                                "citations": [{"source": paper, "locator": "paragraph 1"}]},
                  sources=[paper], **v2)
        for role in ("peer-reviewer", "auditor", "safety-reader"):
            with self.subTest(role=role):
                reply_fields = (dict(support, checks=dict.fromkeys(evidence.CHECKS, True),
                                     resolutions={challenge["id"]: True}) if role == "auditor" else support)
                self.send(role, reply_fields, **v2)
        self.refuse_dispatch({"role": "re-measurer", "sources": [self.raw], "focus": BLIND_FOCUS,
                              "parents": [captain["id"]], **v2}, reason="独立任务")

        def recalculate(material):
            self.assertEqual(material, {"question": BLIND_FOCUS, "records": [MASKED.decode()], "targets": [MEASURE]})
            rows = material["records"][0].splitlines()[1:]
            count_above_four = sum(int(row.rsplit(",", 1)[-1]) > 4 for row in rows)
            return {"summary": f"{count_above_four} of {len(rows)} rows exceed four.", "verdict": "support",
                    "measurements": [dict(MEASURE, denominator=len(rows), value=count_above_four)]}

        measured = self.send("re-measurer", recalculate, sources=[self.raw], focus=BLIND_FOCUS, **v2)
        self.assertEqual(measured["answer"]["summary"], "2 of 4 rows exceed four.")
        calibration_text = "Anonymous practice example about another invented queue."
        calibration = self.source("practice-grade", "human-calibration", b"Fictional scorer: practice case.",
                                  view=calibration_text.encode(), reference={"lead":"practice-one","version":1})
        self.refuse_dispatch({"role": "mock-grader", "messages": [reply["id"]], **v2}, reason="独立任务")
        self.refuse_dispatch({"role": "mock-grader", "sources": [paper], **v2}, reason="盲评")
        blind = {"claim": CLAIM, "evidence": [OBSERVATION]}
        grade = {**support, "scientific": 2, "technical": 4, "probability": 0.6}
        grades = []
        for options, expected in (
            ({}, blind),
            ({"calibration": calibration}, {**blind, "calibration": calibration_text}),
        ):
            grades.append(self.send("mock-grader", grade, **options, **v2,
                                    inspect_material=lambda material: self.assertEqual(material, expected)))
        self.assertEqual(self.hive.decide(self.pid, lead, 2, "nominate", "Two independent grades.")["status"],
                         "candidate")
        grades.append(self.send("mock-grader", grade, **v2,
                                inspect_material=lambda material: self.assertEqual(material, blind)))
        self.assertEqual(self.hive.get(self.pid)["leads"][lead]["status"], "open")
        self.refuse_dispatch({"role": "mock-grader", **v2}, reason="三份盲评")
        required_roles = {
            "researcher", "observer", "revisit", "compare", "coordinator", "captain", "tool-builder", "librarian",
            "peer-reviewer", "red-team", "grave-digger", "auditor", "mock-grader", "re-measurer", "safety-reader",
        }
        self.assertTrue(required_roles <= self.invoked_roles)
        self.assertEqual(self.invoked_roles, set(roles.RULES))

        current = presentation.inspect(self.hive, self.pid, lead)
        self.assertTrue(all(review["version"] == 2 for review in current["reviews"]))
        self.assertEqual([entry["task"] for entry in current["grades"]], [task["id"] for task in grades])
        self.assertEqual([entry["score"] for entry in current["grades"]], [4, 4, 4])
        self.assertEqual([entry["calibration"] for entry in current["grades"]], [None, calibration, None])
        self.assertEqual(len({task["thread"] for task in grades}), 3)
        self.assertEqual(self.hive.decide(self.pid, lead, 2, "nominate", "Current checks complete.")["status"],
                         "candidate")

        copy = self.hive.propose(self.pid, self.spec())["id"]
        self.hive.merge(self.pid, lead, copy, "Two versions of the same idea.")
        self.assertEqual(self.hive.get(self.pid)["leads"][copy]["merged_into"], lead)
        self.hive.merge(self.pid, lead, copy, "Preserve the alternative scope.", undo=True)
        self.assertNotIn("merged_into", self.hive.get(self.pid)["leads"][copy])
        self.assertEqual(self.hive.get(self.pid)["leads"][copy]["evidence"], spec["evidence"])

        catalog = self.root / "before-withdrawal"
        presentation.export(self.hive, self.pid, catalog, "catalog")
        page = catalog / f"{lead}.html"
        html = page.read_text(encoding="utf-8")
        self.assertIn(TITLE, html)
        self.assertIn("https://example.invalid/queue-records", html)
        before = self.hive.get(self.pid)
        board = presentation.snapshot(self.hive)["projects"][0]
        self.assertTrue(any(item["id"] == lead and item["status"] == "candidate" for item in board["leads"]))
        self.assertEqual(next(item for item in board["messages"] if item["id"] == reply["id"])["reply"],
                         post["id"])
        self.assertEqual(self.hive.get(self.pid), before)
        with self.assertRaisesRegex(ValueError, "研究者"):
            self.hive.decide(self.pid, lead, 2, "endorse", "Requires explicit approval.")
        self.assertEqual(self.hive.decide(self.pid, lead, 2, "endorse", "Approve the candidate.",
                                          human=True)["status"], "endorsed")
        with self.assertRaisesRegex(ValueError, "直接实验"):
            self.hive.decide(self.pid, lead, 2, "finding", "The experiment is pending.", human=True)

        other = self.project()
        memo_summary = self.source("memo-summary", "analysis", b"Toy summary of the memo.", parents=[paper])
        shared = self.hive.share(self.pid, other, memo_summary)
        copied_paper = shared["mapping"][paper]
        copied_summary = shared["id"]
        other_lead = self.hive.propose(other, self.spec(source=copied_summary))["id"]
        memo_post = self.hive.post(other, "Discuss the memo summary.", lid=other_lead)
        changed = self.hive.invalidate(self.pid, paper, "withdrawn", "The test memo was withdrawn.")
        self.assertEqual(changed["affected"], {self.pid: [paper], other: [copied_paper]})
        original = self.hive.get(self.pid)
        self.assertEqual(original["sources"][paper]["status"], "withdrawn")
        self.assertEqual(original["sources"][memo_summary]["status"], "blocked")
        retired = original["leads"][lead]
        self.assertEqual((retired["status"], retired["version"]), ("invalid", 3))
        self.assertEqual(retired["history"][-1]["status"], "endorsed")
        self.assertEqual(retired["grades"], [])
        self.assertEqual(original["leads"][copy]["status"], "open")
        self.assertEqual(original["tasks"][measured["id"]]["status"], "complete")
        self.assertTrue(original["tasks"][measured["id"]]["valid"])
        self.assertFalse(next(task for task in original["tasks"].values()
                              if task["role"] == "librarian")["valid"])
        shared_state = self.hive.get(other)
        self.assertEqual(shared_state["sources"][copied_summary]["status"], "blocked")
        self.assertEqual(shared_state["leads"][other_lead]["status"], "invalid")
        self.assertFalse(presentation.inspect(self.hive, other, memo_post["id"])["valid"])
        self.refuse_dispatch({"role": "auditor", "lead": lead, "version": 3}, reason="无效线索")

        fresh = self.root / "after-withdrawal"
        index = presentation.export(self.hive, self.pid, fresh, "catalog")
        self.assertTrue(index.is_file())
        self.assertFalse((fresh / page.name).exists())
        self.assertTrue(page.is_file())
        self.assertEqual(self.hive.pause(self.pid, finish=True), {"status": "closed", "pending": []})
        self.refuse_dispatch({"role": "coordinator"}, reason="不接受派工")
        self.assertEqual(Hive(self.hive.path).verify()["integrity"], "ok")

    def test_pause_preserves_inflight_slot_and_resume_preserves_budget(self):
        pid = self.project(max_workers=1, max_calls=2, max_minutes=1)
        job = {"role": "coordinator", "model": MODEL, "minutes": 0.25, "effort": "low"}
        started, exited = Event(), Event()
        answer = {"summary": "Wait for the pending comparison.", "next": "Review it once ready."}

        def inflight(prompt, model, *, effort, timeout, on_start, cancelled):
            self.assertEqual((effort, timeout), ("low", 15))
            on_start(os.getpid())
            started.set()
            self.assertTrue(exited.wait(5), "Test did not release fake worker")
            self.assertTrue(cancelled())
            return self.receipt(answer)

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(dispatch.run, self.hive, pid, job, invoke=inflight)
            try:
                self.assertTrue(started.wait(5), "Fake worker did not start")
                running, = self.hive.get(pid)["tasks"].values()
                self.assertEqual(running["status"], "running")
                tid = running["id"]
                self.refuse_dispatch(job, pid=pid, reason="并发上限")
                self.advance(10)
                self.assertEqual(self.hive.pause(pid), {"status": "paused", "pending": [tid]})
                self.assertEqual(self.hive.get(pid)["tasks"][tid]["status"], "stopping")
                with self.assertRaisesRegex(ValueError, "未核实退出"):
                    self.hive.resume(pid)
                self.assertEqual(dispatch.recover(self.hive, pid)["pending"], [tid])
                self.advance(600)
                self.assertEqual(engine.elapsed(self.hive.get(pid)), 10)
                self.refuse_dispatch(job, pid=pid, reason="不接受派工")
            finally:
                exited.set()
            self.assertEqual(future.result(timeout=5)["status"], "cancelled")

        hive = Hive(self.hive.path)
        self.assertEqual(dispatch.recover(hive, pid)["pending"], [])
        self.assertEqual(hive.resume(pid)["status"], "running")
        self.advance(48)

        def last_call(prompt, model, *, effort, timeout, on_start, cancelled):
            self.assertEqual(timeout, 2)
            self.assertFalse(cancelled())
            self.advance(3)
            self.assertTrue(cancelled())
            return self.receipt(answer)

        self.assertEqual(dispatch.run(hive, pid, job, invoke=last_call)["status"], "timeout")
        self.refuse_dispatch(job, pid=pid, reason="时限已到")
        self.assertEqual(engine.usage(hive.get(pid))["active"], 0)
        self.assertEqual(engine.usage(hive.get(pid))["measured_tokens"], {"input_tokens": 14, "output_tokens": 6})
        self.assertEqual(len(hive.get(pid)["tasks"]), 2)

    def test_call_limit_and_manual_cpu_reservation_are_distinct(self):
        pid = self.project(max_calls=1, max_minutes=1)
        source = self.source("clock-records", "record", b"Fictitious timing record.", pid=pid)
        allocation = controls.reserve(self.hive, pid, {
            "purpose": "Fixture accounting", "sources": [source], "gpus": 0, "minutes": 1,
            "permission": "Invented local CPU allocation",
        })
        self.assertEqual(self.hive.pause(pid)["pending"], [allocation["id"]])
        with self.assertRaisesRegex(ValueError, "未核实退出"):
            self.hive.resume(pid)
        self.assertEqual(controls.release(self.hive, pid, allocation["id"], 0, "Fake usage receipt")["status"],
                         "closed")
        self.hive.resume(pid)
        self.send("coordinator", {"summary": "Examined the ledger.", "next": "Stop."}, pid=pid)
        self.refuse_dispatch({"role": "coordinator"}, pid=pid, reason="调用预算不足")
        self.assertEqual(engine.usage(self.hive.get(pid))["gpu_hours"], 0)

    def test_proposal_uses_researchers_validation_budget(self):
        cases = (
            (OPTION, "feasible"),
            ({**OPTION, "hours": 2}, "infeasible"),
            ({**OPTION, "hours": None}, "unknown"),
        )
        # The investigation has 30 minutes. The later validation has one hour.
        for option, expected in cases:
            with self.subTest(validation_hours=option["hours"]):
                proposal = self.hive.propose(self.pid, self.spec(options=[option]))
                self.assertEqual(proposal["resources"]["status"], expected)
                lead = presentation.inspect(self.hive, self.pid, proposal["id"])
                self.assertEqual("验证资源尚不满足" in lead["issues"], expected != "feasible")
        self.assertEqual(engine.usage(self.hive.get(self.pid))["calls"], 0)

    def test_late_review_is_not_credited_to_revised_version(self):
        lead = self.hive.propose(self.pid, self.spec())["id"]
        v1 = {"role": "peer-reviewer", "model": MODEL, "lead": lead, "version": 1}

        def revise_while_running(prompt, model, *, effort, timeout, on_start, cancelled):
            self.assertFalse(cancelled())
            self.hive.propose(self.pid, self.spec(claim="A narrower claim."), lid=lead, version=1,
                              reason="Review no longer matches the claim.")
            self.assertTrue(cancelled())
            return self.receipt({"summary": "This applies to version one.", "verdict": "support"})

        old = dispatch.run(self.hive, self.pid, v1, invoke=revise_while_running)
        self.assertEqual(old["status"], "cancelled")
        self.assertIsNone(old["answer"])
        review = self.send("peer-reviewer", {"summary": "Version two is supported.", "verdict": "support"},
                           lead=lead, version=2)
        current = presentation.inspect(self.hive, self.pid, lead, history=True)
        self.assertEqual(current["history"][0]["reviews"], [])
        self.assertEqual([(r["version"], r["task"]) for r in current["reviews"]], [(2, review["id"])])

    def test_invalidation_stops_inflight_review_and_keeps_its_receipt(self):
        lead = self.hive.propose(self.pid, self.spec())["id"]
        job = {"role": "peer-reviewer", "model": MODEL, "lead": lead, "version": 1}

        def invalidate_while_running(prompt, model, *, effort, timeout, on_start, cancelled):
            self.assertFalse(cancelled())
            self.hive.invalidate(self.pid, self.raw, "superseded", "Fixture records were replaced.")
            self.assertTrue(cancelled())
            return self.receipt({"summary": "Reviewed the superseded records.", "verdict": "support"})

        result = dispatch.run(self.hive, self.pid, job, invoke=invalidate_while_running)
        self.assertEqual(result["status"], "cancelled")
        self.assertIsNone(result["answer"])
        project = self.hive.get(self.pid)
        current = project["leads"][lead]
        self.assertEqual((current["status"], current["version"], current["reviews"]), ("invalid", 2, []))
        task = project["tasks"][result["id"]]
        self.assertFalse(task["valid"])
        self.assertEqual(json.loads(self.hive.load(task["receipt"]))["usage"], TOKENS)
        self.assertEqual(engine.usage(project)["active"], 0)

    def test_forwarded_task_cannot_be_credited_to_new_version(self):
        original = self.hive.propose(self.pid, self.spec())
        lead = original["id"]
        task = self.send("captain", {"summary": "Version one needs a follow-up.", "next": "Check the count."},
                         lead=lead, version=1)
        first = self.hive.post(self.pid, task["answer"]["summary"], lid=lead, task=task["id"])
        self.assertEqual(first["version"], 1)
        self.hive.propose(self.pid, self.spec(claim="A revised explanation."), lid=lead, version=1,
                          reason="Changed the explanation.")
        before = self.hive.get(self.pid)
        try:
            forwarded = self.hive.post(self.pid, task["answer"]["summary"], lid=lead, task=task["id"])
        except ValueError:
            self.assertEqual(self.hive.get(self.pid), before)
            return
        self.assertEqual(forwarded["version"], task["version"],
                         "The ledger attributed a completed version-one task to version two")

    def test_completion_at_exhausted_project_deadline_has_no_credit(self):
        pid = self.project(max_minutes=1)
        job = {"role": "coordinator", "model": MODEL}
        answer = {"summary": "The deadline has arrived.", "next": "Stop."}

        def complete_at_deadline(prompt, model, *, effort, timeout, on_start, cancelled):
            self.assertEqual(timeout, 60)
            self.assertFalse(cancelled())
            self.advance(60)
            self.assertTrue(cancelled(), "The deadline must stop further work")
            return self.receipt(answer)

        result = dispatch.run(self.hive, pid, job, invoke=complete_at_deadline)
        self.assertIn(result["status"], ("timeout", "cancelled"), result)
        self.assertIsNone(result["answer"])

    def test_completed_thread_cannot_be_reused_across_projects(self):
        other = self.project()
        job = {"role": "coordinator", "model": MODEL}
        response = self.receipt({"summary": "Review the toy records.", "next": "Check the count."})

        def reused_thread(prompt, model, **kwargs):
            return response

        first = dispatch.run(self.hive, self.pid, job, invoke=reused_thread)
        self.assertEqual(first["status"], "complete")
        duplicate = dispatch.run(self.hive, other, job, invoke=reused_thread)
        self.assertEqual(duplicate["status"], "failed")
        self.assertIn("上下文已使用", duplicate["summary"])
        self.assertIsNone(duplicate["answer"])


if __name__ == "__main__":
    unittest.main()
