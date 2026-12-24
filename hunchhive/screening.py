"""Coordinator-recorded AI triage and version-bound, minimal blind inputs.

The coordinator supplies the interpretation. This module checks provenance and
obvious disclosures, not the scientific equivalence of two passages of prose.
"""
from __future__ import annotations

import os
import re
import unicodedata

from . import evidence, forum, receipts, revisions, rights, selection
from .store import digest, now, require, schema, string


def _project(store, db, pid):
    p = store.read(db, pid)
    community = p.get("community")
    owner = community.get("coordinator") if isinstance(community, dict) else None
    require(
        isinstance(owner, str) and owner.strip() and owner == os.environ.get("CODEX_THREAD_ID"),
        "仅登记委托的协调会话可记录 AI 遴选",
    )
    require(p["status"] == "running", "请在调查进行时登记 AI 遴选")
    from .engine import require_time

    require_time(p)
    return p


def _fold(value):
    return "".join(
        c for c in unicodedata.normalize("NFKC", value).casefold() if unicodedata.category(c) != "Cf"
    )


def _compact(value):
    return "".join(_fold(value).split())


def _text(value, field):
    value = string(value, field)
    require(_compact(value), f"{field}不能为空")
    return value


def _copied(fragment, joined, lines):
    # A digit, a name, or a common short response cannot veto other work.
    # Match a distinctive complete message or a complete line, never n-grams.
    size = sum(c.isalnum() for c in fragment)
    return size >= 4 and (fragment in lines or (len(fragment.encode()) >= 16 and fragment in joined))


def _public_only(db, p, authors, texts, *, lead=None):
    # Check only mail involving the coordinator or the actual submitters.
    # No mailbox material (including identities) is copied into the ledger.
    joined = _compact("".join(texts))
    lines = {_compact(line) for text in texts for line in text.splitlines()}
    require("hhm_" not in joined, "不得转交社区通行码")
    actors = {"host", *authors}
    slots = ",".join("?" for _ in actors)
    rows = db.execute(
        f"SELECT at,body FROM mailbox WHERE project=? AND "
        f"(sender IN ({slots}) OR recipient IN ({slots}))",
        (p["id"], *actors, *actors),
    )
    for at, body in rows:
        private = _compact(body)
        if not _copied(private, joined, lines):
            continue
        # Quoting a public observation back to its author must not taint that
        # observation. A later message cannot revoke already frozen material.
        if any(m["at"] < at and private in _compact(m["body"]) for m in p["messages"]):
            continue
        if (
            lead
            and lead["at"] < at
            and any(
                private in _compact(e["text"])
                for e in lead["evidence"]
                if p["sources"][e["source"]]["access"] == "public"
            )
        ):
            continue
        raise ValueError("不得转交私信内容")


def _submission(p, mid):
    require(isinstance(mid, str) and re.fullmatch(r"M[0-9]{3,}", mid), "请使用提交线索的主帖编号")
    m = forum.root(p, mid)
    require(
        m["id"] == mid
        and m.get("thread") == mid
        and m.get("submission") is True
        and m.get("live") is True
        and forum.valid(p, m),
        "仅接受有效的成员线索主帖",
    )
    t = p["tasks"].get(m["author"])
    require(
        t
        and t["role"] == "researcher"
        and t.get("live")
        and t.get("valid")
        and t.get("agent_id")
        and set(m["sources"]) <= set(forum.inputs(t)),
        "线索提交成员或材料不符",
    )
    # The live receipt covers the immutable post even after its author exits.
    original = {
        k: v for k, v in m.items() if k not in {"valid", "state", "changes", "live_receipt", "screening"}
    }
    require(m.get("live_receipt") == digest(original), "提交的原帖已经改变")
    return m


