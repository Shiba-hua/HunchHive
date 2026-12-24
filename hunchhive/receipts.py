"""Confirm the inputs and returns underlying a decision without invoking a model."""
from __future__ import annotations

from .store import digest, load_record, require
from . import evidence


def binding(project, task):
    keys = ("id", "role", "model", "lead", "version", "started_at", "sources", "job",
            "prompt", "code_version", "screened")
    if "backend" in task:
        keys += ("backend", "nonce", "fork_context", "tool_policy", "timeout")
        if "calls" in task:
            keys += ("calls", "follow_digest")
        if "driver_digest" in task:
            keys += ("driver_digest",)
        if "live" in task:
            keys += ("live",)
    return digest([project, {key:task.get(key) for key in keys}])


def _read(store, project, task, name):
    key = task.get(name)
    tid = task["id"]
    require(key and key in project["blobs"], f"{tid} 缺少已登记的 {name} 快照")
    try:
        return store.load(key)
    except (OSError, ValueError) as exc:
        raise ValueError(f"{tid} 的 {name} 快照缺失或已改变 · {key[:12]}") from exc


def check_input(store, project, task):
    """The immutable parts of a task were recorded before the call."""
    tid = task["id"]
    prompt = _read(store, project, task, "prompt")
    if task["role"] == "external":
        request = task.get("request", {})
        scope = request.get("scope", {})
        require(task.get("consent") == digest(request) and task.get("prompt") == request.get("packet_sha256")
                and scope.get("project") == project["id"] and scope.get("lead") == task.get("lead")
                and scope.get("version") == task.get("version") and request.get("invocations") == 1,
                f"{tid} 外审批准关联不符")
        return
    j = task["job"]
    require(all(task[k] == j.get(k) for k in ("lead", "version", "model", "role")), f"{tid} 派工与任务不符")
    if "request_binding" in task:
        require(task["request_binding"] == binding(project["id"], task), f"{tid} 派工快照关联不符")
    require(bool(prompt), f"{tid} 派工内容为空")


def _check_completed(store, p, t, *, historical=False):
    tid = t["id"]
    require(t.get("status") == "complete" and (historical or t.get("valid")), f"{tid} 上游工作未完成或已失效")
    check_input(store, p, t)
    if "result_binding" in t:
        require(t["result_binding"] == digest([t.get("request_binding"), t.get("receipt"),
                                               t.get("thread")]), f"{tid} 回执与派工不符")
    receipt = load_record(_read(store,p,t,"receipt"))
    require(isinstance(receipt,dict) and receipt.get("status") == "complete", f"{tid} 缺少有效回执")
    if t["role"] == "external":
        require(receipt.get("id") == tid and receipt.get("provider") == t["model"], f"{tid} 外审回执不符")
        return receipt
    require(t.get("thread") and receipt.get("thread") == t["thread"] and
            receipt.get("requested_model") == t["model"] and
            receipt.get("actual_model") == t.get("actual_model") and
            t.get("actual_model") in (None,t["model"]) and
            (not t["job"].get("require_identity") or t.get("actual_model") is not None),
            f"{tid} 模型或上下文标识不符")
    require("answer" in t and digest(receipt.get("result")) == digest(t["answer"]),
            f"{tid} 账本意见和原始回执不符")
    if t["role"] == "researcher":
        require(t.get("alias") == t.get("member_name",t["id"]) + "@" + t["model"] and
                t.get("specialty")==t["answer"].get("specialty"), "成员署名或模型标识不符")
    if t.get("backend") == "desktop" or receipt.get("backend") == "desktop":
        from .desktop import confirm
        confirm(store, p, t, receipt)
    return receipt


def dependencies(store, p, *, tasks=(), messages=()):
    """Follow actual parent tasks and forwarded messages. Never require unrelated blobs."""
    work = list(tasks)
    posts = list(messages)
    by_msg = {s["id"]:s for s in p.get("messages", ())}
    seen, read = {}, set()
    while posts or work:
        if posts:
            mid = posts.pop()
            if mid in read:
                continue
            read.add(mid)
            msg = by_msg.get(mid)
            require(msg and msg.get("valid"), f"{mid} 无效的讨论记录")
            if msg.get("live"):
                from .community import validate_live
                validate_live(store,p,msg)
            elif msg["author"] in p["tasks"]:
                work.append(msg["author"])
            if msg.get("reply"):
                posts.append(msg["reply"])
            continue
        tid = work.pop()
        if tid in seen:
            continue
        t = p["tasks"].get(tid)
        require(t and t["id"] == tid, f"{tid} 未登记的上游工作")
        seen[tid] = _check_completed(store,p,t)
        job = t.get("job", {})
        posts.extend(job.get("messages", []))
        posts.extend(t.get("read_posts", []))
        if "follow_up" in job:
            posts.append(job["follow_up"])
        work.extend(job.get("parents", []))
        work.extend(t.get("screened", []))
    return seen


