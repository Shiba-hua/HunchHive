"""Local ledger fixtures only. Desktop handoffs are data, no agent is started."""
from copy import deepcopy
import json
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from hunchhive import community, desktop, evidence, presentation, receipts, screening, selection
from hunchhive.engine import Hive
from hunchhive.store import dumps


class ScreeningTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, CODEX_THREAD_ID="fixture-host"))
        self.enterContext(patch("hunchhive.runtime.call", side_effect=AssertionError("no model")))
        self.store = Hive(self.enterContext(TemporaryDirectory()), create=True)
        self.budget = dict(max_workers=12, max_calls=32, max_minutes=10)
        self.pid = self.store.new(
            "检验两组差异", self.budget, dict(hours=2), opening=dict(title="共同委托", deliverable="原始依据")
        )["id"]
        for n, kind in enumerate(("record", "paper", "record"), 1):
            self.store.source(
                self.pid,
                dict(
                    name=kind,
                    kind=kind,
                    uri=f"https://example.invalid/{n}",
                    license="fixture",
                    version="v1",
                    access="public",
                    status="active",
                    verification="fixture",
                ),
                f"fixture contents {n}".encode(),
            )
        self.ticket, self.member, request = self.handoff(dict(sources=["S001", "S003"]), "雪豹")
        self.key = community._PATTERN.search(request["message"])[0]
        self.mid = self.submit("参见 S001 首段，两组的观察方向相反，需追加样本。")
        self.observation = "两组的观察方向相反。"
        self.spec = dict(
            title="条件差异",
            claim="两组现象一定可以推广。",
            test="另取样本核对。",
            options=None,
            evidence=[dict(source="S001", locator="首段", text=self.observation)],
        )
        self.lid = self.store.propose(self.pid, self.spec)["id"]
        self.neutral = dict(
            claim="在本次样本中，两组结果可能不同。",
            evidence=[self.observation],
            rationale="去除确定性判断。",
            narrowing="只观察过本次样本，不外推。",
        )

    def project(self):
        return self.store.get(self.pid)

    def handoff(self, job, name):
        ticket = desktop.reserve(self.store, self.pid, job)
        request = desktop.handle(self.store, self.pid, "launch", dict(ticket=ticket))["spawn"]
        agent = "fixture-" + ticket["task"]
        desktop.handle(
            self.store, self.pid, "attach", dict(ticket=ticket, spawned=dict(agent_id=agent, nickname=name))
        )
        return ticket, agent, request

    def submit(self, body):
        with patch.dict(os.environ, CODEX_THREAD_ID=self.member):
            return community.run(
                self.store, self.pid, self.key, "submit", dict(title="一个观察", body=body, related="M001")
            )["id"]

    def screen(self, decision="advance", mid=None, reason="回到原始记录核对范围。", **kwargs):
        if decision == "advance":
            kwargs.setdefault("lead", self.lid)
            kwargs.setdefault("version", 1)
        return screening.screen(
            self.store, self.pid, mid or self.mid, dict(decision=decision, reason=reason, **kwargs)
        )

    def freeze(self, version=1, **changes):
        return screening.neutralize(self.store, self.pid, self.lid, version, dict(self.neutral, **changes))

    def check(self, p=None):
        p = p or self.project()
        screening.check_candidate(p, p["leads"][self.lid])

    def mail(self, body, sender="host", recipient=None):
        with self.store.transaction() as db:
            p = self.store.read(db, self.pid)
            community._mail(self.store, db, p, sender, recipient or self.ticket["task"], body, "message")

    def review(self, role="mock-grader", *, version=1, verdict="support", **job):
        ticket, agent, request = self.handoff(dict(role=role, lead=self.lid, version=version, **job), "雪豹")
        task = self.project()["tasks"][ticket["task"]]
        answer = dict(summary="评议内容不要带入下一轮", verdict=verdict)
        if role == "mock-grader":
            answer.update(scientific=4, technical=3, probability=0.4)
        elif role == "librarian":
            answer.update(novelty="variant", citations=[dict(source="S002", locator="相关工作")])
        elif role == "auditor":
            answer.update(checks=dict.fromkeys(evidence.CHECKS, True))
            if (self.project()["leads"][self.lid].get("card") or {}).get("confidence"):
                self.assertIn("可信程度", request["message"])
                answer["checks"]["confidence"] = True
        raw = dumps(dict(ticket=task["nonce"], tools_used=[], answer=answer))
        result = desktop.handle(
            self.store,
            self.pid,
            "settle",
            dict(ticket=ticket, agent_id=agent, closed=dict(previous_status=dict(completed=raw))),
        )
        self.assertEqual(result["status"], "complete", result)
        return result["id"], request

    def test_coordinator_only_and_legacy_compatibility(self):
        before = self.project()
        for thread in ("", self.member, "other"):
            with patch.dict(os.environ, CODEX_THREAD_ID=thread), self.assertRaises(ValueError):
                self.screen()
        self.assertEqual(self.project(), before)
        self.screen()
        with patch.dict(os.environ, CODEX_THREAD_ID=self.member), self.assertRaisesRegex(ValueError, "协调会话"):
            self.freeze()
        with self.store.transaction() as db:
            p = self.store.read(db, self.pid)
            p["community"]["coordinator"] = ""
            self.store.save(db, p, "fixture", "missing coordinator")
        with patch.dict(os.environ, CODEX_THREAD_ID=""), self.assertRaisesRegex(ValueError, "协调会话"):
            self.screen("hold")
        pid = self.store.new("旧委托", self.budget, {})["id"]
        screening.check_candidate(self.store.get(pid), {})
        with self.assertRaisesRegex(ValueError, "协调会话"):
            screening.screen(self.store, pid, "M001", dict(decision="hold", reason="待核"))

    def test_only_authentic_submissions_and_current_evidence_can_advance(self):
        comment = self.store.post(self.pid, "讨论意见", reply=self.mid)["id"]
        note = self.store.post(self.pid, "普通主题")["id"]
        unrelated = self.store.propose(
            self.pid,
            dict(
                self.spec,
                supporting_sources=["S001"],
                evidence=[dict(source="S003", locator="表", text="另一项观察")],
            ),
        )["id"]
        before = self.project()
        for changes in (
            dict(mid="M001"),
            dict(mid=comment),
            dict(mid=note),
            dict(lead=unrelated),
            dict(version=True),
            dict(version=2),
            dict(reason=" "),
            dict(target=note),
            dict(lead="HH-999"),
            dict(decision="endorse"),
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.screen(**changes)
        self.assertEqual(before, self.project())
        with patch.object(community, "validate_live", wraps=community.validate_live) as verify:
            result = self.screen()
            verify.assert_called_once()
        self.assertEqual(
            (result["version"], result["author"], result["sources"]), (1, self.ticket["task"], ["S001"])
        )
        p = self.project()
        self.assertEqual(p["tasks"][self.ticket["task"]]["status"], "running")
        receipts.dependencies(self.store, p, messages=[self.mid])
        with self.store.transaction() as db:
            p["tasks"][self.ticket["task"]]["agent_id"] = "substituted"
            self.store.save(db, p, "fixture", "invalid live author")
        with self.assertRaisesRegex(ValueError, "宿主"):
            self.screen("reject")

    def test_reconsideration_is_a_history_not_a_human_decision(self):
        self.screen()
        self.freeze()
        self.check()
        p = self.project()
        other = self.submit("同一材料 S001 的另一处观察")
        self.screen(mid=other)
        for d in ("hold", "reject"):
            result = self.screen(d)
            with self.assertRaisesRegex(ValueError, "初筛决定已改变"):
                self.check()
        self.assertEqual([r["decision"] for r in result["history"]], ["advance", "hold"])
        self.assertTrue(all("history" not in r for r in result["history"]))
        self.assertEqual(self.project()["leads"][self.lid]["status"], "open")
        self.assertEqual(self.project()["leads"][self.lid]["decisions"], [])
        self.assertEqual(
            p["leads"][self.lid]["neutralization"], self.project()["leads"][self.lid]["neutralization"]
        )
        self.screen()
        self.check()
        self.store.decide(self.pid, self.lid, 1, "hold", "人工决定", human=True)
        with self.assertRaises(ValueError):
            self.screen()
        self.assertTrue(self.project()["leads"][self.lid]["human_hold"])

    def test_merge_tracks_the_original_and_rejects_cycles(self):
        second, third = self.submit("重复的线索"), self.submit("重复的观察")
        self.screen("merge", second, target=self.mid)
        merged = self.screen("merge", third, target=second)
        self.assertEqual((merged["target"], merged["root"]), (second, self.mid))
        for target in ("M001", self.mid, "M999", third):
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.screen("merge", target=target)
        fourth = self.submit("另一个原题")
        self.screen("merge", target=fourth)
        updated = next(m for m in self.project()["messages"] if m["id"] == third)["screening"]
        self.assertEqual(
            (updated["target"], updated["root"], updated["original_root"]), (second, fourth, self.mid)
        )
        self.assertEqual(updated["at"], merged["at"])
        self.screen("reject")
        self.assertEqual(self.screen("hold", third)["history"][0]["root"], self.mid)
        self.assertEqual(self.store.verify()["integrity"], "ok")

    def test_live_post_original_and_link_cannot_be_swapped(self):
        self.screen()
        self.freeze()
        for field in ("valid", "body", "source", "reason", "manuscript", "binding", "author"):
            p = self.project()
            topic = next(m for m in p["messages"] if m["id"] == self.mid)
            if field == "source":
                p["sources"]["S001"]["raw"] = "0" * 64
            elif field == "binding":
                p["leads"][self.lid]["submissions"].clear()
            elif field == "reason":
                topic["screening"]["reason"] = "替换"
            elif field == "manuscript":
                p["leads"][self.lid]["evidence"][0]["locator"] = "末段"
            else:
                topic[field] = False if field == "valid" else "替换"
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.check(p)
        self.store.invalidate(self.pid, "S001", "withdrawn", "撤回原始来源")
        with self.assertRaises(ValueError):
            self.check()

    def test_version_requires_reconnection_and_cannot_erase_a_challenge(self):
        self.screen()
        self.freeze()
        objection, _ = self.review("peer-reviewer", verdict="challenge")
        changed = dict(self.spec, claim="仅限于这两组。")
        other = self.store.propose(self.pid, changed)["id"]
        self.screen("hold")
        with self.assertRaisesRegex(ValueError, "换号"):
            self.screen(lead=other)
        self.store.propose(self.pid, changed, lid=self.lid, version=1, reason="缩小范围")
        with self.assertRaisesRegex(ValueError, "初筛"):
            self.check()
        self.screen(version=2)
        self.freeze(version=2)
        with self.assertRaisesRegex(ValueError, objection):
            self.check()
        p = self.project()
        p["leads"][self.lid]["history"].clear()
        with self.assertRaisesRegex(ValueError, "缺少原初筛版本"):
            self.check(p)

    def test_no_fresh_research_after_wall_limit_but_allow_withdrawal_and_settlement(self):
        self.screen()
        before = self.project()
        args = self.pid, self.lid, 1
        with patch("hunchhive.engine.elapsed", return_value=600):
            for operation in (
                lambda: self.store.propose(self.pid, self.spec),
                lambda: self.store.propose(self.pid, self.spec, lid=self.lid, version=1, reason="late"),
                lambda: self.store.post(self.pid, "late"),
                lambda: self.screen("reject"),
                lambda: self.freeze(),
                lambda: self.store.decide(*args, "nominate", "late"),
                lambda: self.store.source(
                    self.pid,
                    dict(
                        name="new",
                        uri="urn:late",
                        kind="record",
                        status="active",
                        access="public",
                        version="1",
                        verification="sample",
                        license="fixture",
                    ),
                    b"late",
                ),
            ):
                with self.assertRaisesRegex(ValueError, "时限"):
                    operation()
                self.assertEqual(before, self.project())
            self.store.decide(*args, "hold", "researcher asks to pause", human=True)
            self.assertTrue(presentation.snapshot(self.store)["projects"])
            self.store.invalidate(self.pid, "S001", "withdrawn", "withdrawal")
            self.store.pause(self.pid)
            self.assertEqual(self.store.verify()["integrity"], "ok")

    def test_no_leak_of_submitter_model_in_blind_inputs(self):
        self.screen()
        for text in ("此猜想由模型 fixture-model-42 提出。", "submitted by another investigator"):
            with self.assertRaisesRegex(ValueError, "身份"):
                self.freeze(claim=text)
        who = self.handoff(dict(model="fixture-model-42", sources=["S001"]), "Peer")
        with patch.dict(os.environ, CODEX_THREAD_ID=who[1]):
            extra = community.run(
                self.store,
                self.pid,
                community._PATTERN.search(who[2]["message"])[0],
                "submit",
                dict(title="Another analysis", body="S001 verified"),
            )["id"]
        self.screen(mid=extra)
        with self.assertRaisesRegex(ValueError, "身份"):
            self.freeze(claim="本研究由 FIXTURE-model-42 完成。")
        self.freeze(claim="两组分别测试 fixture-model-42 和另一个模型。")

    def test_missing_evidence_confidence_must_not_pass_as_significance(self):
        claim = "观察结果可能只适用于当前两组。"
        card = dict(
            id=self.lid,
            title=self.spec["title"],
            kind="conjecture",
            status="candidate",
            chapter="检验",
            summary=[claim],
            significance="若成立，将改变比较方法。",
            evidence=[dict(title="初始观察", body=[self.observation])],
            limitations=[],
            followups=[dict(question="怎样排除替代解释？", body="另找材料")],
            disclosure="",
            references=[],
            data=[dict(title="记录", url="https://example.invalid/1", body="首段")],
            figures=[],
        )
        spec = dict(self.spec, claim=claim, card=card)
        self.store.propose(self.pid, spec, lid=self.lid, version=1, reason="补入原始观察")
        self.screen(version=2)
        self.freeze(version=2)
        with self.assertRaisesRegex(ValueError, "证据支持程度"):
            self.check()
        for c in ({"support": "正文只谈意义"}, {"support": "待核", "uncertainty": "待核"}):
            with self.assertRaises(ValueError):
                self.store.propose(
                    self.pid,
                    dict(spec, card=dict(card, confidence=c)),
                    lid=self.lid,
                    version=2,
                    reason="无效改稿",
                )

    def test_nomination_human_decisions_and_both_publication_checks(self):
        self._exercise_nomination()

    def _exercise_nomination(self):
        self.screen()
        self.freeze()
        raw = dumps(
            dict(
                ticket=self.project()["tasks"][self.ticket["task"]]["nonce"],
                tools_used=[],
                answer=dict(summary="已提交观察", next="复核材料", posts=[]),
            )
        )
        result = desktop.handle(
            self.store,
            self.pid,
            "settle",
            dict(ticket=self.ticket, agent_id=self.member, closed=dict(previous_status=dict(completed=raw))),
        )
        self.assertEqual(result["status"], "complete")
        claim, falsifier = "在这两组内可能存在差异。", "更多观察方向一致则撤销。"
        card = dict(
            id=self.lid,
            title=self.spec["title"],
            kind="conjecture",
            status="candidate",
            chapter="比较",
            confidence=dict(support="样本很少，目前只有微弱支持。", uncertainty="两组可能共用同一来源，需独立重复。"),
            summary=[claim],
            significance="可检验差异",
            evidence=[dict(title="观察", body=[self.observation])],
            limitations=[],
            followups=[dict(question=self.spec["test"], body=falsifier)],
            disclosure="",
            references=[],
            data=[dict(title="记录", url="https://example.invalid/1", body="首段")],
            figures=[],
        )
        version = dict(
            self.spec,
            claim=claim,
            card=card,
            falsifier=falsifier,
            rationale="本地检查即可",
            options=[dict(name="核查", gpus=0, gpu_hours=0, hours=1, assets=[], sufficient=True)],
        )
        self.store.propose(self.pid, version, lid=self.lid, version=1, reason="撤销推广并补上原始依据")
        self.screen(version=2)
        self.freeze(version=2)
        self.review("librarian", version=2, sources=["S002"])
        self.review("peer-reviewer", version=2, messages=[self.mid])
        self.review("auditor", version=2, messages=[self.mid])
        self.review(version=2)
        self.review(version=2)
        args = self.pid, self.lid, 2
        with self.assertRaisesRegex(ValueError, "另开上下文"):
            self.store.decide(*args, "nominate", "这两份是讨论")
        self.review("peer-reviewer", version=2)
        with self.assertRaisesRegex(ValueError, "auditor"):
            self.store.decide(*args, "nominate", "另需真正的核稿")
        audit, _ = self.review("auditor", version=2)
        p = self.project()
        p["tasks"][audit]["tool_policy"] = "open"
        with self.assertRaisesRegex(ValueError, "无法核实"):
            self.check(p)
        p = self.project()
        p["tasks"][audit]["job"]["focus"] = "我不同意作者的说法，见我的原帖"
        with self.assertRaisesRegex(ValueError, "无法核实"):
            self.check(p)
        slate = selection.snapshot(self.project()["leads"][self.lid], project=self.project())
        self.assertEqual(len(slate["reviews"]), 7)
        self.assertEqual(len(slate["separate_context_reviews"]), 5)
        audited = deepcopy(self.project()["leads"][self.lid])
        for opinion in audited["reviews"]:
            if opinion["role"] == "auditor":
                opinion["answer"]["checks"].pop("confidence", None)
        self.assertIn("confidence", str(evidence.editorial_issues(audited)))
        from hunchhive import revisions

        same = deepcopy(audited)
        same.update(history=[audited], version=3, reviews=[])
        self.assertIn("审计未通过", str(revisions.prior(same)))
        self.assertTrue(revisions.issues(same))
        with patch("hunchhive.engine.elapsed", return_value=600):
            with self.assertRaisesRegex(ValueError, "时限"):
                self.store.decide(*args, "nominate", "已经超时")
        nominated = self.store.decide(*args, "nominate", "复核通过")
        self.assertEqual(nominated["status"], "candidate")
        with self.assertRaises(ValueError):
            self.store.decide(*args, "endorse", "自动采纳")
        self.screen("reject")
        self.assertEqual(self.project()["leads"][self.lid]["status"], "candidate")
        board = presentation.snapshot(self.store)["projects"][0]["leads"][0]
        self.assertEqual(board["status"], "needs_recheck")
        self.assertIsNone(board["card"])
        with self.assertRaisesRegex(ValueError, "初筛决定"):
            self.store.decide(*args, "endorse", "已阅", human=True)
        with self.assertRaisesRegex(ValueError, "初筛决定"):
            presentation.publishable(self.store, self.project())
        self.screen(version=2)
        with patch("hunchhive.engine.elapsed", return_value=600):
            self.store.decide(*args, "endorse", "已阅", human=True)
        with self.assertRaisesRegex(ValueError, "直接实验"):
            self.store.decide(*args, "finding", "没有实验", human=True)
        with patch.object(screening, "check_candidate", wraps=screening.check_candidate) as check:
            edition = presentation.export(
                self.store, self.pid, self.store.path / "fixture-edition", "catalog"
            )
            self.assertTrue(edition.is_file())
            self.assertEqual(check.call_count, 2)
            page = (edition.parent / "HH-001.html").read_text()
            self.assertIn("现有证据支持到什么程度", page)
            self.assertIn("样本很少，目前只有微弱支持。", page)
            self.assertIn("两组可能共用同一来源，需独立重复。", page)
            self.assertNotIn("评议内容不要带入下一轮", page)
        self.screen("hold")
        self.assertEqual(self.project()["leads"][self.lid]["status"], "endorsed")
        with self.assertRaisesRegex(ValueError, "初筛决定"):
            presentation.publishable(self.store, self.project())

    def test_neutralization_is_exactly_bound_detached_and_not_replaceable(self):
        with self.assertRaises(ValueError):
            self.freeze()
        self.screen()
        with self.assertRaises(ValueError):
            screening.blind_packet(self.project()["leads"][self.lid])
        for data in (
            dict(claim=self.spec["claim"]),
            dict(evidence=[]),
            dict(evidence=["a", "b"]),
            dict(evidence=[dict(text="正文")]),
            dict(rationale=" "),
            dict(narrowing="\u200b"),
            dict(messages=[self.mid]),
            dict(version=True),
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.freeze(**data)
        self.freeze()
        lead = self.project()["leads"][self.lid]
        expected = {k: self.neutral[k] for k in ("claim", "evidence")}
        packet = screening.blind_packet(lead)
        self.assertEqual(packet, expected)
        packet["evidence"].append("临时意见")
        self.assertEqual(screening.blind_packet(lead), expected)
        for key in ("claim", "evidence", "version", "id", "neutralization"):
            modified = deepcopy(lead)
            if key == "neutralization":
                modified[key]["evidence"][0] = "替换观察"
            else:
                modified[key] = "替换原稿"
            with self.subTest(key=key), self.assertRaises(ValueError):
                screening.blind_packet(modified)
        with self.assertRaisesRegex(ValueError, "已冻结"):
            self.freeze(claim="临时换一个主张")

    def test_neutral_evidence_keeps_preregistered_readings_on_their_own_rows(self):
        spec = dict(
            self.spec,
            evidence=[
                dict(source="S001", locator="首段", text="首组有 17 行一致。"),
                dict(source="S001", locator="末段", text="末组有 23 行一致。"),
            ],
            measurements=[
                dict(metric="一致", scope="首组", unit="行", denominator=None, value=17, tolerance=0, evidence=0)
            ],
        )
        self.store.propose(self.pid, spec, lid=self.lid, version=1, reason="补充观察")
        self.screen(version=2)
        with self.assertRaisesRegex(ValueError, "预登记值"):
            self.freeze(version=2, evidence=["末组有 23 行一致。", "首组有 17 行一致。"])
        self.freeze(version=2, evidence=["首组一致 17 行。", "末组一致 23 行。"])
        self.check()

    def test_cannot_retrofit_prior_or_reserved_ratings(self):
        self.screen()
        for scenario in ("pending", "blind_check", "grade", "review"):
            with self.store.transaction() as db:
                p = self.store.read(db, self.pid)
                lead = p["leads"][self.lid]
                p["tasks"].pop("T0002", None)
                lead.update(grades=[], reviews=[])
                if scenario in ("pending", "blind_check"):
                    p["tasks"]["T0002"] = dict(
                        lead=self.lid,
                        version=1,
                        status="running",
                        role="mock-grader" if scenario == "pending" else "peer-reviewer",
                        job=dict(blind_check=scenario == "blind_check"),
                    )
                elif scenario == "grade":
                    lead["grades"].append({"task": "T0002"})
                else:
                    lead["reviews"].append(dict(role="peer-reviewer", blind_check=True))
                self.store.save(db, p, "fixture", scenario)
            with self.subTest(scenario=scenario), self.assertRaisesRegex(ValueError, "已有盲评"):
                self.freeze()

    def test_disclosures_and_mail_rejected_without_republishing_private_text(self):
        secret = "只有通信双方知道的长标记ABCD"
        opinion = "我们一致认为没有其他解释了"
        self.mail(secret)
        self.store.post(self.pid, opinion, reply=self.mid)
        with self.assertRaisesRegex(ValueError, "私信"):
            self.screen(reason="转述 " + secret)
        self.screen()
        self.review("peer-reviewer")
        before = self.project()
        for value in (
            secret,
            secret[:6] + " " + secret[6:],
            opinion,
            "评议内容不要带入下一轮",
            "雪\u200b豹",
            self.member,
            "T0001",
            "Ｍ００２",
            "评分：5",
            "盲评员同意",
            "author: Someone",
            "给定 verdict=support",
            '{"score": 5}',
            "强烈推荐",
        ):
            for key in ("claim", "evidence"):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError) as err:
                    self.freeze(**{key: value if key == "claim" else ["观察。" + value]})
                self.assertNotIn(secret, str(err.exception))
        with self.assertRaisesRegex(ValueError, "私信"):
            self.freeze(rationale=secret)
        self.assertEqual(self.project(), before)
        self.assertNotIn(secret, dumps(self.project()))

    def test_excerpts_already_in_task_input_remain_quotable_at_screening(self):
        self.mail("fixture contents 1")
        self.screen(reason="复核首段 fixture contents 1")
        self.freeze(evidence=["fixture contents 1"])
        self.check()

    def test_unseen_mail_cannot_control_initial_screening(self):
        sender, _, _ = self.handoff({}, "Another member")
        text = "重新核实关键材料后再作判断"
        self.mail(text, sender=sender["task"])
        self.screen("hold", reason=text)
        self.assertEqual(self.project()["messages"][1]["screening"]["reason"], text)
        self.mail("Another unrelated unread note", sender=sender["task"], recipient="host")
        self.screen("hold", reason="Another unrelated unread note")

    def test_twins_subject_to_human_hold_are_marked_for_recheck(self):
        self._exercise_nomination()
        self.screen(version=2)
        lead = self.project()["leads"][self.lid]
        spec = {k: lead[k] for k in ("title", "claim", "evidence", "test", "options", "rationale")}
        other = self.store.propose(self.pid, spec)["id"]
        self.store.decide(self.pid, other, 1, "reject", "人工决定", human=True)
        view = next(
            l for l in presentation.snapshot(self.store)["projects"][0]["leads"] if l["id"] == self.lid
        )
        self.assertEqual(view["status"], "needs_recheck")
        self.assertIsNone(view["card"])

    def test_short_unrelated_or_late_mail_cannot_veto_public_evidence(self):
        second, _, _ = self.handoff({}, "Li")
        third, _, _ = self.handoff({}, "海燕")
        claim = "第 1 组的 likelihood 可能不同。"
        self.mail("1")
        self.mail(self.observation)
        self.mail(claim, sender=second["task"], recipient=third["task"])
        self.screen(reason="只核对第 1 项观察。")
        with self.assertRaisesRegex(ValueError, "成员身份"):
            self.freeze(claim="Li 认为两组可能不同。")
        self.freeze(claim=claim, narrowing="第 1 组尚无重复检验。")
        previous = screening.blind_packet(self.project()["leads"][self.lid])
        self.mail(claim)
        self.check()
        self.assertEqual(screening.blind_packet(self.project()["leads"][self.lid]), previous)

    def test_active_discussion_and_private_mail_do_not_change_new_blind_handoffs(self):
        self.screen()
        self.freeze()
        job = dict(role="mock-grader", lead=self.lid, version=1)
        original = desktop.preview(self.store, self.pid, job)["prompt"]
        self.store.post(self.pid, "公开讨论标记-不应进入盲评", reply=self.mid)
        self.assertEqual(original, desktop.preview(self.store, self.pid, job)["prompt"])
        self.mail("定向通信标记-不应进入盲评")
        self.assertEqual(original, desktop.preview(self.store, self.pid, job)["prompt"])
        first, a = self.review()
        _, b = self.review()
        _, c = self.review("peer-reviewer", blind_check=True)
        expected = {k: self.neutral[k] for k in ("claim", "evidence")}
        for request in (a, b, c):
            self.assertIs(request["fork_context"], False)
            self.assertEqual(json.loads(request["message"].rsplit("\n\n", 1)[1]), expected)
            for forbidden in (
                "雪豹",
                "公开讨论标记",
                "定向通信标记",
                "评议内容不要带入下一轮",
                self.neutral["narrowing"],
                self.neutral["rationale"],
                self.spec["claim"],
            ):
                self.assertNotIn(forbidden, request["message"])
        p = self.project()
        self.check(p)
        lead = p["leads"][self.lid]
        receipts.confirm(self.store, p, lead)
        snap = selection.snapshot(lead, project=p)
        self.assertEqual(snap["independent_reviews"], [])
        self.assertEqual(len(snap["reviews"]), 3)
        self.assertEqual(snap["independence"][first]["status"], "separate_context")
        self.assertNotIn("定向通信标记", dumps(snap))
        self.assertNotIn("定向通信标记", dumps(presentation.snapshot(self.store)))
        snap["neutralization"]["evidence"].clear()
        self.assertEqual(screening.blind_packet(lead), expected)
        for update in (
            dict(thread=self.member),
            dict(read_posts=[self.mid]),
            dict(live=True),
            dict(job=dict(messages=[self.mid])),
            dict(fork_context=True),
        ):
            altered = deepcopy(p)
            altered["tasks"][first].update(update)
            with self.subTest(update=update), self.assertRaisesRegex(ValueError, "讨论"):
                self.check(altered)
        self.assertEqual(selection.independence(None, lead["reviews"][0])["status"], "unverified")
        self.assertEqual(self.store.verify()["integrity"], "ok")