def _link(p, m, lead):
    """Only evidence rows count. Origin tasks and supporting files alone do not."""
    require(
        lead["status"] not in {"invalid", "hold", "reject"}
        and not lead.get("human_hold")
        and not lead.get("merged_into"),
        "线索已失效、合并或受研究者决定限制",
    )
    cited = {e["source"] for e in lead["evidence"]}
    shared = cited.intersection(m["sources"])
    # A live member may have received the entire public library. Where the
    # submission cites source IDs, use those rather than its whole access list.
    named = set(re.findall(r"(?<![A-Za-z0-9])S[0-9]{3,}(?![A-Za-z0-9])", m["body"]))
    if named:
        shared.intersection_update(named)
    require(shared and cited <= set(lead["sources"]), "成员原帖与本版证据缺少共同的原始材料")
    originals = {}
    for sid in sorted(cited):
        src = p["sources"].get(sid)
        require(
            src
            and src["status"] == "active"
            and rights._text(src, "raw") == lead["evidence_originals"].get(sid),
            "原始依据已失效或改变",
        )
        originals[sid] = digest([src["uri"], src["version"], src["raw"], src["view"]])
    return dict(
        lead=lead["id"],
        version=lead["version"],
        manuscript=evidence.manuscript(lead),
        sources=sorted(shared),
        originals=originals,
        receipt=m["live_receipt"],
        author=m["author"],
    )


def _merge_path(p, mid, target):
    path = {}
    while True:
        m = _submission(p, target)
        require(target != mid and target not in path, "线索不能合并到自身或形成循环")
        path[target] = m["author"]
        prior = m.get("screening", {})
        if prior.get("decision") != "merge":
            return path
        target = prior.get("target")


def _refresh_roots(p, mid, root):
    """A→B followed by B→C still records B as A's direct target, but displays C."""
    children = {}
    for m in p["messages"]:
        result = m.get("screening", {})
        if result.get("decision") == "merge":
            children.setdefault(result["target"], []).append(m)
    pending = [mid]
    while pending:
        for child in children.get(pending.pop(), []):
            result = child["screening"]
            # Preserve the destination at the time of the decision. Only the
            # derived current root changes, not its reason, time or history.
            result.setdefault("original_root", result["root"])
            result["root"] = root
            pending.append(child["id"])


def screen(store, pid, mid, spec):
    """Record an AI recommendation on a submitted topic, never a human decision."""
    require(isinstance(spec, dict), "初筛需要 JSON 对象")
    decision = spec.get("decision")
    require(decision in ("advance", "hold", "reject", "merge"), "无效的 AI 初筛决定")
    extra = {"advance": "lead version", "merge": "target"}.get(decision, "")
    schema(spec, "decision reason " + extra)
    reason = _text(spec["reason"], "初筛依据")
    with store.transaction() as db:
        p = _project(store, db, pid)
        m = _submission(p, mid)
        old = m.get("screening")
        history = (
            [] if not old else [*old.get("history", []), {k: v for k, v in old.items() if k != "history"}]
        )
        record = dict(decision=decision, reason=reason, at=now(), history=history)
        path = {}
        if decision == "merge":
            path = _merge_path(p, mid, spec["target"])
            record.update(target=spec["target"], root=next(reversed(path)))
        elif decision == "advance":
            lead = selection._target(p, spec["lead"], spec["version"])
            require(
                all(r["lead"] == lead["id"] for r in history if r["decision"] == "advance"),
                "同一提交须在原线索上修订，不能换号丢弃反证",
            )
            rights.Index(db).verify_inputs(pid, lead["sources"], store=store)
            record.update(_link(p, m, lead))
            # Keep the reverse binding even on a subsequent hold/reject/merge.
            # Otherwise a second accepted post could silently mask that reversal.
            lead.setdefault("submissions", {})[mid] = digest(record)
        receipts.dependencies(store, p, messages=[mid, *path])
        _public_only(db, p, {m["author"], *path.values()}, [reason])
        m["screening"] = record
        if decision == "merge" or (old and old["decision"] == "merge"):
            _refresh_roots(p, mid, record.get("root", mid))
        store.save(db, p, "screen", f"{mid} · {decision}")
    return record


def _check_links(p, lead):
    links = lead.get("submissions")
    require(links, "本版尚无经 AI 初筛推进的成员线索")
    for mid, binding in links.items():
        m = _submission(p, mid)
        record = m.get("screening", {})
        require(record.get("decision") == "advance" and digest(record) == binding, "成员线索的初筛决定已改变，须重新核实")
        expected = _link(p, m, lead)
        require(all(record.get(k) == v for k, v in expected.items()), "初筛对应的稿件版本或原始依据已改变")
        for old in record["history"]:
            if old["decision"] == "advance" and old["version"] != lead["version"]:
                require(
                    any(
                        v["version"] == old["version"] and evidence.manuscript(v) == old["manuscript"]
                        for v in lead.get("history", [])
                    ),
                    "缺少原初筛版本，不能丢弃历史核查意见",
                )


