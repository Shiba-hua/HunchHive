"""Local research ledger. Keep all cross-project mutations in one SQLite transaction."""
from __future__ import annotations

import os
import re
from copy import deepcopy
from urllib.parse import urlsplit

from . import evidence, forum, receipts, revisions, rights, selection
from .catalog import validate_card
from .resources import assess, validate_limits, charged, within_allowance
from .precision import finite
from .store import Store, digest, dumps, load_record, now, require, schema, seconds, string

ACTIVE = {"running", "stopping", "interrupted"}
INVALID = {"retracted", "withdrawn", "superseded", "blocked"}
PRESENTABLE = {"candidate", "endorsed", "finding"}
CHECKS = {"librarian", "peer-reviewer"}
ACCESS = {"public", "authorized", "local"}
SOURCE_FIELDS = "name uri version license verification access status kind"
SOURCE_OPTIONAL = "parents transformation check benchmark code digest reference"
# No data path, user name, or domain-specific string is part of a default research prompt.


def projects(db):
    return [load_record(r[0]) for r in db.execute("SELECT data FROM projects ORDER BY id")]


def allocate(db, field, prefix):
    # Project and object IDs never get recycled. Only call inside a write transaction.
    values = [s for p in projects(db) for s in p[field]]
    return f"{prefix}{max((int(s[len(prefix):]) for s in values), default=0) + 1:03d}"


def field(obj, key, what="编号"):
    require(isinstance(key, str) and key in obj, "未登记的" + what)
    return obj[key]


def distinct(keys):
    require(isinstance(keys, list) and all(isinstance(k, str) for k in keys) and
            len(keys) == len(set(keys)), "编号须为不重复的字符串数组")
    return keys


def elapsed(p):
    t = p["elapsed"]
    if p["since"]:
        t += max(0, seconds(p["since"], now()))
    return t


def require_time(p):
    """New research requires a live clock. Reading, withdrawal and cleanup stay available."""
    if "community" in p:
        require(p["status"] == "running", "请在调查进行时继续研究")
        require(elapsed(p) < 60 * p["budget"]["max_minutes"], "调查时限已到")


def active(p):
    return [t for t in p["tasks"].values() if t["status"] in ACTIVE]


def call_count(p, model=None):
    return sum(t.get("calls", 1) for t in p["tasks"].values()
               if model is None or (t["role"] != "external" and t["model"] == model))


def usage(p):
    tokens = {}
    for task in p["tasks"].values():
        for key, value in task.get("usage", {}).items():
            if type(value) is int and value >= 0:
                tokens[key] = tokens.get(key, 0) + value
    return dict(calls=call_count(p), active=len(active(p)), minutes=round(elapsed(p)/60, 4),
                gpu_hours=float(charged(p)), measured_tokens=tokens)


def valid_budget(b):
    schema(b, "max_workers max_calls max_minutes", "max_gpus max_gpu_hours model_limits")
    if "model_limits" in b:
        limits = b["model_limits"]
        require(isinstance(limits, dict) and limits and all(
            isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", name)
            and type(n) is int and n >= 0 for name, n in limits.items()),
            "model_limits 须为允许请求的模型名到非负整数调用上限的映射")
    require(type(b["max_workers"]) is int and 1 <= b["max_workers"] <= 128, "并发须在 1 至 128 之间")
    require(type(b["max_calls"]) is int and b["max_calls"] > 0, "调查调用数须为正整数")
    for key in ("max_minutes", "max_gpu_hours"):
        x = b.get(key, 0)
        require(finite(x) and x >= 0, f"{key} 无效")
    require(b["max_minutes"] > 0, "调查时长须大于零")
    g = b.get("max_gpus", 0)
    require(type(g) is int and g >= 0 and (g or not b.get("max_gpu_hours")), "调查卡数无效")
    return {"max_gpus": 0, "max_gpu_hours": 0, **b}


def _ids(lead):
    return set(lead["sources"]) | set(lead.get("dependencies", []))


