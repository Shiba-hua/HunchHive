"""Versioned evidence for selection and optional operator-recorded appraisals."""
from __future__ import annotations

from copy import deepcopy

from . import revisions
from .store import now, require, schema, string


def _current(records, version):
    return [record for record in records if record.get("version", version) == version]


def _grades(lead):
    # Existing grades inherit the version of their review task.
    version = lead["version"]
    versions = {r["task"]: r.get("version", version) for r in lead.get("reviews", [])}
    return [g for g in lead.get("grades", [])
            if g.get("version", versions.get(g["task"], version)) == version]


def independence(project, review):
    """Report the observable boundary of a review, never infer a person's identity."""
    unknown = dict(status="unverified", reason="无法核实信息隔离，不能认定为独立意见")
    tasks = (project or {}).get("tasks", {})
    tid = review["task"]
    task = tasks.get(tid)
    if not task:
        return unknown
    job = task.get("job", {})
    contexts = {key for key in (task.get("agent_id"), task.get("thread")) if key}
    reused = (project.get("community", {}).get("coordinator") in contexts or any(
        other != tid and (t.get("agent_id") in contexts or t.get("thread") in contexts)
        for other, t in tasks.items()))
    if (reused or task.get("live") or task.get("read_posts") or task.get("posted")
            or task.get("continuation") or task.get("fork_context") is True
            or job.get("messages") or job.get("parents") or job.get("follow_up")):
        return dict(status="discussion", reason="有讨论入口、前序意见或上下文复用记录，仅作有出处的讨论意见")
    if job.get("focus") and review["role"] != "re-measurer":
        return dict(status="unverified", reason="带有另加的任务提示，无法核实是否已传入他人意见")
    if (task.get("backend") == "desktop" and task.get("status") == "complete" and task.get("valid")
            and task.get("role") == review["role"] and task.get("version") == review.get("version")
            and task.get("native_phase") == "closed" and task.get("fork_context") is False
            and task.get("thread") and task["thread"] == task.get("agent_id")
            and task.get("spawn_receipt") and task.get("result_binding")
            and task.get("tool_policy") == "instructed_no_tools"):
        return dict(status="separate_context", reason="记录显示另开上下文且要求禁用工具，未核实底层访问隔离或判断独立性")
    return unknown


def snapshot(lead, *, project=None):
    """Return detached JSON data for the given lead version's selection record."""
    version = lead["version"]
    grades = _grades(lead)
    reviews = _current(lead.get("reviews", []), version)
    external = _current(lead.get("external", []), version)
    # Preserve the original legacy snapshot. In the community workflow all
    # opinions remain traceable, including those not established as independent.
    community = "community" in (project or {}) or "submissions" in lead
    details = {}
    if community:
        details["reviews"] = reviews
        details["independence"] = {r["task"]: independence(project, r) for r in reviews}
        details["separate_context_reviews"] = [
            r["task"] for r in reviews if details["independence"][r["task"]]["status"] == "separate_context"
        ]
        details["submissions"] = sorted(lead.get("submissions", {}))
        details["neutralization"] = lead.get("neutralization")
    return deepcopy({
        **details,
        "id": lead["id"],
        "version": version,
        "title": lead["title"],
        "claim": lead["claim"],
        "status": lead["status"],
        "impact": [
            {key: g[key] for key in ("task", "scientific", "technical", "score", "summary")}
            for g in grades
        ],
        "subjective_chance": [
            {key: g[key] for key in ("task", "probability", "summary")} for g in grades
        ],
        "novelty": [r for r in reviews if r["role"] == "librarian"],
        "evidence_quality": {
            "evidence": lead.get("evidence", []),
            "direct": lead.get("direct"),
            "checks": [r for r in reviews if r["role"] not in ("mock-grader", "librarian")],
            "contrary": [
                r for r in reviews if r["answer"]["verdict"] == "challenge"
                or any(item["status"] == "conflict" for item in r.get("comparison", []))
            ],
            "external_challenges": [r for r in external if r.get("verdict") == "challenge"],
        },
        "calibration": [
            {"task": g["task"], "used_human_examples": bool(g.get("calibration")),
             "source": g.get("calibration")} for g in grades
        ],
        "independent_reviews": [] if community else reviews,
        "external": external,
        "prior_issues": revisions.prior(lead),
        "related_holds": revisions.human_restrictions(project, lead) if project is not None else [],
        "related_objections": revisions.related_objections(project, lead) if project is not None else [],
        "archived_dispositions": list(revisions.dispositions(lead).values()),
        "human_appraisals": _current(lead.get("appraisals", []), version),
        "audits": _current(lead.get("selection_audits", []), version),
    })


def slate(p):
    """Return comparable project leads in stable ID order for researcher review."""
    return [snapshot(lead, project=p) for _, lead in sorted(p["leads"].items())
            if lead["status"] != "invalid" and not lead.get("merged_into")]


def _target(project, lid, version):
    require(isinstance(lid, str) and lid in project["leads"], "未登记的线索")
    lead = project["leads"][lid]
    require(type(version) is int and version == lead["version"], "线索版本冲突")
    require(lead["status"] != "invalid" and not lead.get("merged_into"), "线索已失效或合并")
    return lead