def check_candidate(p, lead):
    """Additional community gate. Existing evidence, receipts and human gates still apply."""
    if "community" not in p:
        return
    current = selection._target(p, lead["id"], lead["version"])
    require(current == lead, "候选稿与账本记录不符")
    _check_links(p, lead)
    blind_packet(lead)
    issues = revisions.issues(lead)
    require(not issues, " · ".join(issues))
    if lead.get("card"):
        require(lead["card"].get("confidence"), "请在送审正文中说明证据支持程度和主要不确定性")
    separated = set()
    ordinary = {"peer-reviewer", "auditor", "librarian", "re-measurer"}
    submitted = set()
    for review in lead.get("reviews", []):
        if review.get("version") != lead["version"]:
            continue
        context = selection.independence(p, review)["status"]
        if review["role"] == "mock-grader" or review.get("blind_check"):
            require(context == "separate_context", "参与讨论、复用上下文或无法核实的意见不能计作盲评")
        elif review["role"] in ordinary and review["answer"]["verdict"] == "support":
            submitted.add(review["role"])
            if context == "separate_context" and review.get("manuscript") == evidence.manuscript(lead):
                separated.add(review["role"])
            elif review["role"] == "re-measurer":
                require(False, "独立复测不能用讨论或未经核实的复算代替")
    missing = sorted(submitted - separated)
    require(not missing, "须有另开上下文的本版核查，讨论或无法核实的意见不能补足 " + "、".join(missing))


_DISCLOSURE = re.compile(
    r"@|(?:hh-|[tm])\d{3,}|d[0-9a-f]{16}|hhm_|"
    r"署名|作者(?:是|为|:|姓名|昵称)|提[交出]者|评审(?:人|员|意见|认为|建议)|盲评|主审|私信|论坛|"
    r"已有(?:评分|意见)|(?:得分|评分|打分|票数|可信度|主观概率|推荐等级)[:=为是达]?\d|"
    r"(?:建议|一致|强烈|全票)(?:采纳|支持|推荐|否决|通过)|请(?:给|打|评)\d|"
    r"""(?:author|reviewer|verdict|score|rating|probability|scientific|technical)["']?[:=]|"""
    r"(?:mock-grader|peer-reviewer|reviewers?(?:agree|recommend)|giveit\d)"
)


def _check_blind_text(p, lead, texts):
    text = _fold("\n".join(texts))
    joined = "".join(text.split())
    lines = {_compact(line) for text in texts for line in text.splitlines()}
    require(not _DISCLOSURE.search(joined), "中性稿含署名、通信标记或评价提示")
    names = [p["community"]["coordinator"]]
    # An evaluated model can have the same name as a submitter. Reject
    # disclosures about authorship without stripping legitimate comparisons.
    for mid in lead["submissions"]:
        task = p["tasks"][_submission(p, mid)["author"]]
        for model in (task.get("model"), task.get("actual_model")):
            if not model or model == "inherit":
                continue
            key = re.escape(_compact(model))
            disclosure = (
                r"(?:由|来自|起草|撰写|归属|作者|提出|提交|发起|研究者|成员|署名|writtenby|from|source:)"
                r"[^。！？]{0,18}"
                + key
                + "|"
                + key
                + r"[^。！？]{0,18}(?:撰写|作者|提出|提交|发起|主张|发现|观点|proposed|submitted)"
            )
            require(not re.search(disclosure, joined), "中性稿含成员身份提示")
    require(
        not re.search(
            r"(由模型[^。！？]{0,100}(?:提出|发现|提交)|作者模型|提交模型|requested_model|actual_model|proposedby|submittedby)",
            joined,
        ),
        "中性稿含成员身份提示",
    )
    for task in p["tasks"].values():
        names.extend(task.get(k) for k in ("host_name", "member_name", "alias", "agent_id", "thread"))
    for name in names:
        if name:
            key = _compact(name)
            if not key or key not in joined:
                continue
            # A nickname such as Li is not a reference to a person in
            # “likelihood”. Keep token boundaries for Latin-script names.
            if key.isascii() and key.isalnum() and len(key) >= 2:
                mentioned = re.search(r"(?<![a-z0-9])" + re.escape(_fold(name)) + r"(?![a-z0-9])", text)
            else:
                mentioned = len(key) >= 2 or key in lines
            require(not mentioned, "中性稿不可出现成员身份")
    # Check prior opinions, including superseded versions. Never copy these
    # into the blind material or include a matching excerpt in an error.
    opinions = [m["body"] for m in p["messages"] if m.get("reply")]
    opinions.extend(m["screening"]["reason"] for m in p["messages"] if m["id"] in lead["submissions"])
    for v in [*lead.get("history", []), lead]:
        opinions.extend(r["answer"]["summary"] for r in v.get("reviews", []))
        opinions.extend(r.get("text") for r in v.get("external", []))
        opinions.extend(r.get("rationale") for r in v.get("appraisals", []))
        opinions.extend(r.get("reason") for r in v.get("decisions", []))
    require(not any(text and _copied(_compact(text), joined, lines) for text in opinions), "中性稿不可转交已有评议")


