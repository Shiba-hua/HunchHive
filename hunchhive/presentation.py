"""Read projections. Neither the HTTP board nor an offline snapshot can mutate a project."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from datetime import datetime, timezone
import statistics
import tempfile

from .catalog import render_catalog
from . import evidence, forum, receipts, revisions, rights, selection, screening
from .engine import PRESENTABLE, _ids, _use, active, blockers, field, projects, usage
from .precision import browser_copy
from .store import dumps, now, require


def _review(r):
    a = r["answer"]
    grade = ""
    if "scientific" in a:
        grade = (f"科学 {a['scientific']} · 工具 {a['technical']} · "
                 f"取高 {max(a['scientific'], a['technical'])} · 成立概率估计 {a['probability']:.0%}。")
    if r["role"] == "re-measurer":
        results = r.get("comparison", [])
        labels = {"conflict":"数值冲突", "match":"同口径一致", "incomparable":"不可比"}
        grade = "独立复算，未登记可比的目标值。" if not results else "　".join(
            f"{c['metric']} · {labels[c['status']]} · 登记 {c['expected']}，复测 "
            f"{c['observed'] if c['observed'] is not None else '待核对'} {c['unit']}。"
            for c in results)
    if "novelty" in a:
        grade += f"文献分类 {a['novelty']}。"
    verdict = a["verdict"]
    if r["role"] == "re-measurer":
        verdict = ("challenge" if any(c["status"] == "conflict" for c in results) else
                   "uncertain" if not results or any(c["status"] == "incomparable" for c in results) else verdict)
    return {"role": r["role"], "task": r["task"], "verdict": verdict,
            "summary": f"{r['task']} · {grade}{a['summary']}"}


def _sort(lead):
    # Sorting only determines order of inspection. Never hide low or unrated observations.
    grades = lead["grades"]
    return (-(statistics.mean(g["score"] for g in grades) if grades else 0), lead["id"])


def _article(lead):
    if lead["card"] and lead["status"] != "invalid":
        return dict(lead["card"], status=lead["status"])
    return None


def _board_option(option):
    item = {k: option[k] for k in ("name", "gpus", "gpu_hours", "hours", "assets", "sufficient") if k in option}
    # Keep the recorded decimal spelling when a browser number would lose digits.
    for key in ("gpus", "gpu_hours", "hours"):
        value = item.get(key)
        if value is not None and (value > 2**53 - 1 or
                                  isinstance(value, Decimal) and Decimal(str(float(value))) != value):
            item[key] = str(value)
    return item


def _lead(lead, *, project=None, store=None, index=None):
    fields = ("id", "title", "claim", "status", "version", "evidence", "origin", "sources", "test", "rationale")
    item = {k: lead[k] for k in fields if k in lead}
    if "options" in lead:
        options = lead["options"]
        item["options"] = None if options is None else [_board_option(option) for option in options]
    resource_notes = list(lead["resources"]["reasons"])
    if lead.get("reason"):
        resource_notes.append(lead["reason"])
    notes = [lead.get("test"), lead.get("rationale"), *resource_notes]
    if lead.get("merged_into"):
        notes.insert(0, "已合并至 " + lead["merged_into"])
    item.update(merged_into=lead.get("merged_into"), card=_article(lead), reviews=[_review(r) for r in lead["reviews"]],
                decisions=lead["decisions"], grades=lead["grades"], selection=selection.snapshot(lead, project=project),
                history=[{k: h[k] for k in ("version", "status", "title", "reason")} for h in lead["history"]],
                resource_notes=resource_notes, resources="\n".join(filter(None, notes)))
    if project and "community" in project and lead["status"] in PRESENTABLE:
        try:
            if index is not None:
                _check_article(store,project,lead,index)
            else:
                screening.check_candidate(project,lead)
                issues=blockers(lead)+revisions.duplicate_issues(project,lead)
                require(not issues, " · ".join(issues))
        except (ValueError,OSError) as exc:
            # The decision itself is historic. Don't present the superseded
            # candidate as a current recommendation when its screening changed.
            reason = "核查所用的本地材料暂不可读" if isinstance(exc,OSError) else str(exc)
            item.update(status="needs_recheck", card=None, recheck_reason=reason)
    for opinion in lead["external"]:
        item["reviews"].append({"role": opinion["provider"],
                                "summary": opinion.get("text") or opinion["status"]})
    return item


def _board_task(t):
    # The same fields go into the live response and the embedded offline JSON.
    # Do not copy the job, dispatch credentials, prompt or receipt into either.
    item = {k: t[k] for k in ("id", "role", "status", "lead", "summary", "updated_at", "valid", "version", "sources")}
    item["sources"] = forum.inputs(t)
    backend = "external" if t["role"] == "external" else t.get("backend", "cli")
    if t.get("alias") and t["valid"]:
        item.update(alias=t["alias"],specialty=t.get("specialty"))
    actual = t.get("actual_model") or None
    observations = t.get("answer", {}).get("observations", []) if t["valid"] else []
    item.update(backend=backend, calls=t.get("calls", 1), model=actual or (t["model"] + "（请求）"),
                requested_model=t["model"], actual_model=actual,
                identity=t.get("identity", "unverified") if actual else "unverified",
                observations=[{k: row[k] for k in ("text", "locator", "interest") if k in row}
                              for row in observations])
    job = t.get("job") or {}
    if backend != "external":
        item["requested_effort"] = job.get("effort")
    if backend == "desktop":
        item.update(native_phase=t.get("native_phase"), agent_id=t.get("agent_id"),
                    tool_policy=t.get("tool_policy"), has_follow_up="follow_up" in job)
    return item


def snapshot(store, *, project_id=None):
    with store.transaction(False) as db:
        states = projects(db) if project_id is None else [store.read(db,project_id)]
        index = rights.Index(db) if any("community" in state and
            any(l["status"] in PRESENTABLE for l in state["leads"].values()) for state in states) else None
        mail_ids={r[0] for r in db.execute("SELECT mid FROM mailbox")} if any("community" in s for s in states) else set()
    out = []
    allocation_fields = ("id", "status", "registered", "closed_at", "purpose", "sources",
                         "gpus", "minutes", "reserved_hours", "actual", "overrun")
    for p in states:
        tasks = [_board_task(t) for t in p["tasks"].values()]
        for entry in tasks:
            if entry.get("summary") and mail_ids:
                entry["summary"] = _hide_ids(entry["summary"],mail_ids)
        allocations = [{k: a[k] for k in allocation_fields if k in a} for a in p.get("allocations", [])]
        sources = [{k: s[k] for k in ("id", "name", "uri", "status", "version", "raw")}
                   for s in p["sources"].values()]
        msgs = forum.messages(p)
        out.append({"id": p["id"], "question": p["question"], "status": p["status"],
                    "budget": p["budget"], "validation": p["validation"], "usage": usage(p), "tasks": tasks, "messages": msgs,
                    "sources": sources, "events": p["events"], "allocations": allocations,
                    "directed_test": bool(p.get("community",{}).get("directed_test")),
                    "leads": [_lead(v, project=p,store=store,index=index) for v in sorted(p["leads"].values(), key=_sort)]})
    return {"updated_at": max((p["updated_at"] for p in states), default=now()),
            "projects": browser_copy(out)}


def brief(p):
    return {"id": p["id"], "question": p["question"], "status": p["status"], "budget": p["budget"],
            "validation": p["validation"], "usage": usage(p), "last_event": p["events"][-1],
            "sources": {s: v["status"] for s, v in p["sources"].items()},
            "pending": [t["id"] for t in active(p)],
            "allocations": p.get("allocations", []),
            "tasks": {t["id"]: [t["role"], t["status"]] for t in p["tasks"].values()},
            "leads": [{"id": l["id"], "version": l["version"], "title": l["title"], "status": l["status"],
                       "grade": [g["score"] for g in l["grades"]], "merged_into": l.get("merged_into"),
                       "issues": blockers(l) + revisions.duplicate_issues(p, l)} for l in sorted(p["leads"].values(), key=_sort)],
            "recent_messages": [m for m in p["messages"] if m["valid"]][-5:]}


def inspect(store, pid, key, *, history=False, packet=False):
    p = store.get(pid)
    if not key:
        return brief(p)
    if key in p["tasks"]:
        t = dict(p["tasks"][key])
        t.pop("owner", None)
        if packet:
            t["sent"] = store.load(t["prompt"]).decode()
        return t
    if key in p["sources"]:
        return p["sources"][key]
    if key in p["leads"]:
        lead = dict(p["leads"][key])
        lead["issues"] = blockers(lead) + revisions.duplicate_issues(p, lead)
        lead["prior_issues"] = revisions.prior(lead)
        if not history:
            lead.pop("history")
        return lead
    return field({m["id"]: m for m in p["messages"]}, key, "对象")


def _hide_ids(text,mail_ids):
    import re
    return re.sub(r"D[0-9a-f]{16}",lambda m:"〔私信编号已隐去〕" if m[0] in mail_ids else m[0],text)


def _check_article(store,p,l,index):
    if "community" in p:
        screening.check_candidate(p,l)
        receipts.dependencies(store,p,messages=list(l.get("submissions",{})))
    issues=blockers(l) + revisions.duplicate_issues(p,l)
    require(not issues,"线索需要重新核查 · "+" · ".join(issues))
    require(not any(t["lead"] == l["id"] for t in active(p)), "仍有未结束的复核")
    evidence.require_sources(l["card"],l["sources"],p["sources"])
    index.verify_inputs(p["id"],_ids(l),send=True,store=store)
    rights.validate_opinions(store,index,p,l)


def publishable(store, p):
    cards = []
    for l in p["leads"].values():
        if l["status"] not in PRESENTABLE or l.get("merged_into"):
            continue
        with store.transaction(False) as db:
            _check_article(store,p,l,rights.Index(db))
        for sid in _ids(l):
            s = _use(p, sid)
            store.load(s["raw"])
            store.load(s["view"])
        cards.append(_article(l))
    return cards


def export(store, pid, path, mode, *, history=(), originals=None):
    require(not history or mode == "catalog", "只能向目录加入历史条目")
    require(all(c.get("status") == "historical" for c in history), "历史区仅接受标明历史重构的材料")
    path = Path(path)
    require(not path.exists() and not path.is_symlink(), "请指定全新的导出目录")
    if mode == "catalog":
        path.parent.mkdir(parents=True, exist_ok=True)
        return _export_catalog(store, pid, path, history, originals)
    path.mkdir(mode=0o700, parents=True, exist_ok=False)
    if mode == "workbench":
        from .workbench import export_board
        view = snapshot(store, project_id=pid)
        return export_board(view, path)
    p = store.get(pid)
    require(mode == "notes", "未知导出格式")
    # This is a personal archive, never bundled with public releases.
    for task in p["tasks"].values():
        for key in ("owner", "pid", "manager"):
            task.pop(key, None)
    (path / "record.json").write_text(dumps(p), encoding="utf-8")
    notes = ["# " + p["id"], "", p["question"], "", f"记录截至 {p['updated_at']}", "", "## 线索"]
    for l in p["leads"].values():
        notes.extend(["", f"### {l['id']} · {l['title']} · v{l['version']} · {l['status']}", "", l["claim"], ""])
        notes.extend(f"- {e['source']} · {e['locator']} · {e['text']}" for e in l["evidence"])
        notes.extend(["", "待检验内容", "", l["test"], "", *l["resources"]["reasons"], ""])
    notes.extend(["", "## 讨论", ""])
    notes.extend(f"- {m['at']} · {m['author']} · {m['body']}" for m in p["messages"] if m["valid"])
    target = path / "notes.md"
    target.write_text("\n".join(notes) + "\n", encoding="utf-8")
    return target


def _export_catalog(store, pid, path, history, originals):
    """Render privately, then revalidate under the writer lock before making the directory visible."""
    initial = store.get(pid)
    cards = publishable(store, initial)
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".hh-reading-") as working:
        stage = Path(working) / "edition"
        versions = {card["id"]:initial["leads"][card["id"]]["version"] for card in cards}
        render_catalog(cards + list(history), stage, title="HunchHive",
                       timestamp=now(), originals=originals,
                       origin=dict(project=pid, versions=versions, updated_at=initial["updated_at"]))
        with store.transaction() as db:
            current = store.read(db, pid)
            require(current == initial, "导出期间研究记录发生变化，须在最新版本重新导出")
            index = rights.Index(db)
            withdrawn = {rights.paper_key(s["uri"]) for s in index.items.values()
                         if s["status"] in rights.WITHDRAWN}
            for card in [*cards, *history]:
                require(not any(rights.paper_key(url) in withdrawn for url in evidence.addresses(card)),
                        "条目引用已撤回材料")
            for lead in current["leads"].values():
                if lead["status"] in PRESENTABLE and not lead.get("merged_into"):
                    if "community" in current:
                        screening.check_candidate(current,lead)
                        receipts.dependencies(store,current,messages=list(lead.get("submissions",{})))
                    evidence.require_sources(lead["card"], lead["sources"], current["sources"])
                    index.verify_inputs(pid, _ids(lead), send=True, store=store)
                    rights.validate_opinions(store, index, current, lead)
                    for sid in _ids(lead):
                        src = _use(current, sid)
                        index.check(pid, src)
                        store.load(src["raw"])
                        store.load(src["view"])
            require(not path.exists() and not path.is_symlink(), "导出目标已存在")
            stage.chmod(0o700)
            stage.rename(path)
    return path / "index.html"
