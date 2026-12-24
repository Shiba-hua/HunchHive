"""Synthetic public commissions in the offline browser harness. No live agents or server."""
from pathlib import Path
import tempfile
import unittest

if __package__:
    from . import test_forum_board as forum
else:
    import test_forum_board as forum


def commission():
    def at(minute):
        return f"2026-04-18T09:{minute:02d}:00+08:00"

    def message(n, author, body, **fields):
        mid = f"M{n:03d}"
        return dict(id=mid, thread=mid, author=author, at=at(n), body=body, valid=True) | fields

    question = "两份合成记录用了相同的时钟，为什么按分钟汇总时，少数读数落进了相邻的时间段？"
    body = question + r"""

已有想法（可质疑）
我怀疑是先取整再分组造成的。令 \(t_i\) 表示第 \(i\) 个读数的原始时刻。

希望收到的成果
请列出可复算的反例，说明两种处理顺序分别适用于什么条件。

调查上限
{"max_workers": 3, "max_calls": 6, "max_minutes": 20}

后续验证条件
{"gpus": 0, "hours": 2}"""
    members = [
        dict(id="T0001", alias="松鸦-001@demo-a", requested_model="demo-a",
             actual_model="demo-b", identity="mismatch", status="complete"),
        dict(id="T0002", alias="松鸦-002@inherit", requested_model="inherit", status="running"),
    ]
    messages = [
        message(1, "研究者", body, title="[Help] 怎样判断时间分组有没有改变原始计数？",
                opening=True, category="研究委托"),
        message(2, "T0001", "能否先看跨分钟的两条记录？", thread="M001", reply="M001", live=True),
        message(3, "T0002", "相邻两条记录分别位于边界前后。", title="取整是否改变了边界样本的分组？",
                category="复算", related="M001", live=True, submission=True,
                screening=dict(decision="advance", reason="已复核边界样本，值得继续调查。",
                               lead="HH-001", version=2, at=at(22))),
        message(4, "T0001", "时钟精度会影响复算。", title="记录时钟的分辨率是多少？",
                related="M003", live=True, state="closed"),
        message(5, "T0001", "按原始精度复算后，差值仍在。", thread="M003", reply="M003", live=True),
        message(6, "T0001", "这里有一份分组对照。", title="重复计数是否都来自同一个时段？",
                related="M001", category="数据核对", submission=True),
    ]
    return dict(updated_at=at(25), projects=[dict(
        id="P001", status="running", question=question, messages=messages,
        tasks=[dict(t, role="researcher", backend="desktop") for t in members],
        leads=[dict(id="HH-001", version=2, title="跨分钟的边界样本")], sources=[],
        events=[dict(type="post", detail="M001 · 研究者", at=at(1)),
                dict(type="screen", detail="M003 · advance", at=at(22))],
    )])


INDEX = forum.COMMON + r"""
    const threads = () => many(".topic-title").map(a => hashOf(a).get("thread")).join(",");
    const countShown = () => one(".topic-filters [aria-current] span").textContent;
    assert(threads() === "M001,M003,M006,M004", "Pin or screening activity order");
    assert(one(".opening .topic-title").textContent === first.title, "Commission title was rewritten");
    assert(one(".opening .forum-author").textContent === first.author, "Lost commissioning author");
    assert(one(".opening .reply-count").textContent === "1", "Related topics counted as comments");
    assert(many(".topic-pin").length === 1 && countShown() === "4", "Duplicate pin");
    assert(!main.textContent.includes(study.question), "Full commission above the index");
    assert(many(".topic-activity")[1].dateTime === new Date(study.messages[2].screening.at).toISOString(),
      "Screening time missing");
    fits();

    await follow(one('.topic-filters [href*="state=closed"]'));
    assert(threads() === "M001,M004" && countShown() === "1", "Pin distorted closed counts");
    await follow(one(".opening .topic-title"));
    assert(one(".topic-heading h2").textContent === first.title, "Wrong opening topic");
    assert(one(".main-post .post-body").textContent.includes(study.question), "Missing original question");
    assert(many(".main-post .commission-label").length === 4, "Commission sections not distinguished");
    shows("我怀疑是先取整再分组造成的", "请列出可复算的反例", "max_minutes", '"hours": 2');
    shows("并发成员", "6 次", "20 分钟", "2 小时", "查看原始额度");
    assert(many(".commission-budget details:not([open])").length === 2, "Budget JSON must start collapsed");
    assert(one(".reply .post-live") && !one(".main-post .post-live"), "Live attribution");
    assert(many(".related-topics a").length === 2 && many(".reply").length === 1, "Wrong backlinks");
    await follow(one('.related-topics [href*="thread=M003"]'));
    shows("相邻两条记录", "工作中发言", "研究线索提交", "初筛通过", "已复核边界样本，值得继续调查。");
    assert(!main.textContent.includes(study.question), "Opening body displaced another topic");
    await follow(one('.related-topics [href*="thread=M004"]'));
    await follow(one(".topic-origin"));
    assert(one(".topic-heading h2").textContent === study.messages[2].title, "Non-opening parent lost");
    await follow(one(".topic-origin"));
    await follow(one(".forum-back"));
    assert(threads() === "M001,M004", "Back lost filter after related navigation");
    go("forum", {lead:"HH-001"});
    search("初筛通过 已复核");
    assert(threads() === "M001,M003" && countShown() === "1", "Screening not searchable by lead or reason");
    await follow(one(".topic-origin"));
    await follow(one(".forum-back"));
    assert(one(".forum-search").value === "初筛通过 已复核" && threads() === "M001,M003", "Lost query");
    search("无此内容");
    assert(threads() === "M001" && countShown() === "0", "Extra pin counted as a match");
    shows("没有符合搜索条件的主题");
    for (const view of ["overview", "leads", "team", "timeline", "evidence"]) {
      go(view);
      assert(!main.textContent.includes(study.question) && one("h1").textContent === first.title,
        "Expanded commission on " + view);
      assert(document.querySelector(".project-name").textContent === first.title, "Full question in sidebar");
    }
    first.title = "研究者修订过的委托标题";
    await poll();
    shows(first.title);
    delete first.opening;
    go("forum");
    await poll();
    assert(!one(".topic-pin") && threads() === "M003,M006,M004,M001", "Pinned a legacy M001");
"""


