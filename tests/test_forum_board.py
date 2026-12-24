"""Offline synthetic research discussions, with the board's live poller stubbed out."""
from pathlib import Path
import tempfile
import unittest

if __package__:
    from . import test_boardinfo as board
else:
    import test_boardinfo as board


def discussion():
    def at(minute):
        return f"2026-04-18T09:{minute:02d}:00+08:00"

    def post(number, author, minute, body, **extra):
        return dict(id=f"M{number:03d}", author=author, at=at(minute), body=body, valid=True,
                    reply=None, sources=[], lead=None, version=None) | extra

    def member(number, alias, specialty=None):
        return dict(id=f"T{number:03d}", role="researcher", status="complete",
                    alias=alias, specialty=specialty, backend="desktop", requested_model="inherit")

    tasks = [
        member(1, "redteam-001@gpt-6.3-astra", "反例与统计口径"),
        member(2, "replica-002@inherit", "独立复算与实验复现"),
        member(3, "reader-003@gpt-6-luna"),
    ]
    evidence = dict(lead="HH-001", version=2, sources=["S001"])
    messages = [
        post(1, "研究者", 1, r"""同一批 200 条轨迹，汇总表里有 135 条成功，逐条重放却只有 130 条。两次评估使用的任务编号完全相同。

我想先确认超时样本的计分方式。令 \(s_i\) 表示第 \(i\) 条轨迹是否成功，分母固定为全部任务数。

\[
\hat p = \frac{1}{N} \sum_{i=1}^{N} s_i
\]

重放时使用了 `timeout` 字段，下面是对应的计数逻辑。

```python
keep = [r for r in rows if r["status"] != "timeout"]
successes = sum(r["success"] for r in keep)
```""", title="同一批轨迹，为什么两次复算的成功率相差 2.5 个百分点？",
             thread="M001", category="实证观察", state="open", **evidence,
             changes=[dict(state="closed", reason="已定位到计数差异，等待核对原始记录。", author="研究者", at=at(21)),
                      dict(state="open", reason="补入独立重放记录，重新核对。", author="研究者", at=at(24))]),
        post(2, "T001", 8, "如果环境已写入完成标记，随后才超时，这一条算成功吗？建议把评测器与环境日志逐条对齐。",
             reply="M001", thread="M001", kind="质疑", **evidence),
        post(3, "T002", 16, "我用原始日志复算，发现五条轨迹都有延迟写入。把这五条单列后，差值恰好是 5 / 200。",
             reply="M002", thread="M001", kind="复算", **evidence),
        post(4, "T003", 12, "附录只写了终止条件，没有交代同一步内事件的顺序。",
             reply="M001", thread="M001", kind="补证", alias="paper-003@inherit",
             specialty="论文协议与实现对照", sources=["S002"]),
        post(5, "T001", 29, "这可以解释差值。还要确认两份实现是否使用同一时间戳。",
             reply="M003", thread="M001", kind="回应", **evidence),
        post(6, "T003", 2, "论文中的计算预算包含工具输出吗？", title="训练时读入的工具输出是否计入 token 预算？",
             category="文献核对", state="closed", thread="M006", lead="HH-002",
             changes=[dict(state="closed", author="研究者", reason="已核对附录定义。", at=at(28))]),
        post(7, "T001", 14, "先按任务簇划分，再固定生成预算。", category="方法讨论", thread="M007",
             title="怎样控制同一任务的多条轨迹带来的抽样偏差？", state="open"),
        post(8, "T002", 18, "两种实现给出了不同的动作序列。", category="复现与勘误",
             title="重放工具调用时，缓存命中会改变动作顺序吗？", thread="M008", state="open", lead="HH-002"),
        post(9, "研究者", 19, "请补充缓存键的构造规则。", thread="M008", reply="M008", kind="追问"),
        # A legacy thread with no thread IDs or title, in non-topological order.
        post(12, "研究者", 25, "需要保留全部随机种子。", reply="M011"),
        post(10, "Codex", 3, "随机种子的波动能否解释差异？\n第二段只应出现在正文。"),
        post(11, "T002", 4, "先核对每个种子的样本。", reply="M010"),
        post(13, "研究者", 9, "失效正文标记", valid=False, title="失效标题标记", state="closed", thread="M013"),
    ]
    return {"updated_at": at(30), "projects": [dict(
        id="P001", question="固定训练预算时，如何判断工具使用与推理轨迹中的经验能否迁移到未见过的研究任务？",
        status="running", messages=messages, tasks=tasks,
        leads=[dict(id="HH-001", title="超时计分口径"), dict(id="HH-002", title="工具输出的影响")],
        sources=[dict(id="S001", name="逐条重放记录"), dict(id="S002", name="评测协议附录")],
        events=[dict(type="topic-state", at=at(28), detail="M006 · closed")],
    )]}