def _use(p, sid, *, send=False):
    src = field(p["sources"], sid, "材料")
    require(src["status"] == "active", f"{sid} 未核实、已撤回或已失效")
    require(not send or src["access"] in {"public", "authorized"}, f"{sid} 只可在本地使用")
    return src


def _log_blob(store, p, data):
    key = store.blob(data)
    if key not in p["blobs"]:
        p["blobs"].append(key)
    return key


def _history(lead):
    return deepcopy({k: v for k, v in lead.items() if k != "history"})


def _retire(lead, status, reason):
    lead["history"].append(_history(lead))
    lead.update(status=status, reason=reason, version=lead["version"]+1, external=[], appraisals=[], selection_audits=[],
                reviews=[], decisions=[], card=None, dependencies=[], grades=[])


def _stop(task, reason):
    if task["status"] in ACTIVE:
        task.update(status="stopping", summary=reason, updated_at=now())


def _interrupt(p, lid, reason):
    for t in active(p):
        if t["lead"] == lid:
            _stop(t, reason)


def _invalidate(p, affected, reason):
    """Propagate invalid evidence through data preparation, opinions, shares and tasks."""
    bad = set(affected)
    while True:
        more = {s for s, v in p["sources"].items() if set(v.get("parents", [])) & bad}
        if more <= bad:
            break
        bad.update(more)
    for sid in bad:
        if sid not in affected and p["sources"][sid]["status"] not in INVALID:
            p["sources"][sid]["status"] = "blocked"
    for lead in p["leads"].values():
        if _ids(lead) & bad:
            _interrupt(p, lead["id"], reason)
            _retire(lead, "invalid", reason)
    for t in p["tasks"].values():
        if bad.intersection(forum.inputs(t)):
            t["valid"] = False
            _stop(t, reason)
    for allocation in p.get("allocations", []):
        if not allocation.get("closed_at") and bad.intersection(allocation["sources"]):
            allocation["status"] = "stop-requested"
    for note in p["messages"]:
        if bad.intersection(note.get("sources", [])):
            note["valid"] = False


def _url(uri):
    u = urlsplit(string(uri, "材料链接"))
    require(u.scheme in {"https", "urn"} and not u.username and not u.password
            and (u.hostname if u.scheme == "https" else u.path)
            and not re.search(r"[\s\\]", uri), "使用 HTTPS 永久链接或本地 URN，去除身份信息")
    require(not u.query or not re.search(r"(?i)(secret|token|signature|key)=", u.query), "链接中不得包含密钥")


