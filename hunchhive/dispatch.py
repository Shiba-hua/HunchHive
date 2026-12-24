"""Prepare least-context research packets and commit only owned, current answers."""
from __future__ import annotations

import math
import os
import re
import secrets
from functools import partial
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

from . import calibration, evidence, forum, receipts, revisions, rights, roles, screening
from .engine import (PRESENTABLE, ACTIVE, _log_blob, _use, active, call_count, distinct,
                     elapsed, field, projects, usage)
from .store import digest, dumps, now, require, schema, seconds, sha, string


def _excerpt(store, src):
    data = store.load(src["view"])
    require(len(data) <= 950000, "大文件请另附可回查的文本选段")
    return string(data.decode("utf-8"), "可读材料", 300000)


def _ready_sources(p, ids):
    return {s: _use(p, s, send=True) for s in sorted(ids)}


def packet(store, p, job, *, desktop=False):
    text, ids = _assemble(store, p, job, desktop=desktop)
    receipts.job_inputs(store, p, job)
    with store.transaction(False) as db:
        index = rights.Index(db)
        index.verify_inputs(p["id"], ids, send=True, store=store)
        require(all(index.items[key] == p["sources"][key] for key in ids), "组包期间材料版本已改变")
        if job.get("calibration"):
            calibration.validate(store, index, p, p["leads"][job["lead"]], p["sources"][job["calibration"]])
    return text, ids