def neutralize(store, pid, lid, version, spec):
    """Freeze the coordinator's neutral rendering before dispatching any blind rating."""
    schema(spec, "claim evidence rationale narrowing")
    claim = _text(spec["claim"], "中性主张")
    require(isinstance(spec["evidence"], list), "中性证据须为逐项对应的文本数组")
    rows = [_text(s, "中性证据") for s in spec["evidence"]]
    rationale = _text(spec["rationale"], "中性改写说明")
    narrowing = _text(spec["narrowing"], "收窄依据或保持原范围的理由")
    with store.transaction() as db:
        p = _project(store, db, pid)
        lead = selection._target(p, lid, version)
        _check_links(p, lead)
        require("neutralization" not in lead, "本版中性稿已冻结，变更须另修订稿件")
        require(
            not lead.get("grades")
            and not any(r["role"] == "mock-grader" or r.get("blind_check") for r in lead.get("reviews", []))
            and not any(
                t.get("lead") == lid
                and t.get("version") == version
                and (t["role"] == "mock-grader" or t.get("job", {}).get("blind_check"))
                for t in p["tasks"].values()
            ),
            "本版已有盲评或盲核任务，不能事后补换中性稿",
        )
        require(len(rows) == len(lead["evidence"]) and rows, "中性证据须逐项对应原稿")
        require(_compact(claim) != _compact(lead["claim"]), "请提供中性改写的主张")
        # Reuse the original measurement checks. A neutral rendering cannot
        # move or replace a preregistered reading with a different number.
        evidence.validate_plan(
            dict(evidence=[dict(text=s) for s in rows], measurements=lead.get("measurements", []))
        )
        receipts.dependencies(store, p, messages=lead["submissions"])
        authors = {m["author"] for m in p["messages"] if m["id"] in lead["submissions"]}
        _public_only(db, p, authors, [claim, *rows, rationale, narrowing], lead=lead)
        _check_blind_text(p, lead, [claim, *rows])
        rights.Index(db).verify_inputs(pid, lead["sources"], send=True, store=store)
        record = dict(
            lead=lid,
            version=version,
            manuscript=evidence.manuscript(lead),
            claim=claim,
            evidence=rows,
            rationale=rationale,
            narrowing=narrowing,
            at=now(),
        )
        record["binding"] = digest(record)
        lead["neutralization"] = record
        store.save(db, p, "neutralize", f"{lid} v{version}")
    return record


def blind_packet(lead):
    """No fallback to the original author text and no caller-supplied overrides."""
    record = lead.get("neutralization")
    require(
        isinstance(record, dict)
        and record.get("lead") == lead["id"]
        and record.get("version") == lead["version"]
        and record.get("manuscript") == evidence.manuscript(lead)
        and record.get("binding") == digest({k: v for k, v in record.items() if k != "binding"}),
        "本版本缺少有效的中性改写，或原稿及改写已改变",
    )
    return {"claim": record["claim"], "evidence": list(record["evidence"])}
