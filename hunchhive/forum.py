"""A shared, project-local forum. Topic closure never decides research merit."""
from __future__ import annotations

import re
import unicodedata
from .store import now, require, schema, string


def inputs(task):
    """Start packet plus public documents actually opened during a live investigation."""
    return sorted(set(task["sources"]).union(task.get("live_sources", ())))


def _title(body):
    line = next((s.strip() for s in body.splitlines() if s.strip()), "")
    line = re.split(r"(?<=[。！？])", line, maxsplit=1)[0]
    return line if len(line) <= 60 else line[:59] + "…"


def root(p, mid):
    index = {m["id"]: m for m in p["messages"]}
    seen = set()
    while True:
        require(mid in index and mid not in seen, "讨论编号无效或回复关系不完整")
        seen.add(mid)
        entry = index[mid]
        if not entry.get("reply"):
            return entry
        mid = entry["reply"]


def valid(p, m):
    if not m["valid"]:
        return False
    if m.get("lead"):
        lead = p["leads"].get(m["lead"])
        if not lead or lead["version"] != m["version"] or lead["status"] == "invalid":
            return False
    return True


def messages(p):
    """Project old flat records into threads without rewriting any old ledger events."""
    result, seen = [], {}
    for row in p["messages"]:
        mid = row["id"]
        reply = row.get("reply")
        parent = seen.get(reply)
        thread = parent["thread"] if parent else mid
        ok = row["valid"] and (not reply or (parent is not None and parent["valid"]))
        m = {k: row.get(k) for k in ("id", "author", "reply", "at", "sources", "lead", "version")}
        m.update(thread=thread, valid=ok, body=row["body"] if ok else "本条引用的材料已失效，保留记录供复查。")
        m.update(
            {k: row[k] for k in ("live", "opening", "related", "submission", "screening") if k in row and ok}
        )
        task = p["tasks"].get(row["author"], {})
        if ok and task.get("alias"):
            m["alias"] = task["alias"]
            m["specialty"] = task.get("specialty")
        if not reply:
            m.update(
                title=(row.get("title") or _title(m["body"])) if ok else "已失效的讨论",
                category=row.get("category", "研究讨论") if ok else "研究讨论",
                state=row.get("state", "open"),
                changes=row.get("changes", []) if ok else [],
            )
        elif ok and row.get("kind"):
            m["kind"] = row["kind"]
        seen[mid] = m
        result.append(m)
    return result


def browse(p, mid=None):
    groups = {}
    for m in messages(p):
        if m["id"] == m["thread"]:
            groups[m["thread"]] = dict(topic=m, comments=[])
        else:
            groups[m["thread"]]["comments"].append(m)
    if mid is not None:
        return groups[root(p, mid)["id"]]
    items = []
    for group in groups.values():
        t, comments = group["topic"], group["comments"]
        updated = max([t["at"]] + [c["at"] for c in comments] + [c["at"] for c in t["changes"]])
        item = {
            k: t[k] for k in ("id", "title", "category", "state", "author", "lead", "version", "at", "valid")
        }
        item.update(
            replies=len(comments),
            updated_at=updated,
            participants=list(dict.fromkeys(c.get("alias", c["author"]) for c in [t, *comments])),
        )
        items.append(item)
    return sorted(
        items, key=lambda m: (m["id"] == p.get("community", {}).get("opening"), m["updated_at"]), reverse=True
    )


def fields(p, mid, body, reply, title, category, kind):
    if reply is not None:
        require(title is None and category is None, "评论沿用主帖标题和分类")
        first = root(p, reply)
        require(valid(p, first) and first.get("state", "open") == "open", "主题已关闭、失效或对应旧版本")
        return dict(thread=first["id"], kind=string(kind, "评论性质", 32) if kind is not None else "评论")
    require(kind is None, "主帖使用分类，评论使用性质")
    return dict(
        thread=mid,
        title=string(title, "题目", 200) if title is not None else _title(body),
        category=string(category, "分类", 40) if category is not None else "研究讨论",
        changes=[],
        state="open",
    )


def change(store, pid, mid, action, reason, *, human=False):
    require(type(human) is bool and action in ("close", "reopen"), "无效的讨论操作")
    with store.transaction() as db:
        p = store.read(db, pid)
        if not human:
            from .engine import require_time
            require_time(p)
        m = root(p, mid)
        require(m["id"] == mid, "请使用主帖编号")
        state = "open" if action == "reopen" else "closed"
        require(m.get("state", "open") != state, "主题已经处于该状态")
        require(valid(p, m), "失效或已换版的讨论只能回查")
        changes = m.setdefault("changes", [])
        if changes and changes[-1]["author"] == "研究者" and action == "reopen":
            require(human, "研究者关闭的讨论须由研究者明确重开")
        m["state"] = state
        changes.append(
            dict(state=state, reason=string(reason, "处理理由"), at=now(), author="研究者" if human else "Codex")
        )
        store.save(db, p, "topic-state", f"{mid} · {state}")
        return {"thread": mid, "state": state}


