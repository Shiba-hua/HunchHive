"""Exercise application policy with a disposable ledger and synthetic inputs."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from hunchhive import controls, dispatch, external, presentation
from hunchhive.__main__ import execute, parser
from hunchhive.engine import Hive


JOB = {"role": "coordinator", "model": "fixture-model"}
DISCUSSION = {"summary": "Review the synthetic rows.", "next": "Compare the row counts."}
SUPPORT = {"summary": "The synthetic rows support comparison.", "verdict": "support"}
REVIEW_PACKET = {
    "claim": "Row counts may differ.", "evidence": "Synthetic rows.", "limitations": "One fixture.",
}


class AccessTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.hive = Hive(self.root / "ledger", create=True)
        self.pid = self.project()
        self.runtime = self.enterContext(patch(
            "hunchhive.runtime.call", side_effect=AssertionError("Unexpected model invocation"),
        ))
        self.outbound = self.enterContext(patch(
            "hunchhive.external.run", side_effect=AssertionError("Unexpected external invocation"),
        ))

    def project(self, **limits):
        budget = {"max_workers": 1, "max_calls": 12, "max_minutes": 120, **limits}
        return self.hive.new("Compare counts in synthetic records.", budget, {})["id"]

    def source(self, name, *, pid=None, raw=None, **overrides):
        meta = {
            "name": name, "uri": f"https://example.invalid/{name}", "kind": "record",
            "version": "v1", "license": "CC0-1.0", "verification": "Synthetic fixture",
            "access": "public", "status": "active", **overrides,
        }
        content = name.encode("utf-8") if raw is None else raw
        return self.hive.source(pid or self.pid, meta, content)

    @staticmethod
    def spec(source, **extra):
        return {
            "title": "Row counts", "claim": "The row counts may differ.",
            "test": "Compare the counts.", "options": None,
            "evidence": [{"source": source, "locator": "line 1", "text": "One recorded row."}],
            **extra,
        }

    @staticmethod
    def receipt(answer=DISCUSSION, *, thread="fixture-thread"):
        return {
            "status": "complete", "reason": "ok", "requested_model": JOB["model"],
            "thread": thread, "result": answer, "usage": {"input_tokens": 3, "output_tokens": 2},
        }

    def blocked(self, reason, operation, *args, **kwargs):
        before = self.hive.verify()
        with self.assertRaisesRegex(ValueError, reason):
            operation(*args, **kwargs)
        self.assertEqual(self.hive.verify(), before, "A refused operation changed the ledger")

    def test_store_detects_corrupt_blobs_journal_and_current_state(self):
        for kind, error in (
            ("blob", "档案内容已改变"),
            ("journal", "事件链不完整"),
            ("state", "项目与记录不一致"),
        ):
            with self.subTest(kind=kind):
                hive = Hive(self.root / kind, create=True)
                with hive.transaction() as db:
                    ref = hive.blob(b"synthetic bytes")
                    record = {"id": "P001", "events": [], "blobs": [ref]}
                    hive.save(db, record, "fixture", "First record")
                with hive.transaction() as db:
                    hive.save(db, hive.read(db, "P001"), "fixture", "Second record")
                with self.assertRaisesRegex(RuntimeError, "rollback fixture"):
                    with hive.transaction() as db:
                        hive.save(db, hive.read(db, "P001"), "fixture", "Uncommitted record")
                        raise RuntimeError("rollback fixture")
                hive = Hive(hive.path)
                self.assertEqual(hive.verify()["events"], 2)
                self.assertEqual(hive.load(ref), b"synthetic bytes")
                if kind == "blob":
                    (hive.path / "blobs" / ref).write_bytes(b"changed fixture")
                    with self.assertRaisesRegex(ValueError, error):
                        hive.load(ref)
                else:
                    with hive.transaction() as db:
                        if kind == "journal":
                            db.execute("UPDATE journal SET hash = ? WHERE seq = 1", ("altered",))
                        else:
                            record = hive.read(db, "P001")
                            record["added"] = "unlogged state"
                            db.execute("UPDATE projects SET data = ? WHERE id = ?",
                                       (json.dumps(record), "P001"))
                with self.assertRaisesRegex(ValueError, error):
                    hive.verify()

    def test_only_assigned_owner_can_start_and_settle_once(self):
        first, first_owner, _, _ = dispatch._reserve(self.hive, self.pid, JOB)
        other = self.project()
        second, second_owner, _, _ = dispatch._reserve(self.hive, other, JOB)
        self.assertEqual(first, second, "Task IDs are scoped to their project")
        self.blocked("归属不符", dispatch._started, self.hive, self.pid, first, second_owner, os.getpid())
        self.blocked("归属不符", dispatch._finish, self.hive, other, second, first_owner, self.receipt())
        self.assertNotIn("owner", presentation.inspect(self.hive, self.pid, first, packet=True))
        dispatch._started(self.hive, self.pid, first, first_owner, os.getpid())
        result = dispatch._finish(self.hive, self.pid, first, first_owner, self.receipt())
        self.assertEqual((result["status"], result["answer"]), ("complete", DISCUSSION))
        self.blocked("已结算", dispatch._finish, self.hive, self.pid, first, first_owner, self.receipt())
        dispatch._finish(self.hive, other, second, second_owner, {"status": "cancelled"})

    def test_pause_cancels_reply_and_reopen_preserves_call_history(self):
        source = self.source("counts")["id"]
        lead = self.hive.propose(self.pid, self.spec(source))
        job = {**JOB, "role": "peer-reviewer", "lead": lead["id"], "version": lead["version"]}

        def invoke(prompt, model, *, effort, timeout, on_start, cancelled):
            on_start(os.getpid())
            self.assertFalse(cancelled())
            paused = self.hive.pause(self.pid)
            self.assertEqual(len(paused["pending"]), 1)
            self.assertTrue(cancelled())
            self.blocked("未核实退出", self.hive.resume, self.pid)
            self.blocked("不接受派工", dispatch.run, self.hive, self.pid, job)
            return self.receipt(SUPPORT)

        result = dispatch.run(self.hive, self.pid, job, invoke=invoke)
        self.assertEqual((result["status"], result["answer"]), ("cancelled", None))
        reopened = Hive(self.hive.path)
        state = reopened.get(self.pid)
        self.assertEqual(state["leads"][lead["id"]]["reviews"], [])
        task = state["tasks"][result["id"]]
        self.assertNotIn("answer", task)
        self.assertEqual(json.loads(reopened.load(task["receipt"]))["usage"]["input_tokens"], 3)
        self.assertEqual(dispatch.recover(reopened, self.pid)["pending"], [])
        self.assertEqual(reopened.resume(self.pid)["status"], "running")
        self.assertEqual(set(reopened.get(self.pid)["tasks"]), {result["id"]})
        self.runtime.assert_not_called()

    def test_new_withdrawal_notice_invalidates_existing_material_across_projects(self):
        paper = self.source("paper", kind="paper", uri="https://arxiv.org/abs/9999.99999v1")["id"]
        other = self.project()
        shared = self.hive.share(self.pid, other, paper)["id"]
        derived = self.source("analysis", pid=other, kind="analysis", parents=[shared])["id"]
        lead = self.hive.propose(other, self.spec(derived))["id"]
        note = self.hive.post(other, "Compare this analysis.", lid=lead)["id"]
        task = dispatch.run(self.hive, other, {**JOB, "messages": [note]},
                            invoke=lambda *args, **kwargs: self.receipt())
        self.assertEqual(task["status"], "complete")
        before = self.hive.get(other)
        self.assertEqual(before["sources"][shared]["status"], "active")
        self.assertTrue(before["tasks"][task["id"]]["valid"])

        notice = self.source("notice", pid=other, kind="paper", status="withdrawn", version="v2",
                             uri="https://arxiv.org/pdf/9999.99999v2")
        self.assertEqual(self.hive.get(self.pid)["sources"][paper]["status"], "withdrawn")
        state = self.hive.get(other)
        self.assertEqual(state["sources"][notice["id"]]["status"], "withdrawn")
        self.assertEqual(state["sources"][shared]["status"], "withdrawn")
        self.assertEqual(state["sources"][derived]["status"], "blocked")
        self.assertEqual((state["leads"][lead]["status"], state["leads"][lead]["version"]), ("invalid", 2))
        self.assertFalse(state["tasks"][task["id"]]["valid"])
        self.assertFalse(presentation.inspect(self.hive, other, note)["valid"])
        for context in (
            {"sources": [derived]}, {"messages": [note]}, {"parents": [task["id"]]},
            {"lead": lead, "version": 2},
        ):
            with self.subTest(context=context):
                self.blocked("失效|无效|前序任务", dispatch.run, self.hive, other, {**JOB, **context})
        self.runtime.assert_not_called()

    def test_superseded_material_requires_new_version_and_fresh_review(self):
        old = self.source("counts")["id"]
        first = self.hive.propose(self.pid, self.spec(old))
        lead = first["id"]
        note = self.hive.post(self.pid, "Refer to the old records.", lid=lead)["id"]
        self.hive.invalidate(self.pid, old, "superseded", "A corrected version is available.")
        self.assertEqual(self.hive.get(self.pid)["sources"][old]["status"], "superseded")
        self.blocked("失效", self.hive.propose, self.pid, self.spec(old))
        self.blocked("失效", self.hive.decide, self.pid, lead, 2, "reopen", "Check again.", human=True)
        fresh = self.source("counts", version="v2", raw=b"Corrected counts")["id"]
        current = self.hive.propose(self.pid, self.spec(fresh), lid=lead, version=2, reason="Corrected data")
        self.assertEqual(current["version"], 3)
        record = presentation.inspect(self.hive, self.pid, lead, history=True)
        self.assertEqual((record["status"], record["sources"], record["reviews"]), ("open", [fresh], []))
        self.assertEqual([version["status"] for version in record["history"]], ["open", "invalid"])
        self.blocked("无效", dispatch.run, self.hive, self.pid, {**JOB, "messages": [note]})

    def test_task_on_invalidated_lead_cannot_be_reused_as_proposal_origin(self):
        raw = self.source("counts")["id"]
        paper = self.source("paper", kind="paper")["id"]
        lead = self.hive.propose(self.pid, self.spec(raw))["id"]
        captain = dispatch.run(self.hive, self.pid, {**JOB, "role": "captain", "lead": lead, "version": 1},
                               invoke=lambda *args, **kwargs: self.receipt(thread="captain"))
        review = {**SUPPORT, "novelty": "variant", "citations": [{"source": paper, "locator": "line 1"}]}
        librarian = dispatch.run(
            self.hive, self.pid, {**JOB, "role": "librarian", "lead": lead, "version": 1, "sources": [paper]},
            invoke=lambda *args, **kwargs: self.receipt(review, thread="librarian"),
        )
        self.assertEqual((captain["status"], librarian["status"]), ("complete", "complete"))
        self.hive.invalidate(self.pid, paper, "withdrawn", "The literature check must be repeated.")
        state = self.hive.get(self.pid)
        self.assertEqual(state["leads"][lead]["status"], "invalid")
        self.assertEqual(state["sources"][raw]["status"], "active")
        self.blocked("上游工作.*(无效|旧版本)", self.hive.propose, self.pid,
                     self.spec(raw, origin=[captain["id"]]))

    def test_unknown_and_nonpublic_material_cannot_cross_policy_boundaries(self):
        other = self.project()
        self.blocked("核对权限", self.source, "bad-access", access="unspecified")
        unknown = self.source("pending", status="unknown")["id"]
        local = self.source("local", access="local")["id"]
        authorized = self.source("authorized", access="authorized")["id"]
        self.blocked("未登记", dispatch.run, self.hive, self.pid, {**JOB, "sources": ["S999"]})
        self.blocked("未核实", dispatch.run, self.hive, self.pid, {**JOB, "sources": [unknown]})
        self.blocked("未核实", self.hive.propose, self.pid, self.spec(unknown))
        self.blocked("未核实", self.hive.share, self.pid, other, unknown)
        self.blocked("只可在本地", dispatch.run, self.hive, self.pid, {**JOB, "sources": [local]})
        self.blocked("放宽上游权限", self.source, "local-derived", access="authorized", parents=[local])
        self.blocked("放宽上游权限", self.source, "authorized-derived", parents=[authorized])
        for source in (local, authorized):
            self.blocked("非公开", self.hive.share, self.pid, other, source)
        bridge = external._Bridge(self.root / "fixture-bridge", b"synthetic bridge identity")
        with patch.object(external, "_load_bridge", return_value=bridge):
            approval = external.prepare("kimi-code", REVIEW_PACKET)["approval_digest"]
            result = self.hive.propose(self.pid, self.spec(authorized))
            self.blocked("公开材料", controls.send, self.hive, self.pid, result["id"], result["version"],
                         "kimi-code", REVIEW_PACKET, approval)
        checked = self.source("pending", status="active", verification="Rights and version confirmed")["id"]
        self.assertNotEqual(checked, unknown)
        self.assertEqual(self.hive.get(self.pid)["sources"][unknown]["status"], "unknown")
        self.assertEqual(dispatch.preview(self.hive, self.pid, {**JOB, "sources": [checked, authorized]})["sources"],
                         sorted([checked, authorized]))
        self.runtime.assert_not_called()
        self.outbound.assert_not_called()

    def test_retraction_refuses_versioned_links_and_byte_identical_aliases(self):
        raw = b"Invented paper text"
        paper = self.source("paper", kind="paper", raw=raw, uri="https://arxiv.org/abs/9999.99998v1")["id"]
        other = self.project()
        mirror = self.source("mirror", pid=other, kind="paper", raw=raw)["id"]
        newer = self.source("paper-revision", pid=other, kind="paper",
                            uri="https://arxiv.org/html/9999.99998v2")["id"]
        self.hive.invalidate(self.pid, paper, "retracted", "Fixture retraction")
        for sid in (mirror, newer):
            self.assertEqual(self.hive.get(other)["sources"][sid]["status"], "retracted")
        for uri, content in (
            ("https://arxiv.org/pdf/9999.99998v3", b"Another version"),
            ("https://example.invalid/second-mirror", raw),
        ):
            self.blocked("已有撤回", self.source, "new-registration", pid=other, kind="paper", uri=uri, raw=content)
        self.blocked("已登记撤回", self.hive.invalidate, self.pid, paper, "superseded", "Later update")

    def test_invalidating_parent_preserves_child_retraction(self):
        parent = self.source("parent")["id"]
        child = self.source("derived-paper", kind="paper", parents=[parent])["id"]
        self.hive.invalidate(self.pid, child, "retracted", "The derived paper was retracted.")
        self.hive.invalidate(self.pid, parent, "superseded", "The input was replaced.")
        with self.subTest(check="recorded retraction"):
            self.assertEqual(self.hive.get(self.pid)["sources"][child]["status"], "retracted")
        with self.subTest(check="active registration"):
            self.blocked("已有撤回", self.source, "derived-paper", kind="paper", version="v2")

    def test_sharing_existing_copy_preserves_invalidation_path(self):
        other = self.project()
        root = self.source("upstream")["id"]
        derived = self.source("analysis", kind="analysis", parents=[root])["id"]
        self.source("analysis", pid=other, kind="analysis")
        before = self.hive.verify()
        try:
            shared = self.hive.share(self.pid, other, derived)["id"]
        except ValueError:
            # Rejecting a matching copy with different provenance is also safe.
            self.assertEqual(self.hive.verify(), before)
            return
        lead = self.hive.propose(other, self.spec(shared))["id"]
        self.hive.invalidate(self.pid, root, "withdrawn", "The underlying record was withdrawn.")
        with self.subTest(check="derived copy"):
            self.assertEqual(self.hive.get(other)["sources"][shared]["status"], "blocked")
        with self.subTest(check="destination lead"):
            self.assertEqual(self.hive.get(other)["leads"][lead]["status"], "invalid")
        with self.subTest(check="downstream dispatch"):
            self.blocked("失效|无效", dispatch.run, self.hive, other, {**JOB, "sources": [shared]})

    def test_reserve_and_release_account_for_pending_and_spent_resources(self):
        pid = self.project(max_gpus=2, max_gpu_hours=1)
        source = self.source("counts", pid=pid)["id"]
        spec = {"purpose": "Synthetic accounting entry", "sources": [source], "gpus": 2,
                "minutes": 30, "permission": "Fixture attestation"}
        self.blocked("permission", controls.reserve, self.hive, pid, {**spec, "permission": ""})
        self.blocked("剩余时间", controls.reserve, self.hive, pid, {**spec, "minutes": 121})
        first = controls.reserve(self.hive, pid, spec)
        self.assertEqual((first["status"], first["reserved_hours"]), ("reserved", 1))
        self.blocked("卡数", controls.reserve, self.hive, pid, {**spec, "gpus": 1, "minutes": 15})
        result = controls.release(self.hive, pid, first["id"], 0.5, "Fixture exit receipt")
        self.assertEqual((result["status"], result["actual"]), ("closed", 0.5))
        self.blocked("已结算", controls.release, self.hive, pid, first["id"], 0.5, "Duplicate receipt")
        self.blocked("卡时", controls.reserve, self.hive, pid, spec)
        second = controls.reserve(self.hive, pid, {**spec, "gpus": 1})
        self.hive.invalidate(pid, source, "withdrawn", "The reserved work lost its source.")
        current = self.hive.get(pid)["allocations"][-1]
        self.assertEqual((current["id"], current["status"]), (second["id"], "stop-requested"))
        self.assertEqual(self.hive.pause(pid)["pending"], [second["id"]])
        self.blocked("未核实退出", self.hive.resume, pid)
        controls.release(self.hive, pid, second["id"], 0, "Fixture confirms the slot is free")
        self.assertEqual(self.hive.resume(pid)["status"], "running")
        self.assertEqual(self.hive.get(pid)["gpu_hours"], 0.5)

    def test_reopening_researcher_hold_requires_researcher(self):
        source = self.source("counts")["id"]
        lead = self.hive.propose(self.pid, self.spec(source))["id"]
        self.hive.decide(self.pid, lead, 1, "hold", "Researcher asks to wait.", human=True)
        self.blocked("研究者", self.hive.decide, self.pid, lead, 1, "reopen", "Ready to continue.")
        self.blocked("旧案复查员", dispatch.run, self.hive, self.pid,
                     {**JOB, "role": "peer-reviewer", "lead": lead, "version": 1})
        reopened = self.hive.decide(self.pid, lead, 1, "reopen", "Researcher asks to continue.", human=True)
        self.assertEqual(reopened["status"], "open")

    def test_repeating_hold_cannot_remove_researcher_reopen_requirement(self):
        source = self.source("counts")["id"]
        lead = self.hive.propose(self.pid, self.spec(source))["id"]
        self.hive.decide(self.pid, lead, 1, "hold", "Researcher asks to wait.", human=True)
        before = self.hive.verify()
        try:
            self.hive.decide(self.pid, lead, 1, "hold", "Coordinator also recommends waiting.")
        except ValueError:
            self.assertEqual(self.hive.verify(), before)
        self.blocked("研究者", self.hive.decide, self.pid, lead, 1, "reopen", "Coordinator suggests resuming.")

    def test_unattended_actions_require_explicit_safe_inputs(self):
        spec = self.root / "job.json"
        cli = parser()
        args = ["--home", str(self.hive.path), "run", self.pid, str(spec)]
        spec.write_text(json.dumps(JOB), encoding="utf-8")
        before = self.hive.verify()
        self.assertIn("prompt", execute(cli.parse_args(args)))
        self.assertEqual(self.hive.verify(), before)
        self.runtime.assert_not_called()

        spec.write_text(json.dumps({**JOB, "command": "fixture-action"}), encoding="utf-8")
        self.blocked("不支持的字段", execute, cli.parse_args([*args, "--execute"]))
        self.runtime.assert_not_called()

        spec.write_text(json.dumps(JOB), encoding="utf-8")
        reply = self.receipt({**DISCUSSION, "command": "fixture-action"})
        self.runtime.side_effect = None
        self.runtime.return_value = reply
        result = execute(cli.parse_args([*args, "--backend", "cli", "--execute"]))
        self.runtime.assert_called_once()
        self.assertEqual((result["status"], result["answer"]), ("failed", None))
        self.assertIn("不支持的字段", result["summary"])

        source = self.source("counts")["id"]
        lead = self.hive.propose(self.pid, self.spec(source))
        bridge = external._Bridge(self.root / "fixture-bridge", b"synthetic bridge identity")
        with patch.object(external, "_load_bridge", return_value=bridge):
            approval = external.prepare("kimi-code", REVIEW_PACKET)["approval_digest"]
            for packet, consent in (
                (REVIEW_PACKET, None),
                ({**REVIEW_PACKET, "evidence": "Different synthetic rows."}, approval),
            ):
                self.blocked("尚未获本次批准", controls.send, self.hive, self.pid, lead["id"], lead["version"],
                             "kimi-code", packet, consent)
        self.outbound.assert_not_called()


if __name__ == "__main__":
    unittest.main()
