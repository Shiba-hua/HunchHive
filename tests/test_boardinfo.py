"""Research workbench coverage using isolated, synthetic records."""

import base64
from decimal import Decimal
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from urllib.parse import urlencode

from hunchhive.engine import Hive
from hunchhive.presentation import snapshot
from hunchhive.resources import assess
from hunchhive.workbench import export_board


ROOT = Path(__file__).resolve().parents[1]
STAMP = "2026-01-02T03:04:00+00:00"
TEST_BROWSER = os.environ.get("HUNCHHIVE_TEST_BROWSER")


def open_study(root, **limits):
    hive = Hive(root / "study", create=True)
    project = hive.new(
        "分组顺序是否改变复算结果？",
        {"max_workers": 2, "max_calls": 5, "max_minutes": 20, **limits},
        {"gpus": 0, "gpu_hours": 0, "hours": 2, "assets": ["公开统计表"]},
    )["id"]
    raw = b"synthetic-source-contents"
    source = hive.source(
        project,
        {
            "name": "人工构造统计表", "uri": "https://example.org/statistics", "version": "release-2",
            "license": "CC0", "verification": "fixture", "access": "public",
            "status": "active", "kind": "dataset",
        },
        raw,
    )["id"]
    lead = hive.propose(project, {
        "title": "复算顺序可能改变结果",
        "claim": "分组顺序可能影响某项统计",
        "evidence": [{"source": source, "locator": "第 4 行", "text": "单组计数不同"}],
        "test": "固定口径后比较两个顺序",
        "options": [],
    })["id"]
    return hive, project, source, lead, raw


def study(root):
    hive, project, source, lead, raw = open_study(root)
    first = hive.post(project, "原始讨论", lid=lead, human=True)["id"]
    second = hive.post(project, "补充讨论", reply=first, human=True)["id"]
    hive.decide(project, lead, 1, "reject", "反例推翻适用范围", human=True)
    hive.invalidate(project, source, "superseded", "统计表被新版替代")
    hive.pause(project, finish=True)
    return snapshot(hive), project, source, lead, first, second, raw


def dispatch_study(root):
    hive, project, source, lead, _ = open_study(
        root, max_workers=3, max_calls=10,
        model_limits={"inherit": 2, "requested-demo": 6, "other-demo": 0, "demo-service": 1},
    )
    base = dict(role="peer-reviewer", model="requested-demo", status="complete", lead=lead,
                version=1, summary="合成摘要", updated_at=STAMP, sources=[source], valid=True)
    native = dict(base, backend="desktop", tool_policy="instructed_no_tools",
                  job={"effort": "xhigh", "focus": "private-fixture-focus"},
                  owner="private-fixture-owner", token="private-fixture-token", nonce="private-fixture-nonce",
                  spawn_receipt="private-fixture-spawn", raw_reply="private-fixture-reply",
                  prompt="private-fixture-prompt", receipt="private-fixture-receipt",
                  answer={"usage": {"input_tokens": 987654321}, "text": "private-fixture-answer"})
    tasks = [
        dict(native, id="T001", native_phase="reserved", status="running"),
        dict(native, id="T002", role="captain", native_phase="attached", status="running",
             agent_id="host-002", tool_policy="open", calls=2,
             job=dict(native["job"], follow_up="private-fixture-follow-up")),
        dict(native, id="T003", native_phase="closed", agent_id="host-003",
             actual_model="requested-demo", identity="matched"),
        dict(native, id="T004", native_phase="abandoned", status="failed", model="inherit"),
        dict(base, id="T005", job={"effort": "low"}, status="failed", actual_model="other-demo", identity="mismatch"),
        dict(base, id="T006", role="external", model="demo-service"),
        dict(native, id="T007", native_phase="launching", status="running", model="inherit"),
    ]
    with hive.transaction() as db:
        state = hive.read(db, project)
        state["tasks"] = {task["id"]: task for task in tasks}
        state["allocations"] = [dict(id="J001", status="closed", purpose="合成登记", sources=[source],
                                      gpus=0, minutes=5, reserved_hours=0, actual=0, closed_at=STAMP,
                                      permission="private-fixture-permission", receipt="private-fixture-allocation")]
        hive.save(db, state, "dispatch", "T007 · peer-reviewer · inherit")
        hive.save(db, state, "native-launch", "T007")
        hive.save(db, state, "native-attach", "T002")
    return hive, project