def job_inputs(store, project, job):
    work = list(job.get("parents", []))
    if job.get("lead") in project["leads"]:
        lead = project["leads"][job["lead"]]
        work.extend(lead.get("origin", []))
        if job.get("blind_check"):
            work.extend(g["task"] for g in lead["grades"])
    messages = list(job.get("messages", []))
    if "follow_up" in job:
        messages.append(job["follow_up"])
    return dependencies(store, project, tasks=work, messages=messages)


def _check_history(store, p, lead):
    """Authenticate a past objection, not its validity as current research input."""
    from .revisions import prior, dispositions
    if not lead.get("history"):
        return
    relevant = {i["key"] for i in prior(lead)} | set(dispositions(lead))
    for old in lead["history"]:
        for r in old["reviews"]:
            if r["task"] not in relevant:
                continue
            task = p["tasks"].get(r["task"])
            require(task and task["lead"] == lead["id"] and task["version"] == old["version"]
                    and task["role"] == r["role"], "旧版复核与线索不符")
            data = _check_completed(store, p, task, historical=True)
            require(digest(data.get("result")) == digest(r["answer"]), "旧版异议与回执不符")
        for r in old["external"]:
            if r.get("status") != "complete" or r.get("mode") != "bridge":
                continue
            task = p["tasks"].get(r["id"])
            require(task and task["lead"] == lead["id"] and task["version"] == old["version"]
                    and task["role"] == "external", "旧版外审与线索不符")
            data = _check_completed(store, p, task, historical=True)
            require(data.get("review_id") == r["review_id"] and data.get("text") == r.get("text"),
                    "旧版外审与回执不符")


def confirm(store, p, lead):
    from .roles import REVIEW
    _check_history(store, p, lead)
    tasks = set(lead.get("origin", []))
    reviews = {r["task"]:r for r in lead["reviews"]}
    expected = {t["id"] for t in p["tasks"].values()
                if t.get("lead") == lead["id"] and t.get("version") == lead["version"]
                and t["status"] == "complete" and t["role"] in REVIEW}
    require(len(reviews) == len(lead["reviews"]) and set(reviews) == expected,
            "核查清单与已完成任务不符，不能忽略旧案复查或其他核查")
    tasks.update(reviews)
    tasks.update(g["task"] for g in lead["grades"])
    tasks.update(r["id"] for r in lead["external"] if r.get("mode")=="bridge" and r.get("status")=="complete")
    raw = dependencies(store,p,tasks=tasks)
    threads = set()
    for tid,r in reviews.items():
        t = p["tasks"][tid]
        require(t["lead"] == lead["id"] and t["version"] == lead["version"] == r["version"] and
                t["role"] == r["role"] and
                r.get("blind_check",False) == t["job"].get("blind_check",False) and
                r.get("sources",t["sources"]) == t["sources"] and
                digest(r["answer"]) == digest(raw[tid].get("result")),
                f"{tid} 评审与本版线索不符")
        if "manuscript" in r:
            require(r["manuscript"] == evidence.manuscript(lead), f"{tid} 待审稿件有变化")
        require(t["thread"] not in threads, f"{tid} 复核上下文重复")
        threads.add(t["thread"])
        if t["role"] == "re-measurer" and "comparison" in r:
            require(evidence.compare(lead, t["answer"], t["sources"]) == r["comparison"],
                    f"{tid} 复测比较记录不符")
    grade_ids = set()
    for grade in lead["grades"]:
        tid = grade["task"]
        result = raw[tid]["result"]
        require(tid not in grade_ids and tid in reviews and reviews[tid]["role"] == "mock-grader" and
                all(grade[k] == result[k] for k in ("summary","scientific","technical","probability","verdict"))
                and grade["score"] == max(result["scientific"],result["technical"]), f"{tid} 评分与回执不符")
        grade_ids.add(tid)
    for r in lead["external"]:
        if r.get("mode")=="bridge" and r.get("status")=="complete":
            row = raw[r["id"]]
            require(row.get("review_id")==r["review_id"] and row.get("text")==r.get("text"),
                    "外部意见不对应原始回执")