class Hive(Store):
    def new(self, question, budget, validation, *, opening=None, directed_test=False):
        question = string(question, "研究委托")
        budget = valid_budget(budget)
        validate_limits(validation)
        with self.transaction() as db:
            pid = "P%03d" % (db.execute("SELECT count(*) FROM projects").fetchone()[0]+1)
            p = dict(id=pid, question=question, budget=budget, validation=validation,
                     status="running", elapsed=0.0, since=now(), gpu_hours=0, sources={}, blobs=[],
                     leads={}, tasks={}, messages=[], events=[], merges=[], created_at=now())
            self.save(db, p, "new", "已登记委托和两项资源上限")
            if opening is not None:
                from . import community
                message = community.setup(db,p,opening)
                p["community"]["directed_test"] = directed_test
                self._post_in(db,p,**message)
        return {"id": pid}

    def pause(self, pid, *, finish=False):
        with self.transaction() as db:
            p = self.read(db, pid)
            require(p["status"] != "closed", "项目已结束")
            p.update(elapsed=elapsed(p), since=None, status="closed" if finish else "paused")
            for t in active(p):
                _stop(t, "项目已停止，等待确认子任务退出")
            external = [j for j in p.get("allocations", []) if not j.get("closed_at")]
            for job in external:
                job["status"] = "stop-requested"
            self.save(db, p, p["status"], f"已停止派工，待确认退出 {len(active(p))+len(external)} 项")
        return {"status": p["status"], "pending": [t["id"] for t in active(p)] +
                [j["id"] for j in p.get("allocations", []) if not j.get("closed_at")]}

    def resume(self, pid):
        with self.transaction() as db:
            p = self.read(db, pid)
            require(p["status"] == "paused", "仅能恢复已暂停的项目")
            require(not active(p) and all(j.get("closed_at") for j in p.get("allocations", [])),
                    "仍有未核实退出的工作，先核对状态")
            require(within_allowance(p), "卡时已超支")
            require(elapsed(p) < 60*p["budget"]["max_minutes"], "调查时限已到")
            p.update(status="running", since=now())
            self.save(db, p, "resume", "已核清未结束的工作，恢复派工")
        return {"status": p["status"]}

    def source(self, pid, meta, raw, *, view=None, masked=False, authorization=None, human=False):
        from . import rights
        from .store import sha

        schema(meta, SOURCE_FIELDS, SOURCE_OPTIONAL)
        for key in SOURCE_FIELDS.split():
            string(meta[key], key)
        _url(meta["uri"])
        if "reference" in meta:
            from .calibration import validate_reference
            require(meta["kind"] == "human-calibration", "校准参考项仅用于人工校准材料")
            validate_reference(meta["reference"])
        require(meta["access"] in ACCESS and meta["status"] in {"active", "unknown"} | INVALID,
                "请核对权限和核查状态")
        require(isinstance(raw, bytes) and raw, "需要实际使用的材料快照")
        require(type(masked) is bool, "匿名标记须为布尔值")
        if view is not None:
            require(isinstance(view, bytes) and view, "提供非空观察材料")
            string(view.decode("utf-8"), "观察材料", 300000)
            string(meta.get("transformation"), "请交代观察材料怎样得到")
        if masked:
            require(view is not None, "匿名初读须单独提供去身份材料")
        with self.transaction() as db:
            p = self.read(db, pid)
            require(p["status"] != "closed" or meta["status"] in INVALID, "项目已结束")
            if meta["status"] not in INVALID:
                from . import community
                require_time(p)
                community.check_material(self, db, p, raw, view, meta)
            index = rights.Index(db)
            parents = distinct(meta.get("parents", []))
            if "reference" in meta and meta["status"] == "active":
                from .calibration import internal_reference_source_ids
                linked = internal_reference_source_ids(index, p, meta["reference"], store=self)
                parents = list(dict.fromkeys([*parents, *linked]))
                meta = dict(meta, parents=parents)
            index.verify_inputs(pid, parents, store=self)
            for parent in parents:
                src = _use(p, parent)
                index.check(pid, src)
                if src["access"] != "public":
                    require(meta["access"] == src["access"] or meta["access"] == "local",
                            "派生材料不能放宽上游权限")
            key = sha(raw)
            if "digest" in meta:
                require(meta["digest"] == key, "与登记的材料指纹不符")
            if meta["status"] == "active":
                for old in p["sources"].values():
                    require((old["uri"], old["version"], old["status"]) !=
                            (meta["uri"], meta["version"], "active") or
                            (old["raw"] == key and old["access"] != meta["access"]), "该版本已登记")
            sid = allocate(db, "sources", "S")
            item = dict(meta, raw=key, id=sid, masked=masked, at=now(), view=sha(view) if view else key)
            rights.index_text(item, raw, view)
            index.register(p, item, authorization, human)
            _log_blob(self, p, raw)
            if view:
                _log_blob(self, p, view)
            p["sources"][sid] = item
            self.save(db, p, "source", f"{sid} · {meta['name']} · {meta['status']}")
            result = {"id": sid, "digest": key, "status": meta["status"]}
            if meta["status"] in INVALID:
                result.update(rights.propagate(self, db, item, meta["status"], meta["verification"]))
            elif item["access"] != "public":
                result.update(rights.restrict(self, db, item))
            if meta["status"] == "active":
                quarantined = rights.quarantine_changed_tools(self, db, item)
                if quarantined:
                    result["blocked_tools"] = quarantined
                disputed = rights.suspend_conflicting_readings(self, db, item)
                if disputed:
                    result["suspended"] = disputed
            return result

    def invalidate(self, pid, sid, status, reason):
        require(status in INVALID, "失效状态无效")
        reason = string(reason, "依据")
        with self.transaction() as db:
            src = field(self.read(db, pid)["sources"], sid)
            require(src["status"] not in {"withdrawn", "retracted"}, "已登记撤回")
            from . import rights
            return rights.propagate(self, db, src, status, reason)

    def propose(self, pid, spec, *, lid=None, version=None, reason=None):
        """Attach evidence to a version. Changing scope always starts fresh review."""
        schema(spec, "title claim evidence test options", "origin kind card direct rationale requires_measurement measurements falsifier supporting_sources responses")
        for key in ("title", "claim", "test"):
            string(spec[key], key)
        require(type(spec.get("requires_measurement", False)) is bool, "请说明是否需要数值复测")
        require(spec.get("kind", "conjecture") in {"conjecture", "invention"}, "成果类别无效")
        require(isinstance(spec["evidence"], list) and spec["evidence"], "线索至少要有一项有出处的观察")
        with self.transaction() as db:
            p = self.read(db, pid)
            require(p["status"] == "running", "请在调查进行时提交线索")
            require_time(p)
            refs = []
            for item in spec["evidence"]:
                schema(item, "source locator text", "kind")
                _use(p, item["source"])
                string(item["text"])
                string(item["locator"])
                refs.append(item["source"])
            evidence.validate_plan(spec)
            for tid in distinct(spec.get("origin", [])):
                t = field(p["tasks"], tid, "上游工作")
                require(t["valid"] and t["status"] == "complete", "上游工作无效")
                if t["lead"]:
                    require(t["version"] == p["leads"][t["lead"]]["version"], "上游工作对应旧版本")
                refs.extend(forum.inputs(t))
            receipts.dependencies(self, p, tasks=spec.get("origin", []))
            if "direct" in spec:
                s = _use(p, spec["direct"])
                require(s["kind"] == "experiment" and s["id"] in refs,
                        "请把直接实验的有效记录列入依据")
            for sid in distinct(spec.get("supporting_sources", [])):
                _use(p, sid)
                refs.append(sid)
            if spec["options"]:
                string(spec.get("rationale"), "资源估算与可检验范围的依据")
            rights.Index(db).verify_inputs(pid, refs, store=self)
            estimate = assess(p["validation"], spec["options"])
            history, ver = [], 1
            if lid is not None:
                lead = field(p["leads"], lid, "线索")
                require(type(version) is int and lead["version"] == version, "线索版本冲突")
                require(not lead.get("merged_into"), "合并中的从项须先撤销合并")
                require(not lead.get("human_hold"), "研究者已搁置，先请研究者决定是否重新开启")
                string(reason, "修改原因")
                history = lead["history"] + [_history(lead)]
                ver = version + 1
                _interrupt(p, lid, "研究主张已修订")
            else:
                lid = allocate(db, "leads", "HH-")
            if spec.get("card") is not None:
                card = spec["card"]
                validate_card(card)
                require(card["id"] == lid and card["title"] == spec["title"] and
                        card["status"] == "candidate" and card["kind"] == spec.get("kind", "conjecture"),
                        "正文编号、标题、类型或候选标记不符")
                evidence.require_sources(card, refs, p["sources"])
            record = dict(kind="conjecture", card=None, origin=[], direct=None, rationale="")
            record.update(spec)
            record.update(id=lid, version=ver, at=now(), status="open", reason=reason or "",
                          history=history, sources=sorted(set(refs)), dependencies=[],
                          resources=estimate, decisions=[], reviews=[], grades=[], external=[])
            record["evidence_originals"] = {e["source"]:rights._text(p["sources"][e["source"]], "raw")
                                            for e in record["evidence"]}
            revisions.validate_responses(record)
            record["linked"] = evidence.linked_sources(record, p["sources"])
            p["leads"][lid] = record
            self.save(db, p, "propose" if ver == 1 else "revise", f"{lid} v{ver} · {record['title']}")
            return {"id": lid, "version": ver, "resources": estimate}

    def post(self, pid, body=None, *, lid=None, task=None, sources=None, reply=None, human=False,
             title=None, category=None, kind=None):
        require(type(human) is bool, "研究者确认须为布尔值")
        with self.transaction() as db:
            p = self.read(db, pid)
            return self._post_in(db,p,body,lid=lid,task=task,sources=sources,reply=reply,human=human,
                                 title=title,category=category,kind=kind)

    def _post_in(self,db,p,body=None,*,lid=None,task=None,sources=None,reply=None,human=False,
                 title=None,category=None,kind=None,authored=None,opening=False,related=None,
                 submission=False,live=None):
        pid=p["id"]
        if not opening and not human:
            require_time(p)
        author = "研究者" if human else "Codex"
        ids = set(distinct(sources or []))
        if live is not None:
            require(not task and not human and live["live"] and live["role"]=="researcher",
                    "实时发帖必须来自活跃研究成员")
            author=live["id"]
            ids.update(forum.inputs(live))
        if task:
            t = field(p["tasks"], task)
            require(not human and t["status"] == "complete" and t["valid"], "任务无效")
            require("answer" in t, "外审记录请注明来源后单独讨论")
            if t["lead"]:
                require(lid in (None, t["lead"]) and p["leads"][t["lead"]]["version"] == t["version"],
                        "不能把其他线索或旧版意见转发为本版意见")
                lid = t["lead"]
            if body is None:
                body = t["answer"]["summary"]
            if authored is not None:
                require(t["role"]=="researcher" and authored in t["answer"]["posts"] and
                        body==authored["body"] and reply==authored.get("reply"),"成员回执没有这条发言")
            else:
                require(body in [t["answer"]["summary"], t["answer"].get("next")], "转发须保留原话")
            ids.update(forum.inputs(t))
            author = task
        receipts.dependencies(self, p, tasks=[task] if task else [], messages=[reply] if reply else [])
        if reply is not None:
            prev = next((n for n in p["messages"] if n["id"] == reply), None)
            require(prev and prev["valid"], "找不到有效讨论")
            if prev["lead"]:
                require(p["leads"][prev["lead"]]["version"] == prev["version"] and
                        lid in (None, prev["lead"]), "讨论来自另一条线索或旧版")
            ids.update(prev["sources"])
            lid = lid or prev["lead"]
        lead = field(p["leads"], lid) if lid else None
        if lead:
            ids.update(_ids(lead))
        for k in ids:
            _use(p, k)
        rights.Index(db).verify_inputs(pid, ids, store=self)
        mid = f"M{1+len(p['messages']):03d}"
        details = forum.fields(p,mid,string(body),reply,title,category,kind)
        msg = dict(id=mid, author=author, body=string(body), lead=lid, reply=reply, at=now(),
                   version=lead["version"] if lead else None, sources=sorted(ids), valid=True, **details)
        if opening:
            msg["opening"]=True
        if related:
            msg["related"]=related
        if submission:
            msg["submission"]=True
        if live is not None:
            msg["live"]=True
            record={k:v for k,v in msg.items() if k not in {"valid","state","changes"}}
            msg["live_receipt"]=_log_blob(self,p,dumps(record).encode())
            live.setdefault("posted",[]).append(mid)
        p["messages"].append(msg)
        self.save(db, p, "post", f"{mid} · {author}" + (f" · {lid}" if lid else ""))
        return msg

    def share(self, pid, target, sid):
        """Copy an explicit immutable material and its provenance; never forward a whole workspace."""
        from .rights import Index

        require(target != pid, "请选择另一项委托")
        with self.transaction() as db:
            src, dst = self.read(db, pid), self.read(db, target)
            require(dst["status"] == "running", "接收方未在调查")
            require_time(dst)
            index = Index(db)
            index.verify_inputs(pid, [sid], store=self)
            mapping = {}
            start = int(allocate(db, "sources", "S")[1:])
            def visit(key):
                if key in mapping:
                    return mapping[key]
                item = deepcopy(_use(src, key))
                require(item["access"] == "public", "非公开材料须单独登记本项目的授权")
                index.check(pid, item)
                mapped_parents = [visit(parent) for parent in item.get("parents", [])]
                for other in dst["sources"].values():
                    if other["status"] == "active" and other["uri"] == item["uri"] and other["version"] == item["version"]:
                        require(other["raw"] == item["raw"] and other["view"] == item["view"], "同名材料版本冲突")
                        index.check(target, other)
                        require(all(other.get(k) == item.get(k) for k in ("masked", "transformation", "grant")),
                                "同一版本的视图或授权记录冲突")
                        require(all(other.get(k) == mapping.get(item.get(k)) for k in ("code", "benchmark")),
                                "同一版本的工具或核验记录冲突")
                        require(set(other.get("parents", [])) == set(mapped_parents) and
                                other["kind"] == item["kind"] and other["access"] == "public",
                                "同一版本的已登记材料有不同来源或授权")
                        mapping[key] = other["id"]
                        return other["id"]
                item["parents"] = mapped_parents
                for label in ("benchmark", "code"):
                    if label in item:
                        item[label] = mapping[item[label]]
                for blob in (item["raw"], item["view"]):
                    self.load(blob)
                    if blob not in dst["blobs"]:
                        dst["blobs"].append(blob)
                address = f"S{start+len(mapping):03d}"
                mapping[key] = address
                item.update(id=address, shared_from=f"{pid}/{key}", shared_at=now())
                dst["sources"][address] = item
                return address
            copy_id = visit(sid)
            self.save(db, dst, "receive", f"{pid}/{sid} → {copy_id}")
            self.save(db, src, "share", f"{sid} → {target}/{copy_id}")
        return {"id": copy_id, "mapping": mapping}

    def merge(self, pid, main, other, reason, *, undo=False):
        require(main != other, "不能与自身合并")
        with self.transaction() as db:
            p = self.read(db, pid)
            require_time(p)
            left, right = (field(p["leads"], l, "线索") for l in (main, other))
            if undo:
                require(right.get("merged_into") == main, "没有这项合并")
                del right["merged_into"]
            else:
                require(not any(v.get("merged_into") == other for v in p["leads"].values()) and
                        not left.get("merged_into") and not right.get("merged_into"), "先解除旧的合并关系")
                require("invalid" not in {left["status"], right["status"]}, "失效线索不得合并")
                right["merged_into"] = main
            record = dict(at=now(), main=main, other=other, undo=undo, reason=string(reason),
                          versions=[left["version"], right["version"]])
            p["merges"].append(record)
            self.save(db, p, "unmerge" if undo else "merge", f"{main} · {other} · {reason}")
        return record

    def decide(self, pid, lid, version, action, reason, *, human=False):
        require(type(human) is bool, "研究者确认须为布尔值")
        require(type(version) is int, "版本号须为整数")
        require(action in {"endorse", "finding", "hold", "reject", "reopen", "nominate"}, "未知决定")
        with self.transaction() as db:
            p = self.read(db, pid)
            lead = field(p["leads"], lid, "线索")
            require(lead["version"] == version and not lead.get("merged_into"), "版本已改变或线索已合并")
            if action == "nominate":
                require_time(p)
            if "community" in p and action != "nominate":
                require(human is True,"正式研究委托中仅研究者可采纳、搁置、否决或重开，初筛使用 screen")
            require(lead["status"] != "invalid" or (action == "reopen" and human and lead.get("human_hold")),
                    "材料已失效，应重新核查")
            if action in {"endorse", "finding"}:
                require(human and lead["status"] in PRESENTABLE, "采纳或确认发现需要研究者明确认可候选")
            if action == "finding":
                require(lead["direct"] and lead["status"] == "endorsed", "仅直接实验支持且已认可的主张可标为发现")
            if action in {"endorse", "finding", "nominate"}:
                if "community" in p:
                    from . import screening
                    require(not p["community"].get("directed_test"), "定向工程测试不能产生正式候选")
                    screening.check_candidate(p,lead)
                    receipts.dependencies(self,p,messages=list(lead.get("submissions",{})))
                require(lead["status"] not in {"hold", "reject"}, "先重新打开线索")
                require(not any(t["lead"] == lid for t in active(p)), "核查尚未完成")
                from . import rights
                index = rights.Index(db)
                index.verify_inputs(pid, _ids(lead), send=True, store=self)
                rights.validate_opinions(self, index, p, lead)
                if lead["card"]:
                    evidence.require_sources(lead["card"], lead["sources"], p["sources"])
                issues = blockers(lead) + revisions.duplicate_issues(p, lead)
                require(not issues, " · ".join(issues))
                if action == "nominate":
                    require(lead["status"] == "open", "只能提名待审线索")
            if action == "reopen":
                require(lead["status"] in {"hold", "reject"} or lead.get("human_hold"), "线索未搁置")
            if lead.get("human_hold"):
                require(human, "研究者作出的决定须由研究者重新开启")
            if human:
                lead["human_hold"] = action in {"hold", "reject"}
            record = selection.snapshot(lead, project=p) if action in ("nominate", "endorse", "finding") else None
            compared = selection.slate(p) if record is not None else []
            if lead["status"] != "invalid":
                lead["status"] = {"nominate": "candidate", "endorse": "endorsed", "reopen": "open"}.get(action, action)
            item = dict(at=now(), action=action, human=human, reason=string(reason))
            if record is not None:
                item["selection"] = record
                item["alternatives"] = [l for l in compared if l["id"] != lid]
            lead["decisions"].append(item)
            self.save(db, p, "decision", f"{lid} v{version} · {action} · {reason}")
            return {"id": lid, "status": lead["status"]}