def recent(p, job):
    """Freeze recent public discussion at dispatch. Do not expand a post into every source file."""
    if job["role"] == "researcher":
        # Include sibling comments, not just the branch containing the latest reply.
        shared = []
        eligible = set()
        for m in p["messages"]:
            if m["id"] == job.get("follow_up") or not valid(p, m):
                continue
            if m.get("reply") and m["reply"] not in eligible:
                continue
            if (not m.get("opening") and m.get("state", "open") != "open") or any(
                p["sources"][sid]["access"] != "public" or p["sources"][sid]["status"] != "active"
                for sid in m["sources"]
            ):
                continue
            eligible.add(m["id"])
            shared.append(m["id"])
        return shared
    tips, selected = set(), []
    by_id = {m["id"]: m for m in p["messages"]}
    deferred = job.get("follow_up")
    for note in reversed(p["messages"]):
        if not valid(p, note) or note["id"] == deferred:
            continue
        first = root(p, note["id"])
        if first.get("state", "open") != "open" or not valid(p, first):
            continue
        if first["id"] == deferred or first["id"] in tips:
            continue
        chain = []
        while note:
            if note["id"] == deferred or not valid(p, note):
                chain = []
                break
            if any(
                p["sources"][sid]["access"] != "public" or p["sources"][sid]["status"] != "active"
                for sid in note["sources"]
            ):
                chain = []
                break
            chain.append(note["id"])
            note = by_id.get(note["reply"])
        if chain:
            tips.add(first["id"])
            selected.extend(chain)
        if len(tips) >= 5:
            break
    return list(reversed(selected))


def for_worker(p, note):
    first = root(p, note["id"])
    author = p["tasks"].get(note["author"], {})
    return dict(
        id=note["id"],
        thread=first["id"],
        title=first.get("title") or _title(first["body"]),
        state=first.get("state", "open"),
        author=author.get("alias", note["author"]),
        reply=note.get("reply"),
        kind=note.get("kind"),
        category=first.get("category"),
        body=note["body"],
        sources=note["sources"],
    )


def validate_author(answer):
    if "specialty" in answer:
        string(answer["specialty"], "自述方向", 160)
    require(isinstance(answer["posts"], list), "posts 须为数组")
    for note in answer["posts"]:
        if isinstance(note, dict) and "reply" in note:
            schema(note, "reply body", "kind")
            string(note["reply"], "被回复的帖子", 80)
            if "kind" in note:
                string(note["kind"], "评论性质", 32)
        else:
            schema(note, "title body", "category")
            string(note["title"], "帖子标题", 200)
            if "category" in note:
                string(note["category"], "分类", 40)
        string(note["body"], "帖子正文")


def host_name(nickname, fallback):
    if not isinstance(nickname, str):
        return fallback
    name = unicodedata.normalize("NFKC", nickname).strip()
    if (
        not name
        or len(name) > 200
        or "@" in name
        or any(unicodedata.category(c).startswith("C") for c in name)
    ):
        return fallback
    return name


def register_member(project, task, nickname):
    """Only Desktop supplies the name. Keep task IDs immutable if a later namesake arrives."""
    name = host_name(nickname, task["id"])
    task["host_name"] = name
    members = [v for v in project["tasks"].values() if v.get("host_name")]
    group = [v for v in members if v["host_name"].casefold() == name.casefold()]
    other = {v["member_name"].casefold() for v in members if v["host_name"].casefold() != name.casefold()}
    serial = 0
    for member in group:
        label = member["host_name"]
        if len(group) > 1 or label.casefold() in other:
            while True:
                serial += 1
                candidate = f"{label}-{serial:03d}"
                if candidate.casefold() not in other:
                    label = candidate
                    break
        member["member_name"] = label
        member["alias"] = label + "@" + member["model"]


def check_posts(p, t, answer):
    seen = set(t["job"].get("messages", [])) | set(t.get("read_posts", []))
    if t.get("continuation"):
        seen.add(t["job"]["follow_up"])
    for post in answer["posts"]:
        if "reply" in post:
            require(post["reply"] in seen, "不能评论没有收到的帖子")
            parent = next(m for m in p["messages"] if m["id"] == post["reply"])
            require(not parent["lead"] or not t["lead"] or parent["lead"] == t["lead"], "不能代另一条线索发表答复")


def publish(store, db, p, t):
    """Post only the exact words in a validated researcher reply. No commands in posts."""
    out = []
    for note in t["answer"]["posts"]:
        parent = note.get("reply")
        if parent:
            entry = root(p, parent)
            if not valid(p, entry) or entry.get("state", "open") != "open":
                out.append(dict(reply=parent, status="withheld"))
                continue
        forwarded = store._post_in(db, p, task=t["id"], authored=note, **note)
        out.append(dict(id=forwarded["id"], thread=forwarded["thread"], status="posted"))
    return out


def publication(p, job):
    """An optional, predeclared forwarding target for the final, validated summary."""
    spec = job.get("publish")
    if spec is None:
        return None
    if isinstance(spec, dict) and "reply" in spec:
        schema(spec, "reply", "kind")
        mid = string(spec["reply"], "回复编号", 80)
        first = root(p, mid)
        require(mid in job.get("messages", []) or mid == job.get("follow_up"), "评论必须回应本任务实际收到的帖子")
        require(valid(p, first) and first.get("state", "open") == "open", "只能回复有效的开放主题")
        require(not first["lead"] or not job.get("lead") or first["lead"] == job["lead"], "请核对关联线索")
        if "kind" in spec:
            string(spec["kind"], "评论性质", 32)
    else:
        schema(spec, "title", "category")
        string(spec["title"], "题目", 200)
        if "category" in spec:
            string(spec["category"], "分类", 40)
    return spec