def readings_study(root):
    """Two synthetic independent readings of one table, neither assigned to a lead in advance."""
    hive, project, source, lid, _ = open_study(root)
    full = dict(name="完整复算", gpus=0, gpu_hours=0, assets=[], sufficient=True)
    with hive.transaction() as db:
        state = hive.read(db, project)
        template = state["leads"][lid]
        for n, (tid, hours) in enumerate([("T0006", 0.25), ("T0007", 0.5)], 1):
            key = f"HH-{n:03d}"
            observation = dict(text=f"合成观察 {n}", locator="第 4 行", interest=3, receipt="private-fixture-nested")
            state["tasks"][tid] = dict(
                id=tid, lead=None, version=None, role="observer", status="complete", valid=True,
                sources=[source], updated_at=STAMP, model="demo", summary="观察摘要", answer={"observations": [observation]},
            )
            options = [dict(full, hours=hours)]
            if n == 2:
                options.extend([dict(name="局部检验", gpus=2, gpu_hours=1.5, hours=1, sufficient=False),
                                dict(name="待估方案", hours=None, sufficient=None),
                                dict(name="精确计时", hours=Decimal("0.3000000000000000001"))])
            state["leads"][key] = dict(
                template, id=key, origin=[tid], options=options, rationale=f"按合成表 {n} 的行数估算",
                resources=assess(state["validation"], options),
            )
        hive.save(db, state, "fixture", "相同资料的独立初读")
    return snapshot(hive), project


