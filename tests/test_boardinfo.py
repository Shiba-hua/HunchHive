"""Research workbench coverage using isolated, synthetic records."""

import base64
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
from hunchhive.workbench import export_board


ROOT = Path(__file__).resolve().parents[1]
STAMP = "2026-01-02T03:04:00+00:00"
TEST_BROWSER = os.environ.get("HUNCHHIVE_TEST_BROWSER")


def study(root):
    hive = Hive(root / "study", create=True)
    project = hive.new(
        "分组顺序是否改变复算结果？",
        {"max_workers": 2, "max_calls": 5, "max_minutes": 20},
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
    first = hive.post(project, "原始讨论", lid=lead, human=True)["id"]
    second = hive.post(project, "补充讨论", reply=first, human=True)["id"]
    hive.decide(project, lead, 1, "reject", "反例推翻适用范围", human=True)
    hive.invalidate(project, source, "superseded", "统计表被新版替代")
    hive.pause(project, finish=True)
    return snapshot(hive), project, source, lead, first, second, raw


class BoardProjectionTests(unittest.TestCase):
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


def exercise_script():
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
    shows("已结束", "立项后的验证预算", "GPU 卡数 0", "已记录的 token 计数",
      "输入 0", "实耗卡时 0", "合成资源登记");
    assert(!main.textContent.includes("输出"), "Missing output count must stay absent");
    assert(!main.textContent.includes("unprojected-receipt"), "Allocation receipt leaked");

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

    result.textContent = "pass";
  } catch (error) {
    result.textContent = error.message;
  }
  document.body.prepend(result);
});
"""


@unittest.skipUnless(TEST_BROWSER, "未指定本地 Chromium 浏览器")
class BoardResearchBrowserTests(unittest.TestCase):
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
            page = export_board(data, root / "board")
            script = exercise_script()
            digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
            html = page.read_text(encoding="utf-8")
            html = html.replace("script-src ", f"script-src 'sha256-{digest}' ", 1)
            html = html.replace('data-mode="offline"', 'data-mode="live"', 1)
            html = html.replace("</script>", f"</script><script>{script}</script>", 1)
            page.write_text(html, encoding="utf-8")
            result = subprocess.run(
                [TEST_BROWSER, "--headless", "--disable-gpu", "--disable-background-networking",
                 "--disable-sync", "--no-first-run", "--host-resolver-rules=MAP * ~NOTFOUND",
                 f"--user-data-dir={root / 'profile'}", "--dump-dom",
                 page.as_uri() + "#" + urlencode({"project": project_id, "view": "overview"})],
                cwd=ROOT, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            report = re.search(r'<output id="board-test">([^<]*)</output>', result.stdout)
            self.assertIsNotNone(report, result.stderr)
            self.assertEqual(report.group(1), "pass")


if __name__ == "__main__":
    unittest.main()
