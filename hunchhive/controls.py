"""Operator-attested resource use. No GPU is started by this module."""
from __future__ import annotations

import math
from .engine import _use, active, elapsed, field, projects
from .store import now, require, string


def reserve(store, pid, spec):
    """Bind a manually managed job to its authorization and time limit before submission."""
    from .store import schema
    schema(spec, "purpose sources gpus minutes permission")
    for k in ("purpose", "permission"):
        string(spec[k], k)
    gpus, duration = spec["gpus"], spec["minutes"]
    require(type(gpus) is int and gpus >= 0 and type(duration) in (float, int)
            and math.isfinite(duration) and duration > 0, "卡数和时限无效")
    require(isinstance(spec["sources"], list) and spec["sources"], "请登记实验所用的材料")
    with store.transaction() as db:
        p = store.read(db, pid)
        require(p["status"] == "running", "新工作需要处于运行中的委托")
        for sid in spec["sources"]:
            _use(p, sid)
        allocations = p.setdefault("allocations", [])
        current = [j for j in allocations if not j.get("closed_at")]
        b = p["budget"]
        require(elapsed(p) + 60*duration <= 60*b["max_minutes"], "调查剩余时间不足")
        require(sum(j["gpus"] for j in current)+gpus <= b["max_gpus"], "超出调查卡数上限")
        hours = p["gpu_hours"] + sum(j["reserved_hours"] for j in current) + gpus*duration/60
        require(hours <= b["max_gpu_hours"], "超出调查卡时上限")
        job = dict(**spec, id=f"J{len(allocations)+1:03d}", registered=now(),
                   reserved_hours=gpus*duration/60, status="reserved")
        allocations.append(job)
        store.save(db, p, "reserve", f"{job['id']} · {spec['purpose']}")
    return job


def release(store, pid, jid, spent, receipt):
    require(type(spent) in (int, float) and math.isfinite(spent) and spent >= 0, "卡时无效")
    with store.transaction() as db:
        p = store.read(db, pid)
        job = field({a["id"]: a for a in p.get("allocations", [])}, jid, "资源登记")
        require(not job.get("closed_at"), "已结算")
        require(job["gpus"] or spent == 0, "CPU 工作不能记作 GPU 消耗")
        job.update(closed_at=now(), status="closed", actual=spent, receipt=string(receipt))
        p["gpu_hours"] += spent
        if spent > job["reserved_hours"]:
            job["overrun"] = True
            if p["status"] == "running":
                p.update(elapsed=elapsed(p), since=None, status="paused")
        store.save(db, p, "release", f"{jid} · {spent:g} 卡时")
        return job


def external_review(store, pid, lid, version, result):
    with store.transaction() as db:
        p = store.read(db, pid)
        lead = field(p["leads"], lid)
        require(lead["version"] == version and lead["status"] != "invalid", "外审版本已失效")
        receipt = {**result, "at": now(), "version": version}
        if result["status"] != "complete":
            receipt.pop("text", None)
        lead["external"].append(receipt)
        store.save(db, p, "external", f"{lid} v{version} · {result['provider']} · {result['status']}")
    return receipt



def send(store, pid, lid, version, provider, packet, approval):
    """Keep external replies separate from independent internal grades."""
    import os
    from . import external
    from .dispatch import _preflight
    from .store import digest
    from .engine import _log_blob, _ids
    from .store import dumps
    preview = external.prepare(provider, packet)
    require(approval and preview.get("approval_digest") == approval, "脱敏包或外审程序尚未获本次批准")
    with store.transaction() as db:
        p = store.read(db, pid)
        l = field(p["leads"], lid)
        require(l["version"] == version and l["status"] != "invalid", "版本冲突或材料已失效")
        for sid in _ids(l):
            require(_use(p, sid)["access"] == "public", "自动外审仅允许获准的公开材料")
        duration = min(180, int(_preflight(db, p, {})))
        require(duration > 0, "调查时间不足")
        tid = f"T{len(p['tasks'])+1:04d}"
        stamp = now()
        task = dict(id=tid, role="external", model=provider, version=version, lead=lid, valid=True,
                    manager=os.getpid(), pid=None, started_at=stamp, updated_at=stamp, status="running",
                    summary="已授权外审，等待回执", sources=sorted(_ids(l)), timeout=duration,
                    prompt=_log_blob(store, p, dumps(packet).encode()), consent=approval)
        p["tasks"][tid] = task
        store.save(db, p, "external-start", f"{provider} · {lid} v{version}")
    result = external.run(provider, packet, approved=True, timeout=duration, approval_digest=approval)
    with store.transaction() as db:
        p = store.read(db, pid)
        l = p["leads"][lid]
        task = p["tasks"][tid]
        if (l["version"] != version or p["status"] != "running" or
                not task["valid"] or task["status"] != "running"):
            result = dict(status="cancelled", reason="已暂停或已修订", provider=provider)
        else:
            l["external"].append(dict(result, at=now(), version=version))
        task.update(status=result["status"], actual_model=result.get("actual_model"), updated_at=now(),
                    receipt=_log_blob(store, p, dumps(result).encode()),
                    summary=result.get("text") or result.get("reason") or "未收到外审意见")
        store.save(db, p, "external-end", f"{provider} · {lid} · {result['status']}")
    return result
