"""Ledger-based separation of human calibration examples from blind reviews."""
from __future__ import annotations

from graphlib import CycleError, TopologicalSorter
import json
import re

from . import roles
from .store import digest, require, schema, sha, string

_WORKFLOW_KINDS = frozenset(roles.RULES) | {
    "analysis", "answer", "appraisal", "external", "feedback", "grade",
    "grading", "prompt", "receipt", "response", "review", "tool-output",
}
_TEXT_FIELDS = ("body", "next", "rationale", "reason", "summary", "text")
_JSON_START = re.compile(r'[\[{]')
_MAX_JSON_FAILURES = 10000
_INTERNAL = re.compile(r"(?:(P[0-9]+)/)?(HH-[0-9]+)", re.I | re.ASCII)
_RESERVED = re.compile(r"^P\d+\s*[/\\]|(?:^|[/\\])\s*HH\s*-", re.I)


def validate_reference(reference):
    """Validate the immutable case identifier and version declared by the operator."""
    schema(reference, "lead version")
    lid = string(reference["lead"], "校准参考条目编号", 180)
    require(lid == reference["lead"], "校准参考条目编号不能带首尾空白")
    require(not _RESERVED.search(lid) or _INTERNAL.fullmatch(lid),
            "账本内校准参考须填写 HH-编号 或 P编号/HH-编号")
    version = reference["version"]
    require(type(version) is int and version > 0, "校准参考条目版本须为正整数")


def _lead_family(p, lead):
    # Current merges are explicit identity links. An undone merge no longer joins the leads.
    family = {lead["id"]}
    while True:
        linked = set(family)
        for lid, other in p["leads"].items():
            main = other.get("merged_into")
            if main and (main in family or lid in family):
                linked.update((lid, main))
        if linked == family:
            return family
        family = linked


def _versions(lead):
    return (lead, *lead.get("history", ()))


def _public_imports(index, pid, destination, roots, store):
    """Map public evidence to the local snapshots used by share, including reused copies."""
    upstream = index.verify_inputs(pid, roots, send=True, store=store)
    require(all(index.items[k]["access"] == "public" for k in upstream),
            "跨委托校准参考仅可使用公开材料")

    # share can reuse a pre-existing public entry without writing shared_from.
    # Require the entire parent mapping, not just a similar URI or an alias.
    def identity(item):
        return digest([item.get(k) for k in ("uri", "version", "kind", "raw", "view", "masked", "transformation")])

    copies = {identity(item): sid for sid, item in index.items.items()
              if index.owner[sid] == destination and item["status"] == "active" and item["access"] == "public"}
    mapped = {key: copies.get(identity(index.items[key])) for key in upstream}
    require(all(mapped.values()), "跨委托校准参考须先共享对应的公开材料")
    for key, local in mapped.items():
        original, copy = index.items[key], index.items[local]
        require(original.get("grant") == copy.get("grant") and
                set(copy.get("parents", ())) == {mapped[k] for k in original.get("parents", ())} and
                all(copy.get(k) == mapped.get(original.get(k)) for k in ("code", "benchmark")),
                "跨委托校准参考的来源或授权不一致")
    return {mapped[key] for key in roots}


