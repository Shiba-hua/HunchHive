"""Team forum, open-ended identities and attribution. No real agents or external services."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from hunchhive import desktop, dispatch, forum, presentation, receipts
from hunchhive.engine import Hive
from hunchhive.store import dumps


class TeamTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.h = Hive(root / "ledger", create=True)
        self.p = self.h.new("A common task", dict(max_calls=25, max_workers=5, max_minutes=20), {})
        self.p = self.p["id"]
        self.no_cli = self.enterContext(patch("hunchhive.runtime.call", side_effect=AssertionError()))
        self.post = {"title": "Which estimate agrees?", "body": "source reading", "category": "复算"}
        self.reply = {"reply": "M001", "kind": "质疑", "body": "alternative interpretation"}

    def member(self, name, posts, **job):
        key = dispatch.run(self.h, self.p, job)
        work = desktop.handle(self.h, self.p, "launch", {"ticket": key})
        self.packet = work["spawn"]
        tid = key["task"]
        agent = "a-" + tid
        desktop.handle(self.h, self.p, "attach", dict(ticket=key, spawned=dict(agent_id=agent,nickname=name)))
        registered = self.h.get(self.p)["tasks"][tid]
        answer = dict(summary="result", specialty="independent work", next="recheck", posts=posts)
        raw = dumps(dict(ticket=registered["nonce"], tools_used=[], answer=answer))
        return desktop.handle(
            self.h,
            self.p,
            "settle",
            dict(ticket=key, agent_id=agent, closed=dict(previous_status=dict(completed=raw))),
        )

    def test_same_task_free_names_new_models_and_unchanged_original(self):
        first = self.member("雪豹", [self.post], model="gpt-6.3-astra", effort="ultra")
        self.assertEqual(first["alias"], "雪豹@gpt-6.3-astra")
        self.assertEqual(first["posts"][0]["id"], "M001")
        self.assertIn("gpt-6.3-astra", self.packet["message"])
        second = self.member("雪豹", [self.reply], model="gpt-6-luna")
        self.assertEqual(second["alias"], "雪豹-002@gpt-6-luna")
        self.assertIn("雪豹@gpt-6.3-astra", self.packet["message"])
        self.assertEqual(self.h.get(self.p)["tasks"]["T0001"]["alias"], "雪豹-001@gpt-6.3-astra")
        self.assertIn("source reading", self.packet["message"])
        third = self.member("Cedar 🌱", [dict(self.reply, reply="M002"), dict(self.reply, body="sibling")])
        self.assertEqual(third["alias"], "Cedar 🌱@inherit")
        self.assertNotIn("model", self.packet)
        p = self.h.get(self.p)
        self.assertEqual([v["role"] for v in p["tasks"].values()], ["researcher"] * 3)
        self.assertEqual(forum.browse(p)[0]["replies"], 3)
        discussion = forum.browse(p, "M003")
        self.assertEqual(discussion["topic"]["id"], "M001")
        self.assertEqual([r["reply"] for r in discussion["comments"]], ["M001", "M002", "M001"])
        preview = desktop.preview(self.h, self.p, {})["prompt"]
        for x in ("sibling", "雪豹-002@gpt-6-luna", "A common task", "Cedar 🌱@inherit"):
            self.assertIn(x, preview)
        self.assertNotIn("sibling", desktop.preview(self.h, self.p, {"messages": []})["prompt"])
        receipts.dependencies(self.h, p, messages=["M003", "M004"])
        self.assertEqual(self.h.verify()["integrity"], "ok")
        self.assertNotIn("token", str(discussion))
        self.no_cli.assert_not_called()

    def test_automatic_author_cannot_pose_as_another_model_or_post_a_command(self):
        for name in ("", "claimed@gpt-6.3-astra", "Ａ＠Ｂ", "override\nname"):
            r=self.member(name, [])
            self.assertEqual(r["alias"], r["id"]+"@inherit")
        for bad in (
            dict(self.post, human=True),
            dict(self.post, author="researcher"),
            dict(self.post, command="open"),
            dict(self.post, reply="M001"),
            dict(self.reply, reply="M999"),
        ):
            self.assertEqual(self.member("Name", [self.post, bad])["status"], "failed")
        self.assertFalse(self.h.get(self.p)["messages"])

    def test_no_forced_post_no_prescribed_name_or_voting_power(self):
        r = self.member("I prefer to listen", [])
        self.assertEqual(r["status"], "complete")
        self.assertEqual(r["posts"], [])
        self.assertEqual(forum.browse(self.h.get(self.p)), [])
        self.assertNotIn("redteam", self.packet["message"])
        self.assertNotIn("gpt-6.3-astra", self.packet["message"])
        self.assertIn("没有预先分配的岗位", self.packet["message"])
        with self.assertRaises(ValueError):
            self.h.post(self.p, "I am not their summary", task=r["id"])
        self.assertEqual(self.h.post(self.p, task=r["id"])["body"], "result")
        self.assertEqual(self.h.get(self.p)["leads"], {})

    def test_close_reopen_and_comment_history_not_acceptance(self):
        m = self.h.post(self.p, "original", title="Question", category="复算")
        n = self.h.post(self.p, "nested", reply=m["id"], kind="反馈")
        with self.assertRaises(ValueError):
            forum.change(self.h, self.p, n["id"], "close", "invalid")
        forum.change(self.h, self.p, m["id"], "close", "resolved", human=True)
        with self.assertRaises(ValueError):
            self.h.post(self.p, "reply", reply=n["id"])
        with self.assertRaises(ValueError):
            forum.change(self.h, self.p, m["id"], "reopen", "no")
        self.assertNotIn("nested", desktop.preview(self.h, self.p, {})["prompt"])
        forum.change(self.h, self.p, m["id"], "reopen", "new evidence", human=True)
        post = self.h.post(self.p, "update", reply=n["id"])
        self.assertEqual(post["thread"], m["id"])
        d = forum.browse(self.h.get(self.p), m["id"])
        self.assertEqual([a["state"] for a in d["topic"]["changes"]], ["closed", "open"])
        self.assertIn("nested", desktop.preview(self.h, self.p, {})["prompt"])
        self.assertEqual(self.h.get(self.p)["leads"], {})

    def test_private_material_and_blind_observer_do_not_leak(self):
        for access in ("local", "authorized", "public"):
            sid = self.h.source(
                self.p,
                dict(
                    name=access,
                    uri="urn:source:" + access,
                    kind="raw",
                    access=access,
                    license="fixture",
                    verification="test",
                    status="active",
                    version="v1",
                    transformation="mask",
                ),
                ("CONTROL-" + access).encode(),
                view=("row-" + access).encode(),
                masked=True,
            )["id"]
            self.h.post(self.p, access + "-discussion", sources=[sid])
        text = desktop.preview(self.h, self.p, {})["prompt"]
        self.assertIn("public-discussion", text)
        for fragment in ("local-discussion", "authorized-discussion", "row-public", "CONTROL"):
            self.assertNotIn(fragment, text)
        blind = desktop.preview(self.h, self.p, dict(role="observer", sources=[sid]))["prompt"]
        self.assertIn("row-public", blind)
        self.assertNotIn("discussion", blind)
        self.assertNotIn("A common task", blind)
        self.assertNotIn("requested_model", blind)
        with self.assertRaises(ValueError):
            desktop.preview(self.h, self.p, dict(messages=["M001"]))
        with self.assertRaises(ValueError):
            desktop.preview(self.h, self.p, dict(tools="web", messages=["M002"]))
        self.h.invalidate(self.p, sid, "retracted", "test")
        self.assertNotIn("public-discussion", dumps(forum.browse(self.h.get(self.p), "M003")))
        self.assertNotIn("public-discussion", dumps(presentation.snapshot(self.h)))

    def test_legacy_flat_messages_keep_addresses_without_mutation(self):
        p = dict(
            leads={},
            tasks={},
            messages=[
                dict(id="M001", author="Codex", body="旧主帖。正文", reply=None, at="0", valid=True),
                dict(id="M002", author="Codex", body="评论", reply="M001", at="1", valid=True),
                dict(id="M003", author="Codex", body="追问", reply="M002", at="2", valid=True),
            ],
        )
        old = dumps(p)
        self.assertEqual(forum.browse(p, "M003")["topic"]["title"], "旧主帖。")
        self.assertEqual(forum.browse(p)[0]["replies"], 2)
        self.assertEqual(dumps(p), old)