def blockers(lead):
    reasons = evidence.editorial_issues(lead) + revisions.issues(lead)
    if lead["resources"]["status"] != "feasible":
        reasons.append("验证资源尚不满足")
    if not lead["card"]:
        reasons.append("尚无送审正文")
    if len(lead["grades"]) not in (2, 3):
        reasons.append("须有两至三份独立盲评")
    expected = set(CHECKS)
    for r in lead["reviews"]:
        if r.get("version") != lead["version"]:
            continue
        if (r["role"] in expected and r["answer"]["verdict"] == "support" and not r.get("blind_check")
                and r.get("manuscript") == evidence.manuscript(lead)):
            expected.discard(r["role"])
        if r["role"] == "librarian" and r["answer"]["novelty"] == "known":
            reasons.append("主张已知")
        if r["role"] in CHECKS | {"auditor", "safety-reader", "grave-digger"} and r["answer"]["verdict"] == "uncertain":
            reasons.append("待核查 " + r["task"])
        if r["answer"]["verdict"] == "challenge":
            reasons.append("待处理的反证 " + r["task"])
    for reply in lead.get("external", []):
        if reply.get("status") == "complete" and reply.get("version") == lead["version"]:
            if reply.get("verdict") == "challenge":
                reasons.append("外审提出反证，须修订后复核")
            elif not reply.get("disposition") or reply.get("verdict") != "no-objection":
                reasons.append("尚未核查外审意见 " + reply.get("review_id", ""))
    if expected:
        reasons.append("尚缺 " + "、".join(sorted(expected)))
    return reasons