COMMON = r"""
    const one = selector => main.querySelector(selector);
    const many = selector => [...main.querySelectorAll(selector)];
    const hashOf = anchor => new URLSearchParams(anchor.hash.slice(1));
    const follow = async anchor => {
      assert(anchor instanceof HTMLAnchorElement, "Missing navigation link");
      const changed = new Promise(resolve => window.addEventListener("hashchange", resolve, {once: true}));
      anchor.click();
      await changed;
    };
    const search = value => {
      const input = one(".forum-search");
      input.focus();
      input.value = value;
      input.dispatchEvent(new Event("input", {bubbles: true}));
    };
    const fits = () => {
      assert(document.documentElement.scrollWidth <= innerWidth, "Horizontal page overflow");
      assert(one(".forum-project h1").clientHeight < 35, "Project title displaced discussion");
    };
    go("forum");
"""


INDEX_CHECKS = COMMON + r"""
    const threads = () => many(".topic-title").map(a => hashOf(a).get("thread")).join(",");
    assert(threads() === "M001,M006,M010,M008,M007,M013", "Wrong activity order or legacy grouping");
    assert(!one(".message") && !main.textContent.includes("延迟写入"), "Index expanded posts");
    assert(!main.textContent.includes("失效标题标记"), "Invalid title exposed");
    assert(!main.textContent.includes("第二段"), "Legacy title used the whole body");
    shows("实证观察", "文献核对", "方法讨论", "复现与勘误", "随机种子的波动能否解释差异？",
      "署名中的模型为请求型号，实报状态见研究分工", "@inherit 仅表示继承主会话");
    const firstRow = one(".topic-row");
    const people = [...firstRow.querySelectorAll(".author-mark")].map(el => el.getAttribute("aria-label"));
    assert(people.length === 4 && people.includes("paper-003@inherit T003")
      && people.includes("redteam-001@gpt-6.3-astra T001"), "Participants lost aliases or weren't deduplicated");
    assert(firstRow.querySelector(".reply-count").textContent === "4", "Status actions counted as replies");
    assert(Date.parse(many(".topic-activity")[1].dateTime) === Date.parse(study.events[0].at),
      "Status change omitted from activity");
    assert(!one("button,textarea,form,[contenteditable]"), "Unexpected writer");
    fits();
    await follow(firstRow.querySelector(".reply-count"));
    assert(one(".reply[data-target]")?.textContent.includes("M005"), "Count missed the last comment");
    await follow(one(".forum-back"));

    await follow(one('.topic-filters a[href*="state=closed"]'));
    assert(threads() === "M006,M013", "Closed filter");
    search("失效正文标记");
    assert(!one(".topic-row"), "Invalid body was searchable");
    search("");
    await follow(one('.topic-filters a[href*="state=open"]'));
    assert(threads() === "M001,M010,M008,M007", "Open filter");
    search("延迟写入 REPLICA-002");
    assert(threads() === "M001", "Search across aliases and comments");
    const input = one(".forum-search");
    input.setSelectionRange(2, 2);
    input.dispatchEvent(new CompositionEvent("compositionstart"));
    study.tasks[0].alias = "revised-001@inherit";
    await poll();
    assert(input.isConnected, "Polling interrupted input composition");
    input.dispatchEvent(new CompositionEvent("compositionend"));
    assert(document.activeElement === one(".forum-search") && one(".forum-search").selectionStart === 2,
      "Polling dropped the search cursor");
    assert(one('.author-mark[title="revised-001@inherit T001"]'), "Refresh missed participant change");
    assert(threads() === "M001", "Polling reset the search");
    await follow(one(".topic-title"));
    assert(one(".main-post") && !one(".topic-list"), "Failed to open topic");
    await follow(one(".forum-back"));
    assert(one(".forum-search").value === "延迟写入 REPLICA-002" && threads() === "M001", "Return lost filter");
    search("不存在的内容");
    shows("没有符合搜索条件的主题");
    search("实证观察");
    assert(threads() === "M001", "Category search");
    go("forum", {lead:"HH-002"});
    assert(threads() === "M006,M008", "Lead filter");
    await follow(one(".topic-title"));
    await follow(one(".forum-back"));
    assert(threads() === "M006,M008", "Back lost lead");
    go("timeline");
    shows("变更主题状态", "已关闭");
    await follow(one('.event a[href*="message=M006"]'));
    shows("已核对附录定义。", "暂无评论");
"""