def _reference_sources(index, p, reference, *, store, targets=(), send=False):
    """Resolve the named version. Old evidence counts for overlap, never as a live parent."""
    validate_reference(reference)
    match = _INTERNAL.fullmatch(reference["lead"])
    if not match:
        return set(), set()

    qualifier, lid = match.groups()
    lid = lid.upper()
    require(lid not in targets, "人工校准样例不能引用待评线索或其合并条目的任何版本")
    owners = [q for q in index.projects if lid in q["leads"]]
    require(len(owners) == 1 and (not qualifier or qualifier.upper() == owners[0]["id"]),
            "校准参考条目未登记或所属委托不符")
    owner = owners[0]
    pid = owner["id"]
    lead = owner["leads"][lid]
    require(lead.get("version") == reference["version"], "校准参考条目版本已改变或不存在")
    family = _lead_family(owner, lead)
    require(family.isdisjoint(targets), "人工校准样例不能引用待评线索或其合并条目的任何版本")

    # Only evidence belongs here. Review dependencies can include this very
    # example and are not part of the case independently appraised by a human.
    roots, past = set(), set()
    for key in family:
        member = owner["leads"].get(key)
        require(member and member.get("status") in {"open", "candidate", "endorsed", "finding", "hold", "reject"}
                and member.get("sources"), "校准参考条目或合并条目已失效或缺少依据")
        roots.update(member["sources"])
        for previous in member.get("history", ()):
            past.update(previous.get("sources", ()))

    if pid == p["id"]:
        # Ignore unrelated changes to the reference's reviews or decisions.
        require(lid in p["leads"] and _lead_family(p, p["leads"][lid]) == family and
                all(p["leads"].get(key, {}).get(field) == owner["leads"][key].get(field)
                    for key in family for field in ("version", "sources", "merged_into", "status")),
                "校准参考条目有变动，请重新读取")
    else:
        roots = _public_imports(index, pid, p["id"], roots, store)

    index.verify_inputs(p["id"], roots, send=send, store=store)
    return roots, past


def internal_reference_source_ids(index, p, reference, *, store=None):
    """Local parents to union with operator-supplied parents before registration."""
    roots, _ = _reference_sources(index, p, reference, store=store)
    return sorted(roots)


def _lineage(index, src):
    try:
        return {src["id"], *index.related(src, papers=True, upstream=True)}
    except KeyError:
        raise ValueError("校准材料或线索材料的上游来源未登记") from None


def _load(store, key):
    try:
        return store.load(key)
    except (OSError, ValueError):
        raise ValueError("无法核验校准所需的材料或工作记录快照") from None


def _fold(value):
    return " ".join(value.split())


def _known_artifacts(store, projects, pid, target_leads, exclude_task, reference):
    """Index records, substantive text fields and immutable workflow blobs."""
    hashes, texts = set(), set()
    match = _INTERNAL.fullmatch(reference["lead"])
    allowed = (match[2].upper(), reference["version"]) if match else None

    def add_text(value):
        if isinstance(value, str) and value.strip():
            texts.add(_fold(value))

    def add_record(record):
        hashes.add(digest(record))
        for key in _TEXT_FIELDS:
            add_text(record.get(key))

    for project in projects:
        local = project["id"] == pid
        for tid, task in project["tasks"].items():
            if local and tid == exclude_task:
                continue
            hashes.update(task[key] for key in ("prompt", "receipt") if task.get(key))
            answer = task.get("answer")
            if answer:
                add_record(answer)
                for row in answer.get("observations", ()):
                    add_record(row)
                for row in answer.get("measurements", ()):
                    hashes.add(digest(row))
            elif task.get("receipt") and (task.get("lead") in target_leads or
                                          task.get("role") in roles.REVIEW | {"external"}):
                # Failed settlement can retain a response without a task answer.
                try:
                    receipt = json.loads(_load(store, task["receipt"]))
                    require(isinstance(receipt, dict), "已有答复回执格式无效")
                except (ValueError, RecursionError):
                    # Keep the fingerprint, but a broken unrelated failed job
                    # is not a dependency of this submission.
                    if local and task.get("lead") in target_leads:
                        raise ValueError("无法核验已有答复回执") from None
                    continue
                answer = receipt.get("result")
                if isinstance(answer, dict):
                    add_record(answer)
                else:
                    add_text(answer)
                    add_text(receipt.get("text"))

        for note in project["messages"]:
            if not (local and exclude_task is not None and note.get("author") == exclude_task):
                add_record(note)
        for lid, other in project["leads"].items():
            target = local and lid in target_leads
            for version in _versions(other):
                for key in ("reviews", "grades", "external", "appraisals", "decisions"):
                    if key == "decisions" and not target:
                        continue
                    for record in version.get(key, ()):
                        # A known human appraisal is usable only for its own
                        # live case, even if someone relabels an old snapshot.
                        if (key == "appraisals" and not target and version is other and
                                (lid, version["version"]) == allowed and
                                (record.get("lead"), record.get("version")) == allowed and
                                record.get("independent") is True and record.get("human") is True):
                            continue
                        if local and exclude_task is not None and record.get("task") == exclude_task:
                            continue
                        add_record(record)
                        if "answer" in record:
                            add_record(record["answer"])
                        if record.get("disposition"):
                            add_record(record["disposition"])
                if target:
                    for key in ("title", "claim"):
                        add_text(version.get(key))
                    for row in version.get("evidence", ()):
                        add_record(row)
                    for row in version.get("measurements", ()):
                        hashes.add(digest(row))
    return hashes, texts