SCREENING = forum.COMMON + r"""
    go("timeline");
    shows("研究线索初筛", "M003 · 初筛通过");
    await follow(one('.event a[href*="message=M003"]'));
    const post = study.messages[2];
    const record = () => one(".main-post .post-screening");
    assert(record().querySelector("time").dateTime === new Date(post.screening.at).toISOString(), "Missing time");
    assert(record().textContent.includes("v2"), "Missing screening version");
    await follow(record().querySelector("a"));
    shows("跨分钟的边界样本");
    await follow(one(".claim .quiet-link"));
    assert(many(".topic-title").length === 2 && one(".topic-origin"), "Missing lead discussion");
    await follow(many(".topic-title")[1]);
    for (const [decision, label] of [["advance","初筛通过"], ["hold","初筛暂缓"], ["reject","初筛未入选"]]) {
      post.screening = {decision, reason: "理由 " + decision, at:fixture.updated_at};
      await poll();
      assert(record().textContent.includes(label) && record().textContent.includes(post.screening.reason),
        "Stale decision " + decision);
      assert(!record().querySelector("a"), "Invented screening destination");
    }
    post.screening.lead = "HH-099";
    await poll();
    assert(!record().querySelector("a") && record().textContent.includes("HH-099"), "Dangling lead link");
    post.screening = {decision:"merge", reason:"同一组记录。", target:"M006", root:"M006", at:fixture.updated_at};
    await poll();
    shows("初筛合并", "并入 M006");
    assert(record().querySelectorAll("a").length === 1, "Merge link repeated");
    await follow(record().querySelector("a"));
    shows("这里有一份分组对照。");
    assert(one(".post-submission") && !record() && !one(".post-live"), "Inferred decision or live status");
    go("forum", {thread:"M003"});
    post.valid = false;
    await poll();
    assert(!record() && !one(".main-post .post-live, .main-post .post-submission, .topic-origin"),
      "Stale invalid submission");
    go("forum");
    search("同一组记录");
    shows("没有符合搜索条件的主题");
"""


PRIVACY = forum.COMMON + r"""
    const marker = "只供收件人核对的合成标记";
    const message = {title:marker, body:marker, author:"T0001", related:"M001", live:true, at:fixture.updated_at};
    study.mailbox = [{...message, recipient:"T0002"}];
    first.changes = [{private:true, state:"closed", reason:marker, at:fixture.updated_at}];
    second.screening = {private:true, decision:"hold", reason:marker, at:fixture.updated_at};
    study.messages.push({...message, mail:"D001", from:"T0001", kind:"invite"},
      {...message, id:"M094", reply:"M093"}, {...message, id:"M095", reply:"D001"},
      {...message, id:"M090", private:true}, {...message, id:"M091", recipient:"T0002"},
      {...message, id:"M092", visibility:"private", reply:"M001", thread:"M001"},
      {...message, id:"M093", reply:"M090", thread:"M090"});
    study.events.push({type:"private", detail:marker, at:fixture.updated_at},
      {type:"post", detail:"M090 · " + marker, at:fixture.updated_at},
      {type:"post", detail:"M094 · " + marker, at:fixture.updated_at});
    await poll();
    const clean = () => assert(!main.innerHTML.includes(marker) && !document.title.includes(marker),
      "Private content reached the page");
    clean();
    search(marker);
    shows("没有符合搜索条件的主题");
    search("");
    assert(many(".topic-title").length === 4 && one(".reply-count").textContent === "1", "Private activity counted");
    await follow(one(".topic-title"));
    clean();
    assert(many(".related-topics a").length === 2, "Private backlinks");
    for (const id of ["M090","M091","M092","M093","M094","M095"]) {
      go("forum", {message:id});
      shows("找不到该主题或消息");
      clean();
    }
    for (const view of ["timeline", "overview", "team"]) {
      go(view);
      clean();
    }
"""