def _assemble(store, p, job, *, desktop=False):
    """There is deliberately no arbitrary extra context switch for blind roles."""
    schema(job, "role model", "sources lead version focus effort minutes calibration messages parents require_identity blind_check"
           + (" tools follow_up publish" if desktop else ""))
    require(type(job.get("require_identity", False)) is bool, "身份核实开关须为布尔值")
    role = job["role"]
    require(role in roles.RULES, "未登记角色")
    require(isinstance(job["model"],str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}", job["model"]), "模型名无效")
    levels = ("low", "medium", "high", "xhigh", "max", "ultra", "persistent") if desktop else (
        "minimal", "low", "medium", "high", "xhigh", "max")
    require(job.get("effort", "medium") in levels, "推理档位无效")
    require(desktop or job["model"] != "inherit", "CLI 备用模式须指定可用模型")
    minutes = job.get("minutes", 5)
    require(type(minutes) in (float, int) and math.isfinite(minutes) and minutes > 0, "派工时限无效")
    ids = set(distinct(job.get("sources", [])))
    focus = job.get("focus")
    if focus is not None:
        string(focus, "任务", 4000)
    lid = job.get("lead")
    lead = field(p["leads"], lid, "线索") if lid else None
    if lead:
        require(type(job.get("version")) is int and job["version"] == lead["version"], "派工版本与当前线索不符")
        require(lead["status"] != "invalid", "无效线索不能作为研究依据")
        if role == "grave-digger":
            require(lead["status"] in ("hold", "reject"), "旧案须已搁置或否决")
        elif role in roles.REVIEW:
            require(lead["status"] not in {"hold", "reject"}, "暂存线索先交给旧案复查员")
    else:
        require(role not in roles.REVIEW and "version" not in job, "需要线索和准确版本")
    require(role not in roles.BLIND or not ("messages" in job or "parents" in job),
            "独立任务不能带入历史消息或他人的答案")
    require("blind_check" not in job or (role == "peer-reviewer" and job["blind_check"] is True),
            "受控盲核仅用于同行复查")
    require("calibration" not in job or role == "mock-grader", "仅盲评可带人工校准样例")
    if role in roles.OBSERVERS:
        require(not lid and len(ids) == 1, "初读每次只看一份材料")
        src = _use(p, next(iter(ids)), send=True)
        if role == "observer":
            require(src["masked"] and not focus, "直接初读只接收匿名观察材料，不附加定向指令")
            rights.require_direct(store, p, src)
            return roles.prompt(role, {"material": _excerpt(store, src)}), sorted(ids)
        require(src["kind"] == ("analysis" if role == "revisit" else "tool-output"),
                "该观察路线需要已有分析或经独立核查的自建工具产物")
    if job.get("blind_check"):
        require(len(lead["grades"]) >= 2 and not any(t["role"] == "mock-grader" and
                t["lead"] == lid for t in active(p)), "受控复核需先完成本版本的初始盲评")
        require(not any(k in job for k in ("focus", "messages", "sources", "parents")),
                "盲核不能接受评分、先前意见或附加提示")
        ids.update(lead["sources"])
        _ready_sources(p, ids)
        blind = screening.blind_packet(lead) if "community" in p else {
            "claim":lead["claim"], "evidence":[e["text"] for e in lead["evidence"]]}
        return roles.prompt(role, blind), sorted(ids)
    if role == "mock-grader":
        require(not lead.get("selection_audits"), "受控复查已归档，不能覆盖原分组")
        require(not focus and not ids, "盲评不允许外加身份、偏好或上下文")
        require(len(lead["grades"]) + sum(t["role"] == role and t["lead"] == lid and
                t["version"] == lead["version"] for t in active(p)) < 3, "本版已有三份盲评或在途委托")
        ids.update(lead["sources"])
        _ready_sources(p, ids)
        material = screening.blind_packet(lead) if "community" in p else {
            "claim":lead["claim"], "evidence":[e["text"] for e in lead["evidence"]]}
        if "calibration" in job:
            key = job["calibration"]
            src = _use(p, key, send=True)
            require(src["kind"] == "human-calibration" and src["masked"] and key not in ids,
                    "使用单独登记并除去作者标记的人工校准案例")
            ids.add(key)
            material["calibration"] = _excerpt(store, src)
        return roles.prompt(role, material), sorted(ids)
    if role == "re-measurer":
        require(focus and ids, "请指定原材料和中性复测问题，隐去目标答案")
        raw = _ready_sources(p, ids)
        require(all(s["kind"] in {"raw", "record", "experiment", "benchmark"} for s in raw.values()),
                "复测者应读取原始记录")
        require(ids.intersection(lead["sources"]), "复测需要本线索的原始记录")
        rights.require_measurement(store, p["id"], raw)
        content = [_excerpt(store, s) for s in raw.values()]
        request = {"question": focus, "records": content}
        targets = evidence.blind_targets(lead, ids)
        if targets:
            request["targets"] = targets
        return roles.prompt(role, request), sorted(ids)

    material = {"commission": p["question"]}
    if role == "researcher":
        material["requested_model"] = job["model"]
        material["requested_effort"] = job.get("effort","medium")
        material["validation_limits"] = p["validation"]
        material["time_limit_minutes"] = job.get("minutes",5)
    if focus:
        material["task"] = focus
    if lead:
        ids.update(lead["sources"])
        material["claim"] = lead["claim"]
        material["evidence"] = lead["evidence"]
        material["test"] = lead["test"]
        if lead["card"] and role != "librarian":
            material["draft"] = lead["card"]
        if role == "auditor":
            material["measurements"] = lead.get("measurements", [])
            material["falsifier"] = lead.get("falsifier")
            material["direct"] = lead.get("direct")
            if lead.get("responses"):
                material["revision_responses"] = lead["responses"]
                material["issue_types"] = {i["key"]: i["issue"] for i in revisions.prior(lead)
                                           if i["key"] in lead["responses"]}
        if role == "grave-digger":
            # Do not forward other leads, private reasons or selection snapshots.
            material["previous_decisions"] = [{"action": d["action"], "at": d["at"]}
                                              for d in lead["decisions"]]
    direct_sources = set(ids)
    for key in distinct(job.get("messages", [])):
        note = next((m for m in p["messages"] if m["id"] == key), None)
        require(note and note["valid"], "无效的讨论记录")
        if note["lead"]:
            require(note["version"] == p["leads"][note["lead"]]["version"], "讨论对应旧版本")
        if desktop:
            material.setdefault("forum", []).append(forum.for_worker(p,note))
        else:
            material.setdefault("discussion", []).append(note["body"])
        ids.update(note["sources"])
    for key in distinct(job.get("parents", [])):
        parent = field(p["tasks"], key, "前序任务")
        require(parent["valid"] and parent["status"] == "complete", "前序任务尚未完成或已过期")
        if parent["lead"]:
            require(parent["version"] == p["leads"][parent["lead"]]["version"], "前序工作对应旧版本")
        ids.update(forum.inputs(parent))
        direct_sources.update(forum.inputs(parent))
        material.setdefault("notes", []).append(parent["answer"])
    raw = _ready_sources(p, ids)
    if role == "grave-digger":
        old = {h for sid in lead["sources"] for h in rights._hashes(p["sources"][sid])}
        require(any(not (rights._hashes(s) & old) for s in raw.values()),
                "旧案复查须有不同于原线索材料的新依据")
    if role == "librarian":
        require(any(s["kind"] == "paper" for s in raw.values()), "先通过 Codex 检索并登记有效的原始文献")
    material["sources"] = [
        {**{k: s[k] for k in ("id", "name", "uri", "version", "license", "kind")},
         "excerpt": _excerpt(store, s)} for s in raw.values() if not desktop or s["id"] in direct_sources]
    return roles.prompt(role, material), sorted(ids)


def _preflight(db, p, job):
    require(p["status"] == "running", "当前委托不接受派工")
    b = p["budget"]
    left = b["max_minutes"]*60 - elapsed(p)
    require(left > 0, "调查时限已到")
    cost = 2 if "follow_up" in job else 1
    require(call_count(p) + cost <= b["max_calls"], "调查调用预算不足")
    if "model_limits" in b and "model" in job:
        name = job["model"]
        require(call_count(p, name) + cost <= b["model_limits"].get(name, 0),
                "该请求模型不在允许范围内或已达到调用上限")
    require(len(active(p)) < b["max_workers"], "已达到委托并发上限")
    require(sum(len(active(a)) for a in projects(db)) < 128, "已达到工作区并发上限")
    return left


def preview(store, pid, job):
    with store.transaction(False) as db:
        p = store.read(db, pid)
        _preflight(db, p, job)
        text, keys = packet(store, p, job)
        return {"prompt": text, "sources": keys, "digest": digest(job)}


def _reserve(store, pid, job):
    with store.transaction() as db:
        p = store.read(db, pid)
        require("community" not in p or job.get("role") in roles.REVIEW | roles.OBSERVERS,
                "社区普通成员必须原生派工，CLI 只可显式用于独立检查")
        text, keys = packet(store, p, job)
        return _reserve_in(store, db, p, job, text, keys)


def _reserve_in(store, db, p, job, text, keys, *, native=None):
    pid = p["id"]
    left = _preflight(db, p, job)
    tid = f"T{len(p['tasks'])+1:04d}"
    token = secrets.token_hex(16)
    stamp = now()
    ref = _log_blob(store, p, text.encode())
    code_version = digest({f.name: sha(f.read_bytes()) for f in Path(__file__).parent.glob("*.py")})
    timeout = min(left, job.get("minutes", 5)*60)
    p["tasks"][tid] = dict(id=tid, role=job["role"], model=job["model"], status="running",
        lead=job.get("lead"), version=job.get("version"), summary="等待返回", updated_at=stamp,
        started_at=stamp, timeout=timeout, sources=keys, job=job, prompt=ref, valid=True,
        owner=digest(token), manager=None if native else os.getpid(), pid=None, code_version=code_version,
        backend="desktop" if native else "cli")
    if native:
        p["tasks"][tid].update(native)
    if job.get("blind_check"):
        p["tasks"][tid]["screened"] = [g["task"] for g in p["leads"][job["lead"]]["grades"]]
    p["tasks"][tid]["request_binding"] = receipts.binding(pid,p["tasks"][tid])
    store.save(db, p, "dispatch", f"{tid} · {job['role']} · {job['model']}")
    return tid, token, text, timeout


def _owned(p, tid, token):
    t = field(p["tasks"], tid)
    require(t["owner"] == digest(token), "任务归属不符")
    return t


def _started(store, pid, tid, token, child):
    with store.transaction() as db:
        p = store.read(db, pid)
        t = _owned(p, tid, token)
        require(t["status"] == "running", "已经停止派工")
        t.update(pid=child, updated_at=now())
        store.save(db, p, "start", tid)


def _cancelled(store, pid, tid, token):
    p = store.get(pid)
    return (p["status"] != "running" or _owned(p, tid, token)["status"] != "running" or
            elapsed(p) >= p["budget"]["max_minutes"]*60)


def _review(lead, t, answer):
    role = t["role"]
    if role not in roles.REVIEW:
        return
    review = dict(role=role, task=t["id"], version=lead["version"], answer=answer)
    review["sources"] = t["sources"]
    review["blind_check"] = t["job"].get("blind_check", False)
    review["manuscript"] = evidence.manuscript(lead)
    if role == "re-measurer":
        review["comparison"] = evidence.compare(lead, answer, t["sources"])
    lead["reviews"].append(review)
    lead["dependencies"] = sorted(set(lead["dependencies"]) | set(t["sources"]))
    if role == "mock-grader":
        grade = dict(score=max(answer["scientific"], answer["technical"]), **answer,
                     calibration=t["job"].get("calibration"), reference=t.get("calibration_reference"), task=t["id"])
        lead["grades"].append(grade)
    if lead["status"] in PRESENTABLE:
        lead.update(status="open", reason="新增核查意见，待重新审议")


def _finish(store, pid, tid, token, result):
    with store.transaction() as db:
        p = store.read(db, pid)
        t = _owned(p, tid, token)
        require(t.get("backend") != "desktop", "原生任务须通过 Desktop 回执结算")
        return _finish_in(store, db, p, t, result)


def _finish_in(store, db, p, t, result):
    pid, tid = p["id"], t["id"]
    require(t["status"] in ACTIVE, "任务已结算，不能再次提交")
    stamp = now()
    lead = p["leads"].get(t["lead"])
    status, reason = result.get("status", "failed"), result.get("reason") or "任务没有完整答复"
    try:
        require(status in {"complete", "cancelled", "timeout", "failed"}, "未知运行结果")
        if t["status"] != "running" or not t["valid"] or p["status"] != "running" or (
                lead and t["version"] != lead["version"]):
            status, reason = "cancelled", "已暂停、资料失效或版本改变"
        elif (elapsed(p) >= p["budget"]["max_minutes"]*60 or
              seconds(t["started_at"], stamp) >= t["timeout"]):
            status, reason = "timeout", "超出调查时限"
        elif status == "complete":
            thread = string(result.get("thread"), "独立上下文标识", 180)
            require(not any(thread in (prev.get("thread"), prev.get("agent_id")) for q in projects(db)
                            for prev in q["tasks"].values()
                            if (q["id"], prev["id"]) != (pid, tid)), "上下文已使用")
            require(result.get("requested_model") == t["model"], "调度模型与回执不符")
            require(result.get("actual_model") in (None, t["model"]), "实际模型与请求不符，回执不计入核查")
            require(not t["job"].get("require_identity") or result.get("actual_model") is not None,
                    "这项工作要求核实模型，回执未提供实际型号")
            receipts.check_input(store, p, t)
            receipts.job_inputs(store, p, t["job"])
            permissions = rights.Index(db)
            permissions.verify_inputs(pid, forum.inputs(t), send=True, store=store)
            if t["job"].get("calibration"):
                src = p["sources"][t["job"]["calibration"]]
                calibration.validate(store, permissions, p, lead, src, exclude_task=tid)
                t["calibration_reference"] = src["reference"]
            papers = [s for s in t["sources"] if _use(p, s)["kind"] == "paper"]
            answer = roles.validate(t["role"], result["result"], t["sources"])
            if t["role"] == "auditor" and "resolutions" in answer:
                require(set(answer["resolutions"]) == set(lead.get("responses", {})),
                        "审计处置须逐项对应本版修订说明")
            if t["role"] == "librarian" and answer["novelty"] != "unknown":
                require(any(c["source"] in papers for c in answer["citations"]),
                        "文献结论至少须有一项来自本次所读的原始文献")
            if t["role"] == "re-measurer":
                rights.require_measurement(store, pid, t["sources"], index=permissions)
            if t["role"] == "researcher":
                forum.check_posts(p,t,answer)
                t.setdefault("alias", tid + "@" + t["model"])
                t["specialty"] = answer.get("specialty")
            t["answer"] = answer
            reason = answer["summary"]
            if lead:
                _review(lead, t, answer)
    except (KeyError, TypeError, ValueError) as exc:
        status, reason = "failed", "答复无效 · " + str(exc)[:240]
    t.update(status=status, updated_at=stamp, summary=reason,
             thread=result.get("thread"), actual_model=result.get("actual_model"),
             usage=result.get("usage") or {}, seconds=seconds(t["started_at"], stamp))
    t["identity"] = ("unverified" if t["actual_model"] is None else
                     "matched" if t["actual_model"] == t["model"] else "mismatch")
    t["receipt"] = _log_blob(store, p, dumps(result).encode())
    t["result_binding"] = digest([t.get("request_binding"), t["receipt"], t.get("thread")])
    store.save(db, p, "settle", f"{tid} · {t['role']} · {status}")
    result = {"id": tid, "status": status, "summary": reason, "answer": t.get("answer")}
    if status == "complete" and t["role"] == "researcher":
        result.update(alias=t["alias"],posts=forum.publish(store,db,p,t),live=t.get("posted",[]))
    return result


def run(store, pid, job, *, backend=None, invoke=None):
    """Native by default. An explicit callback is a synchronous test/integration adapter."""
    if invoke is None and backend != "cli":
        from .desktop import reserve
        require(backend in (None, "desktop"), "未知派工后端")
        return reserve(store, pid, job)
    require(backend in (None, "cli"), "同步执行器不能冒充 Desktop 原生会话")
    if invoke is None:
        from .runtime import call as invoke
    tid, token, text, timeout = _reserve(store, pid, job)
    try:
        if _cancelled(store, pid, tid, token):
            return _finish(store, pid, tid, token, {"status": "cancelled"})
        result = invoke(text, job["model"], effort=job.get("effort", "medium"), timeout=timeout,
                        on_start=partial(_started, store, pid, tid, token),
                        cancelled=partial(_cancelled, store, pid, tid, token))
        return _finish(store, pid, tid, token, result)
    except BaseException as exc:
        # An abrupt process exit is reconciled explicitly by recover().
        if store.get(pid)["tasks"][tid]["status"] in ACTIVE:
            _finish(store, pid, tid, token, dict(status="failed", reason=type(exc).__name__))
        raise


def batch(store, pid, jobs, *, backend=None, invoke=None):
    require(isinstance(jobs, list) and jobs, "需要非空派工数组")
    if invoke is None and backend != "cli":
        from .desktop import reserve
        require(backend in (None, "desktop"), "未知派工后端")
        return reserve(store, pid, jobs)
    p = store.get(pid)
    require(len(jobs) <= p["budget"]["max_calls"] - call_count(p), "派工数组超过剩余调用次数")
    for job in jobs:
        packet(store, p, job)
    def single(job):
        try:
            return run(store, pid, job, backend=backend, invoke=invoke)
        except (ValueError, OSError) as e:
            return {"status": "blocked", "reason": str(e)}
    with ThreadPoolExecutor(max_workers=min(p["budget"]["max_workers"], len(jobs))) as pool:
        return list(pool.map(single, jobs))


def _alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def recover(store, pid):
    """Local workers only. Never signal by PID on recovery, even on PID reuse."""
    with store.transaction() as db:
        p = store.read(db, pid)
        waiting, orphaned = [], []
        for t in active(p):
            if t["role"] == "external" or t.get("backend") == "desktop":
                # Remote delivery cannot be ruled out by looking at local PID liveness.
                waiting.append(t["id"])
                continue
            if _alive(t.get("manager")) or _alive(t.get("pid")):
                waiting.append(t["id"])
            else:
                orphaned.append(t["id"])
                t.update(status="failed", summary="中断后已核实本机执行进程退出，未重新派工", updated_at=now())
        if orphaned:
            store.save(db, p, "recover", "已确认退出 " + "、".join(orphaned))
        return {"pending": waiting, "retired": orphaned, "usage": usage(p)}