def _json_values(text):
    """Find complete JSON values within plaintext, fences, and JSONL."""
    decoder = json.JSONDecoder()
    pos = len(text) - len(text.lstrip())
    if text[pos:pos + 1] == '"':
        try:
            obj, pos = decoder.raw_decode(text, pos)
        except ValueError:
            pass
        else:
            yield obj

    failures = 0
    while match := _JSON_START.search(text, pos):
        try:
            obj, pos = decoder.raw_decode(text, match.start())
        except ValueError:
            failures += 1
            require(failures < _MAX_JSON_FAILURES, "校准材料包含过多无法核验的 JSON 片段")
            pos = match.end()
        except RecursionError:
            raise ValueError("校准材料的 JSON 嵌套过深") from None
        else:
            yield obj


def _matches(data, hashes, texts, *, appraisal_ids=None, version=None):
    if sha(data.strip()) in hashes:
        return True
    # Decode spans of UTF-8 text even if raw snapshots contain some binary bytes.
    # A BOM can also identify a UTF-16 or UTF-32 document.
    if data.startswith((b"\x00\x00\xfe\xff", b"\xff\xfe\x00\x00")):
        encoding = "utf-32"
    elif data.startswith((b"\xfe\xff", b"\xff\xfe")):
        encoding = "utf-16"
    else:
        encoding = "utf-8-sig"
    text = data.decode(encoding, errors="replace")
    if _fold(text) in texts or any(_fold(line) in texts for line in text.splitlines()):
        return True
    pending = list(_json_values(text))
    while pending:
        value = pending.pop()
        if isinstance(value, str):
            if _fold(value) in texts or sha(value.strip().encode(errors="replace")) in hashes:
                return True
            pending.extend(_json_values(value))
        elif isinstance(value, list):
            pending.extend(value)
        elif isinstance(value, dict):
            # An independently supplied appraisal can name a ledger case even
            # when its exact text has never been stored by selection.appraise.
            lid = value.get("lead")
            if (appraisal_ids is not None and value.get("human") is True and
                    isinstance(lid, str) and _RESERVED.search(lid.strip()) and
                    (lid.upper() not in appraisal_ids or type(value.get("version")) is not int or
                     value["version"] != version or value.get("independent") is not True)):
                return True
            try:
                if digest(value) in hashes:
                    return True
            except (ValueError, UnicodeError, RecursionError):
                # Non-canonical outer objects can still wrap a valid record.
                pass
            pending.extend(value.values())
    return False


def _resolve_lineage(store, index, p, lineage, *, targets=(), selected=None):
    # Follow implicit edges too, including old entries without parents and
    # aliases registered after dispatch. Never recurse into another grade.
    overlap = set()
    pending = sorted(k for k in lineage if "reference" in index.items[k] and k != selected)
    if selected:
        pending.append(selected)
    links = {}
    while pending:
        key = pending.pop()
        if key in links:
            continue
        item = index.items[key]
        roots, past = _reference_sources(index, p, item["reference"], store=store,
                                         targets=targets, send=True)
        linked = set()
        for root in roots:
            require(item["access"] != "public" or index.items[root]["access"] == "public",
                    "校准样例不能放宽参考材料权限")
            linked.update(_lineage(index, index.items[root]))
        links[key] = {k for k in linked if "reference" in index.items[k]}
        pending.extend(links[key] - links.keys())
        lineage.update(linked)
        for root in past:
            require(root in index.items, "校准参考旧版的依据未登记")
            overlap.update(_lineage(index, index.items[root]))
    try:
        TopologicalSorter(links).prepare()
    except CycleError:
        raise ValueError("校准参考材料存在循环引用") from None

    return lineage, overlap | lineage