DETAIL_CHECKS = COMMON + r"""
    await follow(one(".topic-title"));
    await Promise.resolve();
    assert(many(".main-post").length === 1 && many(".reply").length === 4, "Post/comment split");
    const labels = many(".reply .post-heading .forum-tag").map(el => el.textContent);
    assert(labels.join() === "质疑,补证,复算,回应", "Comments not in chronological order");
    assert(many(".topic-change").length === 2, "Missing changes");
    shows("关闭主题", "重新开启主题", "已定位到计数差异", "补入独立重放记录", "paper-003@inherit",
      "论文协议与实现对照", "反例与统计口径", "独立复算与实验复现", "第 4 楼", "回复 第 1 楼");
    assert(!main.textContent.includes("reader-003@gpt-6-luna"), "Message alias lost to current task alias");
    assert(!main.textContent.includes("缓存命中"), "Unrelated topic shown");
    assert(one(".main-post .hh-inline .katex") && one(".main-post .hh-block .katex"), "Math not rendered");
    assert(one(".main-post pre code")?.textContent.includes('r["status"]') &&
      one(".main-post p code")?.textContent === "timeout", "Code formatting");
    assert(one('.main-post a[href*="source=S001"]') && one('.main-post a[href*="lead=HH-001"]'),
      "Missing trace links");
    assert(one(".post-refs").textContent.includes("v2"), "Missing lead version");
    fits();

    go("forum", {message:"M003"});
    assert(one(".reply[data-target]")?.textContent.includes("五条轨迹"), "Reply anchor");
    await follow(one(".reply[data-target] .reply-to a"));
    assert(one(".reply[data-target]")?.textContent.includes("质疑"), "Reply to a specific floor");
    await follow(one(".reply[data-target] .reply-to a"));
    assert(one(".main-post[data-target]"), "Reply to root");
    await follow(one('.reply a[href*="task=T001"]'));
    const task = one(".task[data-target]");
    assert(task?.textContent.includes("redteam-001@gpt-6.3-astra") && task.textContent.includes("自主研究者")
      && task.textContent.includes("反例与统计口径"), "Task identity lost");
    go("forum", {message:"M012"});
    shows("随机种子的波动能否解释差异？", "第二段只应出现在正文", "需要保留全部随机种子");
    assert(many(".reply").length === 2 && one(".reply[data-target]"), "Legacy reply chain");
    go("forum", {message:"M013"});
    assert(!main.textContent.includes("失效正文标记") && !main.textContent.includes("失效标题标记"), "Invalid post leaked");
    go("forum", {message:"M444"});
    shows("找不到该主题或消息");
    await follow(one(".forum-back"));
    assert(one(".topic-list"), "No recovery from missing post");
"""


EDGE_CHECKS = COMMON + r"""
    const alias = "long-" + "a".repeat(90) + "@inherit";
    const body = "旧帖标题\n<img src=x onerror=alert(1)>\n\n```js\n" + "w".repeat(150) + "\n```";
    study.messages = [{author:"T001", alias, body, specialty:"专".repeat(200), at:study.messages[0].at}];
    await poll();
    shows("旧帖标题", alias);
    assert(!one(".topic-summary .identifier:not(.forum-author *)"), "Invented a historical message ID");
    fits();
    await follow(one(".topic-title"));
    shows("旧帖标题", alias, "<img src=x onerror=alert(1)>", "暂无评论");
    assert(!one(".main-post img") && !one(".main-post .forum-tag"), "Injected HTML or invented label");
    assert(one(".specialty").textContent.length < 90 && one(".specialty").textContent.endsWith("…"), "Long bio");
    assert(one("pre").scrollWidth > one("pre").clientWidth, "Long code failed to scroll locally");
    fits();
    study.messages = [];
    await poll();
    await follow(one(".forum-back"));
    shows("此处暂无讨论主题");
    fixture.projects.push({...study, id:"P002", question:"第二个项目",
      messages:[{author:"研究者", body:"另一项讨论", at:fixture.updated_at}]});
    await poll();
    const secondProject = document.querySelector('.project-link[href*="project=P002"]');
    assert(secondProject.offsetWidth, "Project switcher hidden");
    await follow(secondProject);
    await follow(one('.section-nav a[href*="view=forum"]'));
    shows("另一项讨论");
    assert(!one(".forum-note") && !one(".topic-summary .identifier"), "Invented alias or ID");
    fits();
"""


class ForumBoardTests(board.BoardBrowserCase):
    def run_discussion(self, checks, width):
        with tempfile.TemporaryDirectory() as directory:
            self.check_board(Path(directory), "P001", discussion(), checks, width=width)

    def test_topic_index_search_and_filters(self):
        self.run_discussion(INDEX_CHECKS, 1320)

    def test_paper_and_comment_deep_links(self):
        self.run_discussion(DETAIL_CHECKS, 375)

    def test_missing_legacy_id_and_long_untrusted_content(self):
        self.run_discussion(EDGE_CHECKS, 340)


if __name__ == "__main__":
    unittest.main()
