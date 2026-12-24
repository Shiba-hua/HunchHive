"""Exercise a shared commission with temporary identities. No model calls."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from hunchhive import community, desktop, dispatch, forum, presentation, receipts, screening
from hunchhive.engine import Hive, usage
from hunchhive.store import dumps


class CommunityTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, CODEX_THREAD_ID="controller"))
        self.enterContext(patch("hunchhive.runtime.call", side_effect=AssertionError("no real model")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.s = Hive(self.root / "ledger", create=True)
        self.pid = self.s.new(
            "shared question",
            dict(max_workers=12, max_calls=30, max_minutes=10),
            dict(gpus=0, hours=1),
            opening=dict(title="common goal", idea="open to debate", deliverable="evidence", human=True),
        )["id"]
        self.sid = self.s.source(
            self.pid,
            dict(
                name="test data",
                kind="record",
                uri="urn:sample",
                license="fixture",
                version="1",
                access="public",
                verification="fixture",
                status="active",
            ),
            b"original text",
        )["id"]
        self.a, self.b, self.c = [self.start(i) for i in range(3)]

    def project(self):
        return self.s.get(self.pid)

    def start(self, i, job=None):
        key = desktop.reserve(self.s, self.pid, job or dict(sources=[self.sid]))
        args = desktop.handle(self.s, self.pid, "launch", {"ticket": key})["spawn"]
        auth = community._PATTERN.search(args["message"])
        agent = f"thread{i}"
        desktop.handle(
            self.s, self.pid, "attach", dict(ticket=key, spawned=dict(agent_id=agent, nickname="Same"))
        )
        return dict(key=key, agent=agent, auth=auth[0] if auth else None, task=key["task"], args=args)

    def finish(self, a, summary="done", posts=None):
        t = self.project()["tasks"][a["task"]]
        raw = dumps(
            dict(
                ticket=t["nonce"],
                tools_used=["exec_command"],
                answer=dict(summary=summary, next="keep", posts=posts or []),
            )
        )
        return desktop.handle(
            self.s,
            self.pid,
            "settle",
            dict(ticket=a["key"], agent_id=a["agent"], closed=dict(previous_status=dict(completed=raw))),
        )

    def member(self, a, op, data=None):
        with patch.dict(os.environ, CODEX_THREAD_ID=a["agent"]):
            return community.run(self.s, self.pid, a["auth"], op, data)

    def test_live_thread_read_reply_and_durable_record(self):
        self.assertEqual(self.member(self.a, "who")["me"], "T0001")
        self.assertEqual(self.member(self.a, "topics")[0]["id"], "M001")
        self.assertIn("open to debate", self.member(self.a, "read", "M001")["topic"]["body"])
        for x in (self.a, self.b, self.c):
            self.assertFalse(x["args"]["fork_context"])
            self.assertIn("shared question", x["args"]["message"])
        post = self.member(self.b, "post", dict(body="A measurement", title="Question"))
        self.assertEqual(self.member(self.a, "read", post["id"])["topic"]["alias"], "Same-002@inherit")
        r = self.member(self.a, "post", dict(reply=post["id"], body="A reply"))
        self.assertEqual(self.member(self.c, "read", r["id"])["comments"][0]["body"], "A reply")
        self.assertEqual(usage(self.project())["active"], 3)
        self.assertEqual(self.finish(self.b)["status"], "complete")
        self.assertEqual(self.finish(self.a)["status"], "complete")
        with self.assertRaises(ValueError):
            self.member(self.a, "topics")
        receipts.dependencies(self.s, self.project(), messages=[r["id"]])
        self.assertEqual(self.member(self.c, "read", r["id"])["topic"]["related"], "M001")
        self.assertEqual(self.s.verify()["integrity"], "ok")
        self.assertIn("A measurement", desktop.preview(self.s, self.pid, {})["prompt"])

    def test_unrelated_readers_and_exports_have_no_mail(self):
        marker = "private sample 123456789"
        mail = self.member(self.b, "send", dict(to="T0001", body=marker))
        self.assertEqual(self.member(self.a, "inbox")[0]["body"], marker)
        self.assertEqual(self.member(self.c, "inbox"), [])
        self.assertEqual(community.host(self.s, self.pid), [])
        for obj in [
            self.project(),
            presentation.snapshot(self.s),
            desktop.preview(self.s, self.pid, {}),
            self.member(self.c, "read", "M001"),
            self.member(self.c, "topics"),
        ]:
            self.assertNotIn(marker, dumps(obj))
            self.assertNotIn(self.a["auth"], dumps(obj))
        for mode in ("catalog", "workbench", "notes"):
            d = self.root / mode
            presentation.export(self.s, self.pid, d, mode)
            self.assertTrue(all(marker.encode() not in f.read_bytes() for f in d.rglob("*") if f.is_file()))
        with self.assertRaises(ValueError):
            self.member(self.c, "reply", dict(mail=mail["mail"], decision="accept", body="test"))
        with self.assertRaises(ValueError):
            self.member(self.a, "post", dict(title=marker, body="test"))
        with self.assertRaises(ValueError):
            self.s.source(
                self.pid,
                dict(
                    name="test",
                    kind="record",
                    uri="urn:another",
                    license="fixture",
                    version="1",
                    access="public",
                    verification="fixture",
                    status="active",
                ),
                marker.encode(),
            )
        self.assertEqual(self.finish(self.a, summary=marker)["status"], "failed")
        self.assertNotIn(marker, dumps(self.project()))

    def test_live_public_attachments_and_invalidation(self):
        def material(label, access):
            return self.s.source(
                self.pid,
                dict(
                    name=label,
                    kind="record",
                    uri="urn:" + label,
                    license="fixture",
                    version="1",
                    access=access,
                    verification="fixture",
                    status="active",
                ),
                ("raw " + label).encode(),
            )["id"]

        new = material("additional", "public")
        restricted = material("extra", "authorized")
        with self.assertRaises(ValueError):
            self.member(self.a, "source", new)
        with self.assertRaises(ValueError):
            desktop.reserve(self.s, self.pid, [dict(sources=[new]), dict(sources=[self.sid])])
        with self.assertRaises(ValueError):
            desktop.reserve(self.s, self.pid, dict(sources=[restricted]))
        m = self.s.post(self.pid, body="additional data", title="shared", sources=[new])
        self.s.post(self.pid, body="restricted data", title="restricted", sources=[restricted])
        self.assertEqual(self.member(self.a, "source", new)["text"], "raw additional")
        self.assertIn("additional data", dumps(self.member(self.b, "read", m["id"])))
        self.assertNotIn("restricted", dumps(self.member(self.b, "topics")))
        with self.assertRaises(ValueError):
            self.member(self.c, "source", restricted)
        trial = self.member(self.a, "submit", dict(title="new inputs", body=new))
        self.assertIn(new, forum.root(self.project(), trial["id"])["sources"])
        self.assertEqual(self.finish(self.b)["status"], "complete")
        self.s.invalidate(self.pid, new, "withdrawn", "test")
        self.assertFalse(forum.root(self.project(), trial["id"])["valid"])
        self.assertFalse(self.project()["tasks"][self.b["task"]]["valid"])
        self.assertTrue(self.member(self.c, "topics"))

    def test_mail_cannot_cancel_a_valid_settlement_or_prior_public_observation(self):
        observation = "the result previously published in public"
        prior = self.member(self.b, "post", dict(title="Already public", body=observation))
        self.member(self.b, "send", dict(to=self.a["task"], body=observation))
        self.member(self.b, "send", dict(to=self.a["task"], body="ok"))
        self.assertEqual(len(self.member(self.a, "inbox")), 2)
        self.member(self.a, "read", prior["id"])
        self.member(self.a, "submit", dict(title="Repeat analysis", body=observation))
        for person, mail in (
            (self.a, "ok"),
            (self.b, "complete"),
            (self.c, "unchanged summary with no private material"),
        ):
            sender = self.c if person != self.c else None
            if sender:
                self.member(sender, "send", dict(to=person["task"], body=mail))
            else:
                community.host(self.s, self.pid, person["task"], mail)
            before = len(self.project()["messages"])
            result = self.finish(
                person,
                observation if person == self.a else "unchanged summary with no private material",
                [dict(title="independent thought", body="test")],
            )
            self.assertEqual(result["status"], "complete")
            self.assertEqual(len(self.project()["messages"]), before + 1)
        self.assertEqual(self.s.verify()["integrity"], "ok")

    def test_recipient_content_only_and_not_reply_routing(self):
        self.member(self.b, "send", dict(to=self.a["task"], body="M001"))
        self.member(self.a, "inbox")
        self.member(self.a, "post", dict(reply="M001", body="ordinary comment"))
        secret = "A distinctive private instruction"
        self.member(self.b, "send", dict(to=self.a["task"], body=secret))
        self.member(self.a, "inbox")
        with self.assertRaisesRegex(ValueError, "私信"):
            self.member(self.a, "post", dict(reply="M001", body="I quote " + secret))
        self.assertEqual(self.finish(self.a, summary=secret)["status"], "failed")
        self.assertNotIn(secret, dumps(presentation.snapshot(self.s)))

    def test_citation_of_shared_view_survives_a_later_private_quote(self):
        quote = "两次采样的方向相反，原始标记分别为升和降。"
        confidential = "此句只存在于没有下发的原始记录中。"
        source = self.s.source(
            self.pid,
            dict(
                name="共享记录",
                uri="urn:record:group",
                version="1",
                kind="record",
                license="fixture",
                verification="fixture",
                access="public",
                status="active",
                transformation="去除无关文本",
            ),
            (quote + confidential).encode(),
            view=("第一行\n" + quote).encode(),
        )["id"]
        for n, mode in enumerate(("none", "short", "unread", "received", "decline"), 10):
            actor = self.start(n, dict(sources=[source]))
            self.assertIn(quote, actor["args"]["message"])
            if mode == "decline":
                item = community.host(self.s, self.pid, actor["task"], quote)
                self.assertTrue(self.member(actor, "inbox"))
                self.member(actor, "reply", dict(mail=item["mail"], decision="decline", body="继续自己的工作"))
            elif mode != "none":
                self.member(self.b, "send", dict(to=actor["task"], body="ok" if mode == "short" else quote))
                if mode != "unread":
                    self.member(actor, "inbox")
            self.assertIn(quote, self.member(actor, "source", source)["text"])
            before = len(self.project()["messages"])
            text = f"{source} 第一行「{quote}」是需要检查的观察。"
            entry = self.member(actor, "submit", dict(title="核实原件", body=text))
            screening.screen(self.s, self.pid, entry["id"], dict(decision="hold", reason="复算 " + quote))
            result = self.finish(actor, summary=text, posts=[dict(title="补充问题", body=text)])
            self.assertEqual((result["status"], len(self.project()["messages"]) - before), ("complete", 2))
        actor = self.start(16, dict(sources=[source]))
        for value in (confidential, quote + "只有私信才能看到的内容。"):
            self.member(self.b, "send", dict(to=actor["task"], body=value))
            self.member(actor, "inbox")
            with self.assertRaisesRegex(ValueError, "私信"):
                self.member(actor, "post", dict(title="不应发布", body="转述 " + value))
        self.assertNotIn(confidential, dumps(presentation.snapshot(self.s)))
        self.assertTrue(self.s.verify())

    def test_private_material_never_acquires_public_provenance_by_late_registration(self):
        quote = "A distinct private note that never existed in an authorized public view."
        self.member(self.b, "send", dict(to=self.a["task"], body=quote))
        self.member(self.a, "inbox")
        with self.assertRaisesRegex(ValueError, "私信"):
            self.s.source(
                self.pid,
                dict(
                    name="late",
                    uri="urn:late",
                    kind="record",
                    version="1",
                    license="fixture",
                    verification="fixture",
                    access="public",
                    status="active",
                ),
                quote.encode(),
            )
        with self.assertRaisesRegex(ValueError, "私信"):
            self.member(self.a, "post", dict(title="not public", body=quote))
        self.assertEqual(self.finish(self.a, summary=quote)["status"], "failed")

    def test_registration_only_uses_conversations_of_the_current_project(self):
        quote = "a previously shared public figure"
        self.s.post(self.pid, quote, title="Initial data")
        self.member(self.a, "send", dict(to=self.b["task"], body=quote))
        private = "a separate unpublished personal note"
        self.member(self.a, "send", dict(to=self.b["task"], body=private))
        self.member(self.b, "inbox")
        other = self.s.new(
            "New work",
            dict(max_workers=2, max_calls=4, max_minutes=2),
            {},
            opening=dict(title="fresh", deliverable="findings"),
        )["id"]
        for pid in (self.pid, other):
            result = self.s.source(
                pid,
                dict(
                    name="article",
                    uri="urn:source:article",
                    kind="record",
                    version="1",
                    license="fixture",
                    verification="fixture",
                    access="public",
                    status="active",
                ),
                ("report: " + quote).encode(),
            )
            self.assertEqual(result["status"], "active")
        self.assertNotIn(private, dumps(self.s.get(other)))
        self.assertEqual(self.s.verify()["integrity"], "ok")

    def test_unpublished_or_revoked_material_cannot_authorize_a_private_quote(self):
        phrase = "An authorized local note, unavailable to ordinary members."

        def register(access, value):
            return self.s.source(
                self.pid,
                dict(
                    name="material",
                    uri="urn:data:" + access,
                    kind="record",
                    version="1",
                    license="fixture",
                    verification="fixture",
                    access=access,
                    status="active",
                ),
                value.encode(),
            )["id"]

        first = register("local", phrase)
        other = register("public", phrase.replace("local", "independent"))
        data = self.project()
        from hunchhive.store import now

        stamp = now()
        self.assertFalse(community.prior_public(self.s, data, stamp, phrase, [first]))
        quote = phrase.replace("local", "independent")
        self.assertTrue(community.prior_public(self.s, data, stamp, quote, [other]))
        self.s.invalidate(self.pid, other, "withdrawn", "test")
        self.assertFalse(community.prior_public(self.s, self.project(), stamp, quote, [other]))

    def test_verbatim_public_table_does_not_revoke_earlier_material_or_break_succession(self):
        for x in (self.a, self.b, self.c):
            self.assertEqual(self.finish(x)["status"], "complete")
        other = self.s.new(
            "Other",
            dict(max_workers=3, max_calls=8, max_minutes=4),
            {},
            opening=dict(title="Other", deliverable="test"),
        )["id"]
        for count, mode in enumerate(["prefix", "verbatim", "host", "other", "unmasked"]):
            tab = f"ID observed predicted\nR1 1 {count}\nR2 0 1\n"
            sid = self.s.source(
                self.pid,
                dict(
                    name=mode,
                    kind="raw",
                    uri="urn:table:" + mode,
                    version="1",
                    license="fixture",
                    verification="fixture",
                    access="public",
                    status="active",
                    transformation="index",
                ),
                ("raw for " + mode).encode(),
                view=tab.encode(),
                masked=mode != "unmasked",
            )["id"]
            first, second = [self.start(200 + count * 2 + j, dict(sources=[sid])) for j in range(2)]
            msg = (sid + "\n" if mode == "prefix" else "") + tab.strip()
            if mode == "other":
                self.s.post(other, body=msg, title="a quote")
            elif mode == "host":
                self.s.post(self.pid, body=msg, title=sid, sources=[sid])
            else:
                self.member(first, "post", dict(title=sid, body=msg))
            self.assertTrue(self.member(second, "read", "M001"))
            self.assertEqual(self.member(second, "source", sid)["text"], tab.strip())
            self.assertTrue(self.member(second, "submit", dict(title="Observation", body=sid + " compare")))
            self.assertEqual(self.finish(first, summary=tab.strip())["status"], "complete")
            self.assertEqual(self.finish(second)["status"], "complete")
            self.s.pause(self.pid)
            self.s.resume(self.pid)
            for job in (dict(sources=[sid]), {}):
                self.assertTrue(desktop.preview(self.s, self.pid, job)["prompt"])
            if mode != "unmasked":
                preview = desktop.preview(self.s, self.pid, dict(role="observer", sources=[sid]))
                self.assertEqual(json.loads(preview["prompt"].rsplit("\n\n", 1)[1])["material"], tab.strip())
        self.assertEqual(self.s.verify()["integrity"], "ok")

    def test_late_public_document_can_still_be_cited_after_private_discussion(self):
        m = self.member(self.a, "submit", dict(title="Check", body="S001 first observation"))
        self.assertEqual(self.finish(self.a)["status"], "complete")
        quote = "independently public measurement outside original packet"
        sid = self.s.source(
            self.pid,
            dict(
                name="additional",
                uri="urn:additional",
                kind="record",
                version="1",
                license="fixture",
                access="public",
                verification="fixture",
                status="active",
            ),
            ("Appendix A: " + quote).encode(),
        )["id"]
        self.s.post(self.pid, title="supplement", body="a new reference", sources=[sid])
        self.assertIn(quote, self.member(self.b, "source", sid)["text"])
        self.member(self.b, "send", dict(to="host", body=quote))
        self.assertTrue(community.host(self.s, self.pid))
        self.assertEqual(self.finish(self.b)["status"], "complete")
        res = screening.screen(
            self.s, self.pid, m["id"], dict(decision="hold", reason=sid + " Appendix A: " + quote)
        )
        self.assertEqual(res["decision"], "hold")
        self.s.invalidate(self.pid, sid, "withdrawn", "source withdrawn")
        with self.assertRaisesRegex(ValueError, "私信"):
            screening.screen(self.s, self.pid, m["id"], dict(decision="hold", reason=sid + " " + quote))

    def test_mail_identifier_in_summary_is_private_on_readonly_board(self):
        m=community.host(self.s,self.pid,self.a["task"],"Please consider another avenue")
        self.assertTrue(self.member(self.a,"inbox"))
        self.assertEqual(self.finish(self.a,summary="信件已处理 "+m["mail"])["status"],"complete")
        record=dumps(presentation.snapshot(self.s))
        self.assertIn("私信编号已隐去",record)
        self.assertNotIn(m["mail"],record)
        self.assertIn(m["mail"],self.project()["tasks"][self.a["task"]]["summary"])

    def test_reject_invitation_keep_sources_post_and_submit(self):
        m = community.host(self.s, self.pid, self.a["task"], "Please pursue a different direction")
        self.member(self.a, "reply", dict(mail=m["mail"], decision="decline", body="I will continue my line"))
        self.assertEqual(community.host(self.s, self.pid)[0]["kind"], "decline")
        self.assertEqual(self.member(self.a, "source", self.sid)["text"], "original text")
        self.assertTrue(self.member(self.a, "post", dict(body="contrary", reply="M001")))
        topic = self.member(self.a, "submit", dict(title="A different approach", body="new data S001"))
        self.assertTrue(self.member(self.c, "read", topic["id"])["topic"]["submission"])
        self.assertEqual(self.finish(self.a)["status"], "complete")
        screening.screen(self.s, self.pid, topic["id"], dict(decision="hold", reason="more data needed"))
        self.assertEqual(forum.browse(self.project(), topic["id"])["topic"]["screening"]["decision"], "hold")
        self.assertFalse(self.project()["leads"])

    def test_no_identity_swap_no_preassigned_researchers(self):
        with patch.dict(os.environ, CODEX_THREAD_ID=self.b["agent"]):
            with self.assertRaises(ValueError):
                community.run(self.s, self.pid, self.a["auth"], "who", None)
            with self.assertRaises(ValueError):
                community.host(self.s, self.pid)
            with self.assertRaises(ValueError):
                community.operator_access(self.s)
        for job in (
            dict(focus="push my idea"),
            dict(role="captain"),
            dict(role="tool-builder"),
            dict(messages=[]),
            dict(follow_up="M001"),
            dict(lead="HH-001"),
            dict(parents=["T0001"]),
        ):
            with self.assertRaises(ValueError):
                desktop.reserve(self.s, self.pid, job)
        with self.assertRaises(ValueError):
            self.member(self.a, "post", dict(body="spoof", author="T0002", title="spoof"))
        with self.assertRaises(ValueError):
            self.member(self.a, "post", dict(body=self.a["auth"], title="private key"))
        with self.assertRaises(ValueError):
            self.member(self.a, "send", dict(body="not present", to="T9999"))

    def test_no_blind_member_access_and_no_context_reuse(self):
        lead = self.s.propose(
            self.pid,
            dict(
                title="claim",
                claim="claim",
                test="one",
                options=None,
                evidence=[dict(source=self.sid, text="test", locator="row")],
            ),
        )["id"]
        review = self.start(9, dict(role="peer-reviewer", lead=lead, version=1))
        self.assertIsNone(review["auth"])
        with self.assertRaises(ValueError):
            self.member(dict(self.a, agent=review["agent"]), "read", "M001")
        with self.assertRaises(ValueError):
            self.s.decide(self.pid, lead, 1, "reject", "agent only")
        self.assertEqual(self.s.decide(self.pid, lead, 1, "reject", "person", human=True)["status"], "reject")

    def test_stopped_expired_and_retracted_inputs(self):
        entry = self.member(self.a, "post", dict(title="Test", body="withdrawing contents"))
        with patch.object(desktop, "_time", return_value=0):
            with self.assertRaises(ValueError):
                self.member(self.a, "inbox")
        self.s.invalidate(self.pid, self.sid, "withdrawn", "test")
        with self.assertRaises(ValueError):
            self.member(self.a, "post", dict(title="stop", body="invalid"))
        self.assertFalse(forum.browse(self.project(), entry["id"])["topic"]["valid"])
        self.s.pause(self.pid)
        self.assertEqual(len(dispatch.recover(self.s, self.pid)["pending"]), 3)
        for a in (self.a, self.b, self.c):
            self.assertEqual(self.finish(a)["status"], "cancelled")
        self.assertFalse(usage(self.project())["active"])
        community.handover(self.s, self.pid, "a-new-host")
        self.s.resume(self.pid)
        with self.assertRaises(ValueError):
            community.host(self.s, self.pid)
        with patch.dict(os.environ, CODEX_THREAD_ID="a-new-host"):
            self.assertEqual(community.host(self.s, self.pid), [])

    def test_native_namesakes_and_concurrent_comments(self):
        with patch.dict(os.environ, CODEX_THREAD_ID=self.a["agent"]):

            def action(i):
                return community.run(
                    self.s, self.pid, self.a["auth"], "post", {"reply": "M001", "body": f"entry {i}"}
                )

            with ThreadPoolExecutor(max_workers=5) as pool:
                replies = list(pool.map(action, range(8)))
        self.assertEqual(len(set(m["id"] for m in replies)), 8)
        self.assertEqual(len(self.member(self.b, "read", "M001")["comments"]), 8)

    def test_corruption_of_live_post_is_detected(self):
        entry = self.member(self.a, "post", dict(title="Test", body="contents"))
        row = forum.root(self.project(), entry["id"])
        (self.s.path / "blobs" / row["live_receipt"]).write_bytes(b"loss")
        with self.assertRaises(ValueError):
            self.member(self.b, "read", entry["id"])
        with self.assertRaises(ValueError):
            desktop.preview(self.s, self.pid, {})
