"""Operator-attested resource use. No GPU is started by this module."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
import os
import secrets
import time

from . import external, resources
from .precision import display, finite, number
from .rights import Index
from .dispatch import _preflight
from .engine import ACTIVE, PRESENTABLE, _ids, _log_blob, _use, active, elapsed, field
from .store import digest, dumps, now, require, sha, string


def reserve(store, pid, spec):
    """Bind a manually managed job to its authorization and time limit before submission."""
    from .store import schema
    schema(spec, "purpose sources gpus minutes permission")
    for k in ("purpose", "permission"):
        string(spec[k], k)
    gpus, duration = spec["gpus"], spec["minutes"]
    require(type(gpus) is int and gpus >= 0 and finite(duration) and duration > 0, "卡数和时限无效")
    require(isinstance(spec["sources"], list) and spec["sources"], "请登记实验所用的材料")
    with store.transaction() as db:
        p = store.read(db, pid)
        require(p["status"] == "running", "新工作需要处于运行中的委托")
        for sid in spec["sources"]:
            _use(p, sid)
        Index(db).verify_inputs(pid, spec["sources"], store=store)
        allocations = p.setdefault("allocations", [])
        current = [j for j in allocations if not j.get("closed_at")]
        b = p["budget"]
        require(number(elapsed(p)) + 60*number(duration) <= 60*number(b["max_minutes"]), "调查剩余时间不足")
        require(sum(j["gpus"] for j in current)+gpus <= b["max_gpus"], "超出调查卡数上限")
        require(resources.within_allowance(p, spec), "超出调查卡时上限")
        job = dict(**spec, id=f"J{len(allocations)+1:03d}", registered=now(),
                   reserved_hours=display(resources.reserved_hours(spec)), status="reserved")
        allocations.append(job)
        store.save(db, p, "reserve", f"{job['id']} · {spec['purpose']}")
    return job


def release(store, pid, jid, spent, receipt):
    require(finite(spent) and spent >= 0, "卡时无效")
    with store.transaction() as db:
        p = store.read(db, pid)
        job = field({a["id"]: a for a in p.get("allocations", [])}, jid, "资源登记")
        require(not job.get("closed_at"), "已结算")
        require(job["gpus"] or spent == 0, "CPU 工作不能记作 GPU 消耗")
        # Only an explicitly submitted exact fraction can be booked at the exact
        # duration. A rounded number is always the reported amount, even one step over.
        if type(spent) is Fraction and spent == resources.reserved_hours(job):
            job["actual_as_reserved"] = True
            spent = display(spent)
        elif type(spent) is Fraction:
            exact = display(spent)
            require(number(exact) == spent, "循环小数请按实际计量精度填报，或核对与预留值相同的精确分数")
            spent = exact
        job.update(closed_at=now(), status="closed", actual=spent, receipt=string(receipt))
        if type(spent) in (float, Decimal):
            job["actual_exact"] = True
        p["gpu_hours"] = display(resources.charged(p))
        if resources.actual_hours(job) > resources.reserved_hours(job) or not resources.within_allowance(p):
            job["overrun"] = True
            if p["status"] == "running":
                p.update(elapsed=elapsed(p), since=None, status="paused")
        store.save(db, p, "release", f"{jid} · {spent} 卡时")
        return job


def _review_id(lead):
    return f"{lead['id']}-v{lead['version']}-E{len(lead['external'])+1:03d}"


def _record_opinion(lead, receipt):
    lead["external"].append(receipt)
    if receipt["status"] == "complete" and lead["status"] in PRESENTABLE:
        lead.update(status="open", reason="外审意见待处理，需重新审议")


def external_review(store, pid, lid, version, result):
    with store.transaction() as db:
        p = store.read(db, pid)
        from .engine import require_time
        require_time(p)
        lead = field(p["leads"], lid)
        require(type(version) is int and lead["version"] == version and lead["status"] != "invalid",
                "外审版本已失效")
        if result["status"] == "complete":
            result = external.import_review(result.get("provider"), result.get("text"),
                                            actual_model=result.get("actual_model"))
        if result["status"] != "complete":
            reason = result.get("reason")
            if reason not in {"unknown_provider", "invalid_model", "empty_review", "invalid_bridge_response"}:
                reason = "invalid_bridge_response"
            result = dict(status="error", reason=reason, provider=external._provider_name(result.get("provider")))
        receipt = dict(result, at=now(), version=version, review_id=_review_id(lead), mode="import")
        _record_opinion(lead, receipt)
        store.save(db, p, "external", f"{lid} v{version} · {result['provider']} · {result['status']}")
    return receipt


def _scope(p, lid, version):
    lead = field(p["leads"], lid, "线索")
    require(type(version) is int and lead["version"] == version and
            lead["status"] not in {"invalid", "hold", "reject"} and not lead.get("merged_into"),
            "版本冲突或线索不可送审")
    pending = _ids(lead)
    require(pending and lead["evidence"] and
            all(item["source"] in pending for item in lead["evidence"]), "外审依据未登记")
    rights = {}
    while pending:
        sid = pending.pop()
        src = _use(p, sid)
        require(src["access"] == "public" and all(
            isinstance(src.get(k), str) and src[k].strip()
            for k in ("license", "verification", "version", "raw", "view")),
            "自动外审仅允许获准的公开材料")
        rights[sid] = digest(src)
        pending.update(set(src.get("parents", [])) - rights.keys())
    return dict(project=p["id"], created=p["created_at"], session=p["since"],
                lead=lid, version=version, revision=digest(lead), materials=rights)


def _packet(p, lid):
    lead = p["leads"][lid]
    return dict(claim=lead["claim"],
                evidence="\n".join(item["text"] for item in lead["evidence"]),
                limitations="\n".join((lead.get("card") or {}).get("limitations", [])))


def _verify_material(store, db, p, scope):
    index = Index(db)
    index.verify_inputs(p["id"], scope["materials"], send=True, store=store)
    from .receipts import confirm as confirm_evidence
    confirm_evidence(store, p, p["leads"][scope["lead"]])
    try:
        for key in {p["sources"][sid][k] for sid in scope["materials"] for k in ("raw", "view")}:
            store.load(key)
    except (ValueError, OSError):
        raise ValueError("外审材料快照无法核实") from None


def _ready(store, db, p, lid, version):
    scope = _scope(p, lid, version)
    require(not any(t["role"] == "external" and (
            t["lead"] == lid or t["status"] != "running" or external.gone(t.get("manager")))
            for t in active(p)), "仍有在途或未核实的外审")
    _verify_material(store, db, p, scope)
    require(_preflight(db, p, {}) >= 1, "调查时间不足")
    return scope


def _request(scope, transport, wire, nonce):
    return dict(scope=scope, transport=transport, packet_sha256=sha(wire),
                nonce=nonce, invocations=1)


def preview(store, pid, lid, version, provider, *, manual=False):
    """Issue a challenge. No grant or reservation is created by previewing."""
    with store.transaction() as db:
        p = store.read(db, pid)
        scope = _ready(store, db, p, lid, version)
        result = external.prepare(provider, _packet(p, lid), manual=manual)
        if "transport" not in result:
            return result
        request = _request(scope, result["transport"], result["text"].encode(), secrets.token_hex(32))
        approval = digest(request)
        p.setdefault("external_requests", {})[approval] = request
        store.save(db, p, "external-preview", f"{lid} v{version} · {result['provider']} · 等待逐项批准")
        return dict(result, approval_digest=approval, request=request)


@dataclass
class _Job:
    store: object
    pid: str
    tid: str
    approval: str
    deadline: float
    guard: int | None = None
    child: int | None = None
    exit_code: int | None = None
    exited: bool = False
    written: int = 0
    writing: bool = False

    def current(self, p):
        t = p["tasks"][self.tid]
        if (t["status"] != "running" or not t["valid"] or p["status"] != "running"
                or t["consent"] != self.approval or digest(t["request"]) != self.approval):
            raise external.Cancelled
        try:
            scope = _scope(p, t["lead"], t["version"])
        except ValueError:
            raise external.Cancelled from None
        if scope != t["request"]["scope"]:
            raise external.Cancelled
        if time.monotonic() >= self.deadline or elapsed(p) >= p["budget"]["max_minutes"] * 60:
            raise TimeoutError
        return t

    def check(self):
        self.current(self.store.get(self.pid))

    def started(self, guard):
        with self.store.transaction() as db:
            p = self.store.read(db, self.pid)
            t = self.current(p)
            _verify_material(self.store, db, p, t["request"]["scope"])
            t.update(pid=self.child, pgid=self.child, supervisor=guard, updated_at=now(),
                     delivery="possible", summary="已登记桥接进程，材料可能发出")
            self.store.save(db, p, "external-start", self.tid)

    def write(self, fd, data):
        # A committed start precedes even the exec gate byte. Serialize every
        # nonblocking pipe write against pause, withdrawal and revision.
        with self.store.transaction() as db:
            t = self.current(self.store.read(db, self.pid))
            if t["pid"] != self.child or t["pgid"] != self.child:
                raise external.Cancelled
            self.writing = True
            try:
                n = os.write(fd, data)
            except BlockingIOError:
                n = 0
            self.written += n
            self.writing = False
            return n

    def delivered(self):
        with self.store.transaction() as db:
            p = self.store.read(db, self.pid)
            t = p["tasks"][self.tid]
            t.update(delivery="stdin_written", stdin_bytes=self.written - 1, updated_at=now())
            self.store.save(db, p, "external-input", f"{self.tid} · 已写入桥接程序，服务端收取未知")

    def finish(self, result):
        with self.store.transaction() as db:
            p = self.store.read(db, self.pid)
            t = p["tasks"][self.tid]
            require(t["status"] in ACTIVE and t["consent"] == self.approval, "外审任务已结算或归属不符")
            outcome = result.get("reason", result["status"])
            try:
                self.current(p)
            except external.Cancelled:
                result = external._result("cancelled", t["model"], reason="cancelled")
            except TimeoutError:
                result = external._result("unavailable", t["model"], reason="bridge_timeout")
            count = max(0, self.written - 1)
            delivery = "not_sent"
            if count or self.writing:
                delivery = "stdin_written" if t["delivery"] == "stdin_written" else "possible"
            local_exit = self.guard is None or self.exited
            pending = not local_exit or (delivery != "not_sent" and result["status"] != "complete")
            status = "interrupted" if pending else result["status"]
            stamp = now()
            result = dict(result, id=self.tid, delivery=delivery, pending=pending)
            facts = dict(outcome=outcome, delivery=delivery, stdin_bytes=None if self.writing else count,
                         local_exit=local_exit,
                         supervisor=self.guard, exit_code=self.exit_code, manager_finished_at=stamp)
            if status == "complete":
                lead = p["leads"][t["lead"]]
                result.update(review_id=_review_id(lead), mode="bridge")
                _record_opinion(lead, dict(result, at=stamp, version=t["version"]))
            receipt = dict(result, **facts)
            t.update(**facts, status=status, updated_at=stamp, actual_model=result.get("actual_model"),
                     receipt=_log_blob(self.store, p, dumps(receipt).encode()),
                     summary="外审中断，须核实退出和服务端状态" if pending else
                     result.get("reason", "已收到外审意见"))
            self.store.save(db, p, "external-end", f"{self.tid} · {outcome} · {status}")
        return result


def send(store, pid, lid, version, provider, packet=None, approval=None, *,
         human=False, confirm_rights=False, timeout=180):
    """Only an attested, exact preview can become a single durable reservation."""
    with store.transaction() as db:
        p = store.read(db, pid)
        scope = _ready(store, db, p, lid, version)
        requests = p.get("external_requests", {})
        require(human is True and confirm_rights is True and type(approval) is str and approval in requests,
                "脱敏包或外审程序尚未获本次批准")
        require(type(timeout) is int and 1 <= timeout <= 180, "外审时限无效")
        expected = _packet(p, lid)
        require(packet is None or packet == expected, "外审包与当前线索不符")
        name = external._provider_name(provider)
        require(name, "外审服务无效")
        try:
            wire = external._packet_json(expected)
            bridge = external._load_bridge(name)
        except (KeyError, OSError, RecursionError, ValueError):
            raise ValueError("外审包或桥接配置无效") from None
        require(bridge and len(wire) <= external._MAX_PACKET, "外审程序不可用或材料过长")
        request = requests.pop(approval)
        require(approval == digest(request) and request ==
                _request(scope, bridge.describe(name), wire, request["nonce"]), "本次外审与批准的预览不符")
        duration = min(timeout, int(_preflight(db, p, {})))
        require(duration > 0, "调查时间不足")
        tid = f"T{len(p['tasks'])+1:04d}"
        job = _Job(store, pid, tid, approval, time.monotonic() + duration)
        stamp = now()
        p["tasks"][tid] = dict(
            id=tid, role="external", model=name, version=version, lead=lid, valid=True,
            manager=os.getpid(), pid=None, pgid=None, started_at=stamp, updated_at=stamp,
            status="running", summary="已消费一次外审批准，尚未发出", sources=sorted(scope["materials"]),
            timeout=duration, prompt=_log_blob(store, p, wire), consent=approval, request=request,
            attestation=dict(human=True, confirm_rights=True, consumed_at=stamp), delivery="not_sent")
        store.save(db, p, "external-reserve", f"{tid} · {name} · {lid} v{version} · 一次")
    try:
        result = external._review(name, bridge, wire, job)
    except BaseException:
        job.finish(external._result("error", name, reason="manager_interrupted"))
        raise
    return job.finish(result)


def confirm(store, pid, tid, *, human=False, confirmed_stopped=False):
    """Manual settlement after checking both local and provider-side work."""
    require(human is True and confirmed_stopped is True, "须由研究者核实本机和服务端工作均已停止")
    with store.transaction() as db:
        p = store.read(db, pid)
        t = field(p["tasks"], tid, "任务")
        require(t["role"] == "external" and t["status"] in ACTIVE, "仅可结算未完成的外审")
        require(t.get("manager_finished_at") or external.gone(t.get("manager")), "管理进程未核实退出")
        if t.get("supervisor") is not None:
            require(external.gone(t["supervisor"]), "监护进程未核实退出")
        if (t.get("pid") is not None or t.get("pgid") is not None
                or t.get("delivery") in {"possible", "stdin_written"}):
            require(external.gone(t.get("pid")) and external.gone(t.get("pgid"), group=True),
                    "桥接进程组未核实退出")
        stamp = now()
        t.update(status="failed", updated_at=stamp, summary="研究者确认已停止，未取得有效外审",
                 settlement=dict(at=stamp, human=True, confirmed_stopped=True))
        t.setdefault("delivery", "unknown")
        if "receipt" not in t:
            t.update(outcome="manager_interrupted")
            t["receipt"] = _log_blob(store, p, dumps(dict(outcome=t["outcome"],
                delivery=t["delivery"], settlement=t["settlement"])).encode())
        store.save(db, p, "external-confirm", f"{tid} · 已确认停止，未重新发送")
    return dict(id=tid, status="failed", delivery=t["delivery"], pending=False)