class BoardProjectionTests(unittest.TestCase):
    def test_origins_and_plan_values_survive_projection(self):
        with tempfile.TemporaryDirectory() as directory:
            data, _ = readings_study(Path(directory))
        project = data["projects"][0]
        leads = {lead["id"]: lead for lead in project["leads"]}
        self.assertNotIn("private-fixture-", repr(data))
        for lid, tid, hours in [("HH-001", "T0006", 0.25), ("HH-002", "T0007", 0.5)]:
            lead = leads[lid]
            self.assertEqual(lead["origin"], [tid])
            self.assertEqual(lead["sources"], [project["sources"][0]["id"]])
            self.assertNotIn("evidence_originals", lead)
            self.assertTrue(lead["rationale"])
            self.assertEqual(lead["options"][0], dict(name="完整复算", gpus=0, gpu_hours=0,
                                                      assets=[], hours=hours, sufficient=True))
        _, partial, unknown, precise = leads["HH-002"]["options"]
        self.assertIs(partial["sufficient"], False)
        self.assertIsNone(unknown["sufficient"])
        self.assertIsNone(unknown["hours"])
        self.assertNotIn("gpus", unknown)
        self.assertEqual(precise["hours"], "0.3000000000000000001")

    def test_dispatch_projects_only_board_fields_and_preserves_unknowns(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            hive, pid = dispatch_study(root)
            before = hive.get(pid)
            data = snapshot(hive)
            html = export_board(data, root / "board").read_text(encoding="utf-8")
            self.assertEqual(hive.get(pid), before)
        project = data["projects"][0]
        tasks = {task["id"]: task for task in project["tasks"]}
        self.assertEqual(project["allocations"][0]["actual"], 0)
        self.assertEqual(project["usage"]["calls"], 8)
        self.assertEqual(project["usage"]["measured_tokens"], {})
        for text in (repr(data), html):
            self.assertNotIn("private-fixture-", text)
            self.assertNotIn("987654321", text)
        phases = {"T001": "reserved", "T002": "attached", "T003": "closed", "T004": "abandoned", "T007": "launching"}
        for tid, phase in phases.items():
            task = tasks[tid]
            self.assertEqual(task["backend"], "desktop")
            self.assertEqual(task["native_phase"], phase)
            self.assertEqual(task["requested_model"], before["tasks"][tid]["model"])
            self.assertEqual(task["requested_effort"], "xhigh")
            self.assertFalse({"usage", "owner", "token", "job", "answer", "prompt", "receipt"} & task.keys())
        self.assertIsNone(tasks["T001"]["agent_id"])
        self.assertEqual(tasks["T001"]["tool_policy"], "instructed_no_tools")
        self.assertEqual(tasks["T002"]["agent_id"], "host-002")
        self.assertEqual(tasks["T002"]["tool_policy"], "open")
        self.assertEqual(tasks["T002"]["calls"], 2)
        self.assertTrue(tasks["T002"]["has_follow_up"])
        self.assertEqual(tasks["T005"]["calls"], 1)
        self.assertIsNone(tasks["T002"]["actual_model"])
        self.assertEqual(tasks["T002"]["identity"], "unverified")
        self.assertEqual(tasks["T003"]["actual_model"], "requested-demo")
        self.assertEqual(tasks["T003"]["identity"], "matched")
        self.assertEqual(tasks["T005"]["backend"], "cli")
        self.assertEqual(tasks["T005"]["requested_effort"], "low")
        self.assertEqual(tasks["T006"]["backend"], "external")
        self.assertNotIn("requested_effort", tasks["T006"])
        self.assertEqual(tasks["T007"]["model"], "inherit（请求）")
        self.assertEqual(tasks["T007"]["requested_model"], "inherit")
        self.assertIsNone(tasks["T007"]["agent_id"])
        self.assertEqual(project["budget"]["model_limits"], before["budget"]["model_limits"])

    def test_material_history_and_decision_are_available_without_source_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            data, _, source, lead, first, second, raw = study(Path(directory))
        project = data["projects"][0]
        self.assertEqual(project["status"], "closed")
        self.assertEqual(project["validation"]["gpus"], 0)
        self.assertEqual(project["usage"]["measured_tokens"], {})
        self.assertEqual(project["sources"][0]["id"], source)
        self.assertEqual(project["sources"][0]["raw"], hashlib.sha256(raw).hexdigest())
        self.assertNotIn(raw.decode(), repr(data))
        self.assertEqual(project["leads"][0]["id"], lead)
        self.assertEqual(project["leads"][0]["status"], "invalid")
        self.assertEqual(project["leads"][0]["history"][0]["status"], "reject")
        self.assertEqual(project["messages"][1]["id"], second)
        self.assertEqual(project["messages"][1]["reply"], first)
        decision = next(event for event in project["events"] if event["type"] == "decision")
        self.assertIn("反例推翻适用范围", decision["detail"])


def exercise_script(checks):
    # Install a synthetic provider before the real board script. The live poller
    # runs normally, with its network response replaced by test data.
    return r"""
const fixture = JSON.parse(document.getElementById("snapshot").textContent);
const study = fixture.projects[0];
const [lead] = study.leads;
const [source] = study.sources;
const [first, second] = study.messages;
window.fetch = async () => ({ok: true, text: async () => JSON.stringify(fixture)});

window.addEventListener("load", async () => {
  const result = document.createElement("output");
  result.id = "board-test";
  const assert = (condition, message) => { if (!condition) throw new Error(message); };
  const shows = (...items) => {
    for (const value of items) assert(main.textContent.includes(value), "Missing " + value);
  };
  const go = (view, params = {}) => {
    history.replaceState(null, "", "#" + new URLSearchParams({project: study.id, view, ...params}));
    renderPage(true);
  };

  try {
    await poll();
""" + checks + r"""
    result.textContent = "pass";
  } catch (error) {
    result.textContent = error.message;
  }
  document.body.prepend(result);
});
"""


RESEARCH_CHECKS = r"""
    shows("已结束", "立项后的验证预算", "GPU 卡数 0", "已记录的 token 计数",
      "输入 0", "实耗卡时 0", "合成资源登记");
    assert(!main.textContent.includes("输出"), "Missing output count must stay absent");
    assert(!main.textContent.includes("unprojected-receipt"), "Allocation receipt leaked");
    assert(!main.querySelector(".model-limits"), "Model limits shown without a budget");

    go("leads", {lead: lead.id});
    shows("v2", "已失效", "线索决定", "决定对应版本 v1", "已否决", "反例推翻适用范围",
      "统计表被新版替代", "早期版本", "原始位置", "使用人工校准样例", "未使用人工校准样例",
      "校准状态未记录", "提出反证");
    assert(main.querySelector('a[href*="view=forum"]') !== null, "Forum link missing");
    assert(main.querySelector('a[href*="source="]') !== null, "Source link missing");
    go("leads", {lead: "HH-002"});
    shows("已合并", "已搁置", "重复主张归入已有线索");
    assert([...main.querySelectorAll(".pane a")].some((link) =>
      new URLSearchParams(link.hash.slice(1)).get("lead") === lead.id), "Merge target link missing");

    go("evidence", {source: source.id});
    shows("release-2", source.raw, "第 4 行", "已被替代");
    assert(main.querySelector('a[href="https://example.org/statistics"]'), "Source address missing");

    go("forum", {lead: lead.id, message: second.id});
    const reply = main.querySelector(".message[data-target]");
    assert(reply?.textContent.includes(second.id), "Message target missing");
    const replyLink = reply.querySelector('.field a[href*="message="]');
    assert(replyLink && new URLSearchParams(replyLink.hash.slice(1)).get("message") === first.id,
      "Reply link missing");
    assert(!main.textContent.includes("补充讨论"), "Invalidated message body leaked");

    go("timeline");
    shows("登记委托", "分派任务", "结算任务", "线索决定", "结束调查", "已完成", "已超时", "停止中");
    assert(main.querySelector('a[href*="task=T101"]'), "Timeline task link missing");

    go("team", {task: "T101"});
    shows("T101", "观察员", "实际模型 observed-test", "请求模型 requested-test",
      "T102", "请求模型 requested-only", "请求模型 logged-request", "实际模型 logged-actual", "第 4 行", "兴趣评分 4 / 5", "已完成");
    const details = main.querySelector("details");
    assert(details && main.querySelector("[data-target]")?.textContent.includes("T101"), "Task target missing");
    details.open = true;
    details.firstElementChild.focus();

    fixture.updated_at = "2026-01-02T03:05:00+00:00";
    study.usage.minutes += 1;
    await poll();
    assert(details.isConnected, "Unrelated usage refresh rebuilt the task view");

    study.tasks[0].summary = "更新后的观察摘要";
    await poll();
    const refreshed = main.querySelector("details");
    assert(refreshed.open, "Refresh collapsed the observations");
    assert(document.activeElement === refreshed.firstElementChild, "Refresh removed keyboard focus");

    const selection = getSelection();
    const range = document.createRange();
    range.selectNodeContents(main.querySelector(".task[data-target] > .prose"));
    selection.addRange(range);
    study.tasks[0].summary = "取消选中后应用的观察摘要";
    await poll();
    assert(selection.toString() === "更新后的观察摘要", "Refresh discarded selected text");
    assert(!main.textContent.includes(study.tasks[0].summary), "Refresh applied during selection");
    selection.removeAllRanges();
    document.dispatchEvent(new Event("selectionchange"));
    shows("取消选中后应用的观察摘要");
    assert(main.querySelector("details").open, "Deferred refresh collapsed the observations");
    assert(location.hash.includes("task=T101"), "Refresh changed the task deep link");
"""


READING_CHECKS = r"""
    for (const [id, task, other, hours, n] of [["HH-001", "T0006", "T0007", "0.25", 1],
                                               ["HH-002", "T0007", "T0006", "0.5", 2]]) {
      go("leads", {lead: id});
      shows("来源任务", "关联资料", "原始观察未经复核", "估算依据", "按合成表 " + n + " 的行数估算");
      const origin = main.querySelector(".origin-tasks a");
      assert(origin?.textContent === task && origin.hash.includes("view=team"), "Wrong origin for " + id);
      assert(!main.querySelector('a[href*="task=' + other + '"]'), "Shared material misattributed");
      const firstOption = main.querySelector(".validation-option").textContent;
      for (const field of ["GPU 卡数 0", "卡时 0", "墙钟时间 " + hours + " 小时", "所需资产 无", "充分性 足以检验完整主张"]) {
        assert(firstOption.includes(field), "Plan missing " + field);
      }
      go("team", {task});
      const original = main.querySelector(".task[data-target]");
      assert(original.querySelector(".observation-note")?.textContent.includes("未经复核"), "Missing caution");
      assert(original.querySelector("details")?.textContent.includes("合成观察 " + n), "Wrong reading");
    }
    go("leads", {lead: "HH-002"});
    const [, partial, unknown, precise] = main.querySelectorAll(".validation-option");
    assert(partial.textContent.includes("卡时 1.5") && partial.textContent.includes("不足以检验完整主张"), "Partial plan");
    for (const field of ["GPU 卡数", "卡时", "墙钟时间", "所需资产", "充分性"]) {
      assert(unknown.textContent.includes(field + " 未知"), "Inferred a missing " + field);
    }
    assert(precise.textContent.includes("0.3000000000000000001 小时"), "Rounded the original estimate");
    const second = study.leads.find(item => item.id === "HH-002");
    delete second.origin;
    second.options = null;
    await poll();
    assert(!main.querySelector(".origin-tasks, .task"), "Inferred origin without an explicit record");
    shows("尚未调查验证方案");
"""


DISPATCH_CHECKS = r"""
    const row = (id) => main.querySelector('.task h3 a[href*="task=' + id + '"]').closest(".task");
    const checkTask = (id, ...fields) => {
      for (const field of fields) assert(row(id).textContent.includes(field), id + " missing " + field);
    };
    assert(!main.textContent.includes("token 计数"), "Missing usage was counted");
    const limits = () => main.querySelector(".model-limits");
    const readings = () => [...limits().querySelectorAll(".field")].map(field => field.textContent);
    for (const value of ["继承主会话 2 / 2", "requested-demo 5 / 6", "other-demo 0 / 0", "demo-service 0 / 1"]) {
      assert(readings().includes(value), "Incorrect request count for " + value);
    }
    shows("各请求模型的已用次数 / 上限", "含失败，不含外审", "向宿主提交启动请求", "关联原生子代理");
    const failed = study.tasks.find(item => item.id === "T004");
    failed.requested_model = "requested-demo";
    await poll();
    assert(readings().includes("继承主会话 1 / 2") && readings().includes("requested-demo 6 / 6"),
      "Request-only refresh left stale model counts");
    failed.requested_model = "inherit";
    delete study.budget.model_limits;
    await poll();
    assert(!limits(), "Removed model limits stayed visible");

    go("timeline");
    shows("向宿主提交启动请求", "关联原生子代理", "T007 · 同行评审者 · 继承主会话");
    for (const [title, id] of [["向宿主提交启动请求", "T007"], ["关联原生子代理", "T002"]]) {
      const event = [...main.querySelectorAll(".event")].find(item => item.querySelector("h3").textContent === title);
      assert(event.querySelector('a[href*="view=team"][href*="task=' + id + '"]'), title + " missing link");
    }
    go("team", {task: "T001"});
    assert(row("T001").hasAttribute("data-target"), "Native task link missed its target");
    checkTask("T001", "后端 Codex Desktop 原生子代理", "请求模型 requested-demo", "请求档位 xhigh",
      "实际模型 未核实", "派工阶段 已预留", "子代理 ID 未记录", "仅通过指令要求不使用工具", "无法保证工具隔离");
    checkTask("T002", "派工阶段 已关联", "子代理 ID host-002", "工具开放", "实际模型 未核实");
    checkTask("T002", "计入预算的调用额度 2 次", "含同线程追问，按两次预留");
    checkTask("T003", "派工阶段 已关闭", "实际模型 requested-demo", "已核实，与请求一致");
    checkTask("T004", "派工阶段 已放弃", "失败", "子代理 ID 未记录");
    checkTask("T005", "后端 Codex CLI", "请求档位 low", "实际模型 other-demo", "模型不符");
    checkTask("T006", "后端 外审", "外审服务 demo-service");
    checkTask("T007", "派工阶段 已交给宿主，待返回 ID", "子代理 ID 未记录", "请求模型 继承主会话", "实际模型 未核实");
    assert(!/CLI|请求档位|请求模型|子代理/.test(row("T006").textContent), "External review treated as internal");
    assert(!/子代理|派工阶段|工具策略/.test(row("T005").textContent), "CLI received Desktop metadata");

    go("leads", {lead: lead.id});
    const details = () => main.querySelector('details[data-disclosure^="dispatch:"]');
    details().open = true;
    checkTask("T001", "请求档位 xhigh", "派工阶段 已预留", "无法保证工具隔离");
    const task = study.tasks.find(item => item.id === "T001");
    Object.assign(task, {native_phase: "attached", agent_id: "host-001", model: "requested-demo"});
    delete task.actual_model;
    delete task.requested_model;
    await poll();
    assert(details().open, "Refresh collapsed dispatch details");
    checkTask("T001", "派工阶段 已关联", "子代理 ID host-001", "请求模型 requested-demo", "实际模型 未核实");
    assert(!row("T001").textContent.includes("实际模型 requested-demo"), "Request promoted to observed model");
    task.actual_model = "requested-demo";
    delete task.identity;
    await poll();
    checkTask("T001", "实际模型 requested-demo", "未核实");
    assert(!row("T001").textContent.includes("已核实"), "Missing identity claim was inferred");
"""


@unittest.skipUnless(TEST_BROWSER, "未指定本地 Chromium 浏览器")
class BoardBrowserCase(unittest.TestCase):
    def test_separate_context_is_not_unconditionally_reported_as_independent(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            hive,pid,*_=open_study(root)
            data=snapshot(hive)
            lead=data["projects"][0]["leads"][0]
            statuses=["discussion","discussion","separate_context","unverified"]
            reviews=[dict(task=f"T{i:04d}",role="auditor",summary="审查记录",verdict="support")
                     for i in range(1,5)]
            lead["reviews"]=reviews
            sel=lead["selection"]
            sel.update(independence={r["task"]:dict(status=s,reason="请核实信息来源") for r,s in zip(reviews,statuses)},
                       independent_reviews=[],reviews=reviews)
            sel["evidence_quality"]["checks"]=reviews
            lead["decisions"]=[dict(action="nominate",at=STAMP,selection=sel,reason="仅测试界面")]
            self.check_board(root,pid,data,r"""
              go("leads",{lead:lead.id});
              shows("核查意见 4 份","讨论意见 2 份","另开上下文 1 份","无法核实 1 份",
                    "请核实信息来源","保留当时的 4 份评议","无法据此证明底层访问隔离");
              assert(!main.textContent.includes("独立核查 4 份"), "Counted discussion as independent");
              assert(!main.textContent.includes("保留当时的 0 份核查"), "Lost review history");
            """)

    def check_board(self, root, project_id, data, checks, *, width=1100):
        page = export_board(data, root / "board")
        script = exercise_script(checks)
        digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        html = page.read_text(encoding="utf-8")
        html = html.replace("script-src ", f"script-src 'sha256-{digest}' ", 1)
        html = html.replace('data-mode="offline"', 'data-mode="live"', 1)
        html = html.replace("</script>", f"</script><script>{script}</script>", 1)
        page.write_text(html, encoding="utf-8")
        result = subprocess.run(
            [TEST_BROWSER, "--headless", "--disable-gpu", "--disable-background-networking",
             "--disable-sync", "--no-first-run", "--host-resolver-rules=MAP * ~NOTFOUND",
             f"--window-size={width},900", "--virtual-time-budget=1000",
             f"--user-data-dir={root / 'profile'}", "--dump-dom",
             page.as_uri() + "#" + urlencode({"project": project_id, "view": "overview"})],
            cwd=ROOT, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = re.search(r'<output id="board-test">([^<]*)</output>', result.stdout)
        self.assertIsNotNone(report, result.stderr)
        self.assertEqual(report.group(1), "pass")


class BoardResearchBrowserTests(BoardBrowserCase):
    def test_readings_and_validation_options(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data, pid = readings_study(root)
            self.check_board(root, pid, data, READING_CHECKS)

    def test_native_dispatch_and_lead_refresh(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            hive, pid = dispatch_study(root)
            self.check_board(root, pid, snapshot(hive), DISPATCH_CHECKS)

    def test_research_views_and_refresh_with_synthetic_snapshots(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data, project_id, source, lead, _, _, _ = study(root)
            project = data["projects"][0]
            project["usage"]["measured_tokens"] = {"input_tokens": 0}
            project["allocations"] = [{
                "id": "J101", "status": "closed", "registered": STAMP, "closed_at": STAMP,
                "gpus": 0, "minutes": 5, "reserved_hours": 0, "actual": 0,
                "purpose": "合成资源登记", "receipt": "unprojected-receipt", "sources": [source],
            }]
            project["tasks"] = [
                {"id": "T101", "lead": lead, "version": 1, "role": "observer", "status": "complete",
                 "requested_model": "requested-test", "actual_model": "observed-test",
                 "valid": True, "summary": "最初的观察摘要", "updated_at": STAMP, "sources": [source],
                 "observations": [{"text": "首组计数为零", "locator": "第 4 行", "interest": 4}]},
                {"id": "T102", "role": "captain", "status": "timeout", "model": "requested-only（请求）"},
                {"id": "T103", "role": "captain", "status": "stopping", "model": "logged-actual"},
            ]
            project["leads"][0]["grades"] = [
                {"score": 4, "calibration": source}, {"score": 2, "calibration": None}, {"score": 1},
            ]
            project["leads"][0]["reviews"] = [
                {"role": "red-team", "verdict": "challenge", "summary": "见反例的原始位置", "task": "T101"},
            ]
            project["leads"].append({
                "id": "HH-002", "title": "同一项观察", "version": 1, "status": "hold",
                "resources": f"已合并至 {lead}", "evidence": [],
            })
            project["events"].extend([
                {"at": STAMP, "type": "merge", "detail": f"{lead} · HH-002 · 重复主张归入已有线索"},
                {"at": STAMP, "type": "dispatch", "detail": "T101 · observer · requested-test"},
                {"at": STAMP, "type": "dispatch", "detail": "T103 · captain · logged-request"},
                {"at": STAMP, "type": "start", "detail": "T103"},
                {"at": STAMP, "type": "settle", "detail": "T101 · observer · complete"},
                {"at": STAMP, "type": "settle", "detail": "T102 · captain · timeout"},
                {"at": STAMP, "type": "settle", "detail": "T102 · captain · stopping"},
            ])
            self.check_board(root, project_id, data, RESEARCH_CHECKS)


if __name__ == "__main__":
    unittest.main()