def validate(store, index, p, lead, src, *, exclude_task=None):
    """Check fresh ledger evidence. Return None or raise ValueError; never write."""
    if src is None:
        return
    require(isinstance(src, dict) and src.get("kind") == "human-calibration" and
            src.get("masked") is True and src.get("raw") != src.get("view"),
            "使用单独登记并匿名化的人工校准样例")
    reference = src.get("reference")
    require(reference is not None, "人工校准样例须登记 reference 条目及版本")
    sid, pid = src.get("id"), p["id"]
    require(isinstance(sid, str) and index.owner.get(sid) == pid and index.items.get(sid) == src,
            "人工校准样例须属于本委托且与当前登记一致")
    index.verify_inputs(pid, [sid], send=True)

    require(isinstance(lead, dict) and isinstance(lead.get("id"), str), "人工校准需要指定待评线索")
    lid = lead["id"]
    current = next((project for project in index.projects if project["id"] == pid), None)
    latest = current["leads"].get(lid) if current else None
    require(latest and latest["version"] == lead.get("version"), "待评线索版本已改变")
    family = _lead_family(current, latest) | _lead_family(p, lead)

    if exclude_task is not None:
        require(isinstance(exclude_task, str), "重验需要有效盲评任务编号")
        task = current["tasks"].get(exclude_task) or p["tasks"].get(exclude_task)
        require(task and task.get("role") == "mock-grader" and task.get("lead") == lid and
                task.get("version") == lead["version"] and task.get("job", {}).get("calibration") == sid,
                "只能排除正在重验的校准盲评自身")

    lineage, overlap = _resolve_lineage(store, index, p, _lineage(index, src), targets=family, selected=sid)
    target_sources = set()
    for state in (current, p):
        for key in family:
            if key in state["leads"]:
                for version in _versions(state["leads"][key]):
                    target_sources.update(version.get("sources", ()))
    evidence = set()
    for key in target_sources:
        item = index.items.get(key)
        require(item is not None, "待评线索的材料未登记，无法核验校准样例")
        evidence.update(_lineage(index, item))
    _, target_overlap = _resolve_lineage(store, index, p, evidence)
    require(overlap.isdisjoint(target_overlap), "校准样例与待评线索使用了同源材料")

    # A packet built from an older project copy must still see newer indexed
    # evidence. Conversely, a caller's transaction may have unsaved additions.
    projects = index.projects if p == current else (*index.projects, p)
    hashes, texts = _known_artifacts(store, projects, pid, family, exclude_task, reference)
    appraisal_ids = set()
    match = _INTERNAL.fullmatch(reference["lead"])
    if match:
        ref_id = match[2].upper()
        owner = next(q["id"] for q in index.projects if ref_id in q["leads"])
        appraisal_ids = {ref_id, f"{owner}/{ref_id}"}
    inspected = set()
    for key in [sid, *sorted(lineage - {sid})]:
        item = index.items[key]
        require(item["kind"].strip().casefold() not in _WORKFLOW_KINDS,
                "校准样例的别名或上游登记为工作记录、评分或答复")
        for blob in {item["raw"], item["view"]} - inspected:
            data = _load(store, blob)
            require(blob not in hashes and not _matches(
                data, hashes, texts, appraisal_ids=appraisal_ids if key == sid else None,
                version=reference["version"]),
                    "校准样例的原件、匿名视图或上游含已有工作记录、人工评价、评分或答复")
            inspected.add(blob)