RELATED = forum.COMMON + r"""
    go("forum", {thread:"M001"});
    for (let n = 10; n < 16; n++) {
      const id = "M0" + n;
      study.messages.push({id, thread:id, title:"核对第 " + n + " 组", author:"T0002",
        body:"独立讨论", related:"M001", at:fixture.updated_at});
    }
    await poll();
    const nav = () => one(".related-topics");
    assert(many(".related-topics > a").length === 3 && !nav().querySelector("details").open,
      "Related topics pushed comments off the page");
    assert(many(".related-topics a").length === 8 && many(".reply").length === 1, "Lost discussion");
    nav().querySelector("summary").click();
    study.messages.at(-1).title = "更新后的关联主题";
    await poll();
    assert(nav().querySelector("details").open, "Refresh collapsed related topics");
    assert(nav().textContent.includes("更新后的关联主题"), "Stale backlink");
    await follow(one(".more-topics a"));
    shows("独立讨论");
    await follow(one(".topic-origin"));
    assert(nav().querySelector("details").open, "Returning collapsed related topics");
    fits();
"""


READING = forum.COMMON + r"""
    const sum = Array.from({length:70}, (_, i) => "x_{" + i + "}").join("+");
    const line = "聚合记录" + "a".repeat(200);
    study.tasks[1].alias = "松鸦-011@inherit";
    for (const n of [101, 128]) {
      const author = "T0" + n;
      study.tasks.push({...study.tasks[1], id:author, alias:"松鸦-" + n + "@inherit"});
      study.messages.push({...study.messages[4], author, id:"M" + n});
    }
    first.body += "\n\n**逐条复算。** " + "这里保留完整的中文说明。".repeat(20)
      + "\\(" + sum + "\\)\n\n\\[\n" + sum + "\n\\]\n\n~~~python\n" + line + "\n~~~";
    await poll();
    fits();
    const marks = many(".topic-row:nth-child(2) .author-mark");
    assert(marks.length === 4 && new Set(marks.map(el => el.textContent)).size === 4, "Ambiguous serials");
    for (const el of marks) {
      const text = document.createRange();
      text.selectNodeContents(el);
      assert(text.getClientRects().length === 1 && el.scrollWidth <= el.clientWidth, "Wrapped participant mark");
    }
    await follow(one(".topic-title"));
    await Promise.resolve();
    fits();
    assert(one(".main-post strong") && one(".main-post .hh-inline .katex"), "Missing prose or math");
    for (const selector of [".hh-block", "pre"]) {
      const box = one(".main-post " + selector);
      assert(box.scrollWidth > box.clientWidth, "Long content did not scroll locally " + selector);
    }
    assert(one("pre code").textContent === line, "Code truncated");
    go("forum", {thread:"M003"});
    shows("松鸦-001@demo-a", "松鸦-011@inherit", "工作中发言");
    assert(!main.textContent.includes("demo-b"), "Observed model replaced requested suffix");
    assert(one(".main-post .author-mark").textContent !== one(".reply .author-mark").textContent, "Namesakes");
    fits();
    await follow(one('.reply a[href*="task=T0001"]'));
    const task = one(".task[data-target]");
    assert(task.textContent.includes("松鸦-001@demo-a") && task.textContent.includes("模型不符")
      && task.textContent.includes("实际模型 demo-b"), "Lost task identity");
    shows("松鸦-011@inherit", "请求模型 继承主会话", "实际模型 未核实");
    assert(document.documentElement.scrollWidth <= innerWidth, "Team overflow");
"""


class CommissionBoardTests(forum.board.BoardBrowserCase):
    def run_commission(self, checks, width):
        with tempfile.TemporaryDirectory() as directory:
            self.check_board(Path(directory), "P001", commission(), checks, width=width)

    def test_pinned_opening_filters_and_cross_topic_links(self):
        self.run_commission(INDEX, 1280)

    def test_screening_refresh_and_existing_lead(self):
        self.run_commission(SCREENING, 375)

    def test_private_material_is_not_browsable(self):
        self.run_commission(PRIVACY, 1040)

    def test_many_related_topics_survive_refresh(self):
        self.run_commission(RELATED, 340)

    def test_long_text_math_code_and_namesakes(self):
        for width in (320, 1320):
            with self.subTest(width=width):
                self.run_commission(READING, width)


if __name__ == "__main__":
    unittest.main()
