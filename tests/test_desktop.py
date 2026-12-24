"""Exercise real ledger transitions with explicit synthetic Desktop events."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import shutil
import unittest
from unittest.mock import patch

from hunchhive import desktop, dispatch, receipts
from hunchhive.engine import Hive, usage
from hunchhive.store import dumps

ROOT = Path(__file__).resolve().parents[1]
JOB = {"role": "captain"}
OK = {"summary": "fixture result", "next": "test separately"}
AGENT = "agent-fixture-1"


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="hh 'desktop' ")))
        self.h = Hive(self.root / "db", create=True)
        self.p = self.project()
        self.cli = self.enterContext(patch("hunchhive.runtime.call", side_effect=AssertionError("No CLI")))

    def project(self, **extra):
        return self.h.new(
            "Restricted commission wording",
            dict(dict(max_workers=4, max_calls=20, max_minutes=10), **extra),
            {},
        )["id"]

    def source(self, name="public", kind="raw", masked=True):
        return self.h.source(
            self.p,
            dict(
                name="Original label",
                kind=kind,
                uri="urn:fixture:" + name,
                access=name,
                version="1",
                verification="test",
                status="active",
                license="fixture",
                transformation="strip label",
            ),
            b"private label " + name.encode(),
            view=b"row " + name.encode(),
            masked=masked,
        )["id"]

    def step(self, ticket, step, **args):
        return desktop.handle(self.h, self.p, step, dict(ticket=ticket, **args))

    def start(self, job=None, agent=AGENT):
        ticket = dispatch.run(self.h, self.p, job or JOB)
        spawn = self.step(ticket, "launch")["spawn"]
        self.step(ticket, "attach", spawned={"agent_id": agent, "nickname": "fixture"})
        return ticket, spawn

    def task(self, ticket):
        return self.h.get(self.p)["tasks"][ticket["task"]]

    def raw(self, ticket, answer=None, used=None):
        t = self.task(ticket)
        return json.dumps(
            dict(
                ticket=t.get("continuation", t)["nonce"],
                tools_used=used or [],
                answer=OK if answer is None else answer,
            )
        )

    def finish(self, ticket, raw=None, agent=AGENT, **opts):
        return self.step(
            ticket,
            "settle",
            agent_id=agent,
            closed={"previous_status": {"completed": self.raw(ticket) if raw is None else raw}},
            **opts,
        )

    def test_default_is_native_and_only_the_host_can_supply_a_completion(self):
        ticket = dispatch.run(self.h, self.p, JOB)
        t = self.task(ticket)
        self.assertEqual((t["backend"], t["native_phase"], t["status"]), ("desktop", "reserved", "running"))
        self.assertNotIn(ticket["token"], dumps(self.h.get(self.p)))
        with self.assertRaisesRegex(ValueError, "原生"):
            dispatch._finish(self.h, self.p, ticket["task"], ticket["token"], {"status": "failed"})
        with self.assertRaises(ValueError):
            self.finish(ticket)
        args = self.step(ticket, "launch")["spawn"]
        self.assertFalse(args["fork_context"])
        self.assertNotIn("model", args)
        self.assertNotIn(ticket["token"], args["message"])
        self.assertEqual(args["message"], self.h.load(t["prompt"]).decode())
        with self.assertRaises(ValueError):
            self.step(ticket, "launch")
        self.step(ticket, "attach", spawned={"agent_id": AGENT})
        self.assertEqual(self.finish(ticket)["status"], "complete")
        self.assertIsNone(self.task(ticket)["actual_model"])
        self.assertEqual(self.task(ticket)["identity"], "unverified")
        self.assertEqual(self.task(ticket)["usage"], {})
        self.assertEqual(usage(self.h.get(self.p))["active"], 0)
        receipts.dependencies(self.h, self.h.get(self.p), tasks=[ticket["task"]])
        with self.assertRaises(ValueError):
            self.finish(ticket)
        self.cli.assert_not_called()

    def test_interrupted_desktop_never_recovered_by_pid_or_automatic_retry(self):
        key, _ = self.start()
        self.h.pause(self.p)
        self.assertEqual(dispatch.recover(Hive(self.h.path), self.p)["pending"], [key["task"]])
        with self.assertRaises(ValueError):
            self.h.resume(self.p)
        self.assertEqual(self.step(key, "poll", agent_id=AGENT)["remaining"], 0)
        data = dict(task=key["task"], agent_id=AGENT, reason="verified host closed")
        with self.assertRaises(ValueError):
            desktop.handle(self.h, self.p, "retire", data)
        with self.assertRaises(ValueError):
            desktop.handle(self.h, self.p, "retire", dict(data, agent_id="wrong"), confirmed_stopped=True)
        result = desktop.handle(self.h, self.p, "retire", data, confirmed_stopped=True)
        self.assertEqual(result["status"], "cancelled")
        self.h.resume(self.p)
        self.assertEqual(len(self.h.get(self.p)["tasks"]), 1)

    def test_role_isolation_and_instructions(self):
        sid = self.source()
        job = dict(role="observer", sources=[sid], model="gpt-6.3-astra", effort="ultra")
        preview = desktop.preview(self.h, self.p, job)
        self.assertEqual(usage(self.h.get(self.p))["calls"], 0)
        self.assertIn("row public", preview["prompt"])
        for s in ("Original label", "Restricted commission wording", "private label"):
            self.assertNotIn(s, preview["prompt"])
        for opt in (
            dict(tools="web"),
            dict(tools="local"),
            dict(focus="Theory"),
            dict(fork_context=True),
            dict(parents=[]),
            dict(messages=[]),
            dict(follow_up="M001"),
        ):
            with self.assertRaises(ValueError):
                desktop.reserve(self.h, self.p, dict(job, **opt))
        key, spawn = self.start(job)
        self.assertEqual(spawn["model"], job["model"])
        self.assertEqual(spawn["reasoning_effort"], "ultra")
        reply = dict(summary="obs", observations=[])
        self.assertEqual(self.finish(key, self.raw(key, reply, ["web"]))["status"], "failed")

    def test_open_tasks_require_scope_and_public_inputs(self):
        restricted = self.source("authorized")
        for j in (
            dict(JOB, tools="web"),
            dict(JOB, tools="web", focus="test", sources=[restricted]),
            dict(JOB, tools="local", focus="test", sources=[restricted]),
        ):
            with self.assertRaises(ValueError):
                desktop.reserve(self.h, self.p, j)
        ticket, spawn = self.start(dict(JOB, tools="local", focus="Recount the supplied rows"))
        self.assertIn("本地 CPU", spawn["message"])
        self.assertNotIn("不调用工具。", spawn["message"])
        self.assertEqual(self.finish(ticket, self.raw(ticket, used=["local"]))["status"], "complete")

    def test_model_allowances_atomic_batch_and_reuse(self):
        self.p = self.project(max_workers=2, max_calls=3, model_limits={"inherit": 1, "gpt-6.3-astra": 1})
        for batch in ([JOB, JOB], [JOB, dict(JOB, model="unlisted")]):
            with self.assertRaises(ValueError):
                dispatch.batch(self.h, self.p, batch)
        self.assertEqual(self.h.get(self.p)["tasks"], {})
        tickets = dispatch.batch(self.h, self.p, [JOB, dict(JOB, model="gpt-6.3-astra", effort="persistent")])
        for ticket in tickets:
            self.step(ticket, "launch")
        self.step(tickets[0], "attach", spawned={"agent_id": AGENT})
        with self.assertRaisesRegex(ValueError, "已使用"):
            self.step(tickets[1], "attach", spawned={"agent_id": AGENT})
        self.finish(tickets[0])
        self.step(tickets[1], "abort", reason="host_refused")
        with self.assertRaisesRegex(ValueError, "上限"):
            dispatch.run(self.h, self.p, JOB)
        self.assertEqual(usage(self.h.get(self.p))["calls"], 2)

    def test_parallel_reply_swap_duplicate_keys_and_identity(self):
        for i, why in enumerate(("switch", "duplicate", "actual_model", "discard", "no-identity")):
            agent = f"agent-{i}"
            k, _ = self.start(dict(JOB, require_identity=why == "no-identity"), agent)
            raw = self.raw(k)
            if why == "switch":
                raw = raw.replace(self.task(k)["nonce"], "other")
            if why == "duplicate":
                raw = '{"answer":{},' + raw[1:]
            if why == "actual_model":
                raw = '{"actual_model":"self-report",' + raw[1:]
            self.assertEqual(self.finish(k, raw, agent, discard=why == "discard")["status"], "failed", why)
            self.assertNotIn("answer", self.task(k))

    def test_in_flight_withdrawal_deadline_and_ambiguous_close(self):
        key, _ = self.start(dict(JOB, sources=[self.source()]))
        with self.assertRaises(ValueError):
            self.step(key, "settle", agent_id=AGENT, closed=dict(previous_status="not_found"))
        with self.assertRaises(ValueError):
            self.finish(key, agent="unrelated")
        with self.assertRaises(ValueError):
            self.finish(dict(key, token="wrong"))
        self.h.invalidate(self.p, "S001", "withdrawn", "invalid")
        self.assertEqual(self.finish(key)["status"], "cancelled")
        k, _ = self.start(agent="different")
        with patch.object(dispatch, "seconds", return_value=600):
            self.assertEqual(self.finish(k, agent="different")["status"], "timeout")

    def test_corrupted_request_receipt_and_cross_project_handoff(self):
        k, _ = self.start()
        self.finish(k)
        source = self.task(k)["spawn_receipt"]
        blob = self.h.path / "blobs" / source
        blob.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "快照"):
            self.h.post(self.p, OK["summary"], task=k["task"])
        other = self.project()
        with self.assertRaisesRegex(ValueError, "委托与派工"):
            desktop.handle(self.h, other, "launch", {"ticket": k})

    def test_pause_before_launch_and_missing_authority(self):
        k = desktop.reserve(self.h, self.p, JOB)
        self.h.pause(self.p)
        with self.assertRaises(ValueError):
            self.step(k, "launch")
        self.assertEqual(self.step(k, "abort", reason="paused")["status"], "cancelled")
        self.h.resume(self.p)
        k = desktop.reserve(self.h, self.p, JOB)
        self.step(k, "launch")
        with self.assertRaises(ValueError):
            self.step(k, "abort", reason="unknown")
        self.assertEqual(desktop.pending(self.h.get(self.p))[0]["phase"], "launching")

    def test_follow_up_is_one_additional_turn_not_an_independent_vote(self):
        note = self.h.post(self.p, "question from forum")
        k, spawn = self.start(dict(JOB, follow_up=note["id"]))
        self.assertNotIn(note["body"], spawn["message"])
        self.assertEqual(usage(self.h.get(self.p))["calls"], 2)
        first = self.raw(k)
        q = self.step(k, "follow", agent_id=AGENT, first=first)
        self.assertIn(note["body"], q["message"])
        self.assertFalse(q["interrupt"])
        self.assertEqual(q["target"], AGENT)
        with self.assertRaises(ValueError):
            self.step(k, "follow", agent_id=AGENT, first=first)
        self.step(k, "sent", agent_id=AGENT, submission_id="native-receipt")
        self.assertEqual(self.finish(k, self.raw(k, dict(OK, summary="new")))["status"], "complete")
        report = self.task(k)
        self.assertEqual(report["answer"]["summary"], "new")
        self.assertEqual(self.h.load(report["continuation"]["first"]).decode(), first)
        self.h.post(self.p, "new", task=k["task"])
        (self.h.path / "blobs" / report["continuation"]["first"]).write_bytes(b"broken")
        with self.assertRaises(ValueError):
            receipts.dependencies(self.h, self.h.get(self.p), tasks=[k["task"]])

    def test_follow_up_no_additional_inputs_or_unbudgeted_turns(self):
        sid = self.source()
        m = self.h.post(self.p, "read another file", sources=[sid])["id"]
        with self.assertRaisesRegex(ValueError, "材料"):
            dispatch.run(self.h, self.p, dict(JOB, follow_up=m))
        self.p = self.project(max_calls=1)
        m = self.h.post(self.p, "question")["id"]
        with self.assertRaisesRegex(ValueError, "调用预算"):
            dispatch.run(self.h, self.p, dict(JOB, follow_up=m))
        self.assertEqual(self.h.get(self.p)["tasks"], {})

    def test_previous_turn_cannot_be_replayed_as_final(self):
        m = self.h.post(self.p, "question")["id"]
        k, _ = self.start(dict(JOB, follow_up=m))
        raw = self.raw(k)
        self.step(k, "follow", agent_id=AGENT, first=raw)
        self.step(k, "sent", agent_id=AGENT, submission_id="x")
        self.assertEqual(self.finish(k, raw)["status"], "failed")

    @unittest.skipUnless(shutil.which("node"), "Node only needed to emulate the Desktop host in CI")
    def test_desktop_driver(self):
        result = subprocess.run(
            ["node", str(ROOT / "tests" / "desktop_host.cjs"), str(ROOT), str(self.h.path)],
            cwd=self.root,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=75,
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("native checks passed", result.stdout)
        self.cli.assert_not_called()