def appraise(store, pid, lid, version, payload, *, human: bool):
    """Append the explicitly supplied researcher appraisal to the current version."""
    require(human is True, "须由研究者明确提供本次评价")
    schema(payload, "independent rationale", "scientific technical probability novelty evidence_quality")
    require(payload["independent"] is True, "须声明本次评价独立于盲评员意见")
    record = dict(payload, rationale=string(payload["rationale"], "本版本的具体评价理由"))
    for key in ("scientific", "technical"):
        if key in record:
            require(type(record[key]) is int and 1 <= record[key] <= 5, f"{key} 须为 1 至 5 的整数")
    if "probability" in record:
        probability = record["probability"]
        require(type(probability) in (int, float) and 0 <= probability <= 1, "主观概率须在 0 至 1 之间")
    for key in ("novelty", "evidence_quality"):
        if key in record:
            record[key] = string(record[key], key)
    with store.transaction() as db:
        project = store.read(db, pid)
        lead = _target(project, lid, version)
        record.update(lead=lid, version=version, human=True, at=now())
        lead.setdefault("appraisals", []).append(record)
        store.save(db, project, "appraisal", f"{lid} v{version}")
    return record


def record_audit(store, pid, lid, version, payload):
    """Record an optional cross-check using completed independent reviews."""
    schema(payload, "cohort selection_reason review_tasks")
    cohort = payload["cohort"]
    require(cohort in ("high-rated", "sampled-lower-rated"), "无效的抽查分组")
    reason = string(payload["selection_reason"], "纳入复查或抽样的依据")
    tasks = payload["review_tasks"]
    require(isinstance(tasks, list) and bool(tasks) and all(isinstance(t, str) for t in tasks)
            and len(tasks) == len(set(tasks)), "须给出不重复的复查任务编号")
    with store.transaction() as db:
        project = store.read(db, pid)
        from .engine import require_time
        require_time(project)
        lead = _target(project, lid, version)
        grades = _grades(lead)
        require(2 <= len(grades) <= 3, "受控抽查须有本版本的初始盲评")
        require(not _current(lead.get("selection_audits", []), version), "本版本的复查分组已经归档")
        wanted = "high-rated" if any(g["score"] >= 4 for g in grades) else "sampled-lower-rated"
        require(cohort == wanted, "受控复查分组与预留的初始评分不符")
        require(len(tasks) == 2, "受控复查需要两份独立的盲核回执")
        screening = [g["task"] for g in grades]
        pair = [project.get("tasks", {}).get(t, {}) for t in tasks]
        require(all(t.get("role") == "peer-reviewer" and t.get("lead") == lid and
                    t.get("version") == version and t.get("status") == "complete" and t.get("valid")
                    and t.get("thread") and t.get("screened") == screening
                    and t.get("job", {}).get("blind_check") for t in pair)
                and pair[0]["thread"] != pair[1]["thread"],
                "复查须为初始评分完成后另派的两个独立盲核任务")
        reviews = {r["task"]: r for r in _current(lead.get("reviews", []), version)
                   if r["role"] != "mock-grader"}
        require(all(t in reviews for t in tasks), "复查须引用本版本的独立核查任务")
        if "community" in project:
            relevant = {r["task"]: r for r in _current(lead["reviews"], version)}
            require(all(t in relevant and independence(project, relevant[t])["status"] != "discussion"
                        for t in [*screening, *tasks]), "讨论意见不能计入盲评或受控复查")
        record = dict(lead=lid, version=version, at=now(), cohort=cohort, selection_reason=reason,
                      screening_tasks=[g["task"] for g in grades], review_tasks=list(tasks))
        lead.setdefault("selection_audits", []).append(record)
        store.save(db, project, "selection-audit", f"{lid} v{version} · {cohort}")
    return record


def adjudicate(store, pid, lid, version, review_id, verdict, reason, *, human=False):
    """An external response remains unclassified until someone has read it."""
    require(human is True, "外审答复的处置须经研究者确认")
    require(verdict in {"no-objection", "challenge"}, "请明确外审是否提出反证")
    with store.transaction() as db:
        p = store.read(db, pid)
        require(type(version) is int and lid in p["leads"], "外审版本无效")
        lead = p["leads"][lid]
        require(not lead.get("merged_into"), "合并中的从项须先解除合并")
        source = next((v for v in [*lead["history"], lead] if v["version"] == version), None)
        require(source is not None, "线索版本冲突")
        opinion = next((r for r in source["external"] if r.get("review_id") == review_id
                        and r.get("status") == "complete" and r.get("version") == version), None)
        require(opinion and not opinion.get("disposition") and review_id not in revisions.dispositions(lead),
                "外审记录无效、未完成或已处置")
        note = dict(verdict=verdict, disposition=dict(at=now(), human=True, reason=string(reason)))
        if source is lead:
            opinion.update(note)
        else:
            # The old snapshot must continue to show what was known at its own decision time.
            lead.setdefault("prior_adjudications", []).append(dict(
                note, version=version, review_id=review_id, recorded_in=lead["version"]))
            opinion = dict(opinion, **note)
        store.save(db, p, "external-disposition", f"{review_id} · {verdict}")
    return opinion
