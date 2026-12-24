"""Workspace-local material identity, permissions and direct reading checks."""
from __future__ import annotations

from collections import defaultdict
import json
import re
from urllib.parse import unquote, urlsplit

from .store import digest, require, sha, string

WITHDRAWN = {"withdrawn", "retracted"}
ORIGINAL = {"raw", "record"}
RECORDS = ORIGINAL | {"benchmark", "experiment"}


def paper_key(uri):
    """Recognize resolver, URN and version aliases without a network lookup."""
    u = urlsplit(uri)
    host = (u.hostname or "").lower().rstrip(".")
    path = unquote(u.path).strip("/")
    if u.scheme == "urn" and path.lower().startswith(("doi:", "arxiv:")):
        path = path[4:] if path.lower().startswith("doi:") else "10.48550/" + path.replace(":", ".", 1)
    elif host in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}:
        path = re.sub(r"^(abs|pdf|html)/", "10.48550/arxiv.", path, flags=re.I)
    elif host not in {"doi.org", "dx.doi.org", "www.doi.org"}:
        return uri.split("#")[0].rstrip("/")
    path = path.casefold()
    match = re.fullmatch(r"10\.48550/arxiv\.([0-9]{4}\.[0-9]+|[a-z.-]+/[0-9]{7})(?:v\d+)?(?:\.pdf)?", path)
    return "arxiv:" + match[1] if match else "doi:" + path


def _hashes(item):
    return {item["raw"], item["view"], *item.get("text_hashes", {}).values()}


def _text(item, field):
    return item.get("text_hashes", {}).get(field, item[field])


def index_text(item, raw, view):
    """Also match the text after the dispatcher's whitespace trimming."""
    for field, data in (("raw", raw), ("view", view if view is not None else raw)):
        if len(data) <= 1200000:
            try:
                text = data.decode().strip().encode()
            except UnicodeDecodeError:
                continue
            if text and text != data:
                item.setdefault("text_hashes", {})[field] = sha(text)
    if item["masked"]:
        require(_text(item, "raw") != _text(item, "view"), "匿名观察材料不能与原件相同")


class Index:
    """Source IDs are workspace-wide. Task and message IDs are project-local."""

    def __init__(self, db):
        from .engine import projects
        self.projects = projects(db)
        self.items = {}
        self.owner = {}
        self.by_hash = defaultdict(set)
        self.by_paper = defaultdict(set)
        self.children = defaultdict(set)
        self._first_mappings = {}
        for p in self.projects:
            for sid, s in p["sources"].items():
                self.items[sid] = s
                self.owner[sid] = p["id"]
                for key in _hashes(s):
                    self.by_hash[key].add(sid)
                self.by_paper[paper_key(s["uri"])].add(sid)
                for parent in s.get("parents", []):
                    self.children[parent].add(sid)
                identity = self._mapping(s)
                if identity is not None:
                    self._first_mappings[identity] = min(self._first_mappings.get(identity, s["at"]), s["at"])

    @staticmethod
    def _mapping(item):
        """Nothing here grants access. Only a verified public original can
        establish an earlier provenance for its exact raw-to-view mapping.
        """
        if (item.get("status") != "active" or item.get("access") != "public"
                or item.get("kind") not in RECORDS or not item.get("at")
                or item.get("parents") or item.get("restricted_by") or item.get("grant")):
            return None
        return (item["raw"], item["view"], item.get("masked",False), item["kind"],
                digest(item.get("transformation")), item.get("license"), item.get("version"), paper_key(item["uri"]))

    def original_at(self,item):
        """Use only for circularity, never to backdate another project's permissions."""
        return self._first_mappings.get(self._mapping(item),item.get("at"))

    def related(self, item, *, papers=False, downstream=False, upstream=False):
        """Close over byte aliases, optionally paper aliases and directed derivations."""
        seen = set()
        pending = set()
        hashes, works = set(), set()

        def expand(s):
            for key in _hashes(s) - hashes:
                hashes.add(key)
                pending.update(self.by_hash[key] - seen)
            if papers:
                work = paper_key(s["uri"])
                if work not in works:
                    works.add(work)
                    pending.update(self.by_paper[work] - seen)
            if downstream:
                pending.update(self.children[s["id"]] - seen)
            if upstream:
                pending.update(set(s.get("parents", [])) - seen)

        expand(item)
        while pending:
            sid = pending.pop()
            seen.add(sid)
            expand(self.items[sid])
        return seen

    def restrictions(self, pid, item):
        peers = self.related(item)
        require(not any(self.items[k]["status"] in WITHDRAWN for k in self.related(item, papers=True)),
                "同一材料已有撤回记录")
        require(not any(self.items[k]["status"] in {"blocked", "superseded"} and
                        not self.items[k].get("restricted_by") for k in peers), "相同内容已失效，须核实新版本")
        # A prior copy of a derived result can carry a later upstream restriction
        # even if the result shares no bytes with its parent.
        for limit in {self.items[k]["restricted_by"] for k in peers if "restricted_by" in self.items[k]}:
            peers.update(self.related(self.items[limit]))
        conflicts = set()
        for sid in peers:
            other = self.items[sid]
            require(not (other["masked"] and _text(other, "raw") == _text(item, "view") and
                         item["access"] != "local"), "不能把匿名材料的原件改名用作视图")
            if other["access"] == "local" and item["access"] != "local":
                conflicts.add(sid)
            if other["access"] == "authorized" and (
                    item["access"] == "public" or item["access"] == "authorized" and self.owner[sid] != pid):
                # Independently approved use in a second project does not revoke the first.
                if item["access"] == "authorized" and item["id"] in other.get("grant", {}).get("overrides", []):
                    continue
                conflicts.add(sid)
        return conflicts

    def check(self, pid, item):
        """Recheck a stored item before reuse, including copies from older ledgers."""
        self.check_tool(item)
        conflicts = self.restrictions(pid, item)
        grant = item.get("grant", {})
        require(not conflicts or (conflicts <= set(grant.get("overrides", [])) and
                grant.get("scope") == _scope(grant.get("project"), item) and
                (grant["project"] == pid or item["access"] == "public")), "材料受限，须有新的明确授权")

    def verify_inputs(self, pid, ids, *, send=False, store=None):
        """Rebuild the effective authority for every root and parent at the time of use."""
        seen, pending = set(), set(ids)
        while pending:
            sid = pending.pop()
            if sid in seen:
                continue
            seen.add(sid)
            require(self.owner.get(sid) == pid, "未登记或不属于本委托的材料")
            item = self.items[sid]
            require(item["status"] == "active", f"{sid} 未核实或已失效")
            require(not send or item["access"] in {"public", "authorized"}, f"{sid} 只可在本地使用")
            self.check(pid, item)
            pending.update(item.get("parents", ()))
        if store is not None:
            self.check_snapshots(store, pid, seen, send=send)
        return seen

    def check_snapshots(self, store, pid, keys, *, send=False):
        """Check only this dependency closure, including every explicit parent."""
        checked = set()
        for sid in sorted(keys):
            item = self.items[sid]
            for field in ("raw", "view"):
                key = item[field]
                if key not in checked:
                    try:
                        store.load(key)
                    except (OSError, ValueError) as exc:
                        raise ValueError(f"{sid} 的 {field} 档案缺失或已改变 · {key[:12]}") from exc
                    checked.add(key)
            if (item.get("masked") and item["kind"] in ORIGINAL and
                    not item.get("parents") and (send or item["access"] != "local")):
                require_direct(store, {"id":pid}, item, index=self)

    def check_tool(self, item):
        if item["kind"] != "tool-output":
            require(not any(k in item for k in ("benchmark", "code", "check")), "工具附属字段仅用于工具产物")
            return
        parents = set(item.get("parents", []))
        code, check = item.get("code"), item.get("benchmark")
        require(item.get("check") == "passed" and isinstance(code, str) and isinstance(check, str)
                and code != check and {code, check} <= parents and len(parents) >= 3,
                "须分别提供原材料、程序与独立检验的记录")
        inputs = parents - {code, check}
        require(self.items[code]["kind"] == "code" and
                self.items[check]["kind"] in {"benchmark", "record", "experiment"} and
                all(self.items[k]["kind"] in RECORDS for k in inputs), "须提供程序、原始输入和基准核验凭据")
        # Re-labelling a copy, swapping raw/view or omitting a parent cannot
        # turn the target into its own independent test of the program.
        program = self.related(self.items[code])
        control = self.related(self.items[check], upstream=True)
        targets = set()
        for sid in inputs:
            targets.update(self.related(self.items[sid], upstream=True))
        require(all(self.items[k]["kind"] == "code" for k in program) and
                all(self.items[k]["kind"] in RECORDS for sid in parents - {code}
                    for k in self.related(self.items[sid])), "程序或核验材料的类型与已有记录冲突")
        require(not (program & targets or control & targets or self.related(item) & parents),
                "程序、独立检验、原始输入与产物不能互为副本，核验和输入须相互独立")
        require(all(_hashes(self.items[k]).isdisjoint(_workflow_hashes(
                    self.projects, before=self.original_at(self.items[k]))) for k in parents - {code}),
                "工作记录、反馈或评分不能作为工具输入或核验凭据")

    def register(self, p, item, authorization, human):
        require(type(human) is bool, "授权确认须为布尔值")
        self.check_tool(item)
        if item["status"] in WITHDRAWN | {"blocked", "superseded"}:
            require(authorization is None and not human, "失效记录不能附加授权")
            return
        conflicts = self.restrictions(p["id"], item)
        if not conflicts and authorization is None and not human:
            return
        require(item["status"] == "active" and item["access"] != "local" and human is True and
                isinstance(authorization, bytes) and authorization.strip(), "材料受限，须有新的明确授权和凭据")
        evidence, trimmed = sha(authorization), sha(authorization.strip())
        keys = {evidence, trimmed}
        require(keys.isdisjoint(_hashes(item)) and keys.isdisjoint(self.by_hash) and
                keys.isdisjoint(_workflow_hashes(self.projects)) and
                not re.fullmatch(rb"(?:P\d+/)?(?:[PSTMJ]|HH-)\d+", authorization.strip()) and
                authorization.strip() not in (v.strip().encode() for v in item.values() if isinstance(v, str)) and
                all(trimmed != s.get("grant", {}).get("trimmed") for s in self.items.values()),
                "请提供未使用过的独立授权凭据")
        # Keep the proof with the operator. Never forward its contents as source data.
        item["grant"] = dict(project=p["id"], scope=_scope(p["id"], item),
                             evidence=evidence, trimmed=trimmed, overrides=sorted(conflicts), human=True)


def _scope(pid, item):
    return digest([pid, *(item[k] for k in ("uri", "version", "raw", "view", "kind", "masked", "access"))])


def _workflow_hashes(projects, *, before=None):
    """Known artifacts at the time of registration.

    Copying an existing record into a post/review does not change its origin.
    Conversely, posting an observation then registering the bytes as an
    original is circular. Missing or tied timestamps fail closed. Other
    gates (permissions, aliases, withdrawal) always examine the full ledger.
    """
    def already_known(stamp):
        return not before or not stamp or stamp <= before

    for p in projects:
        for task in p["tasks"].values():
            if already_known(task.get("started_at")):
                yield task.get("prompt")
            if not already_known(task.get("updated_at")):
                continue
            yield task.get("receipt")
            if task.get("answer"):
                yield digest(task["answer"])
                for observation in task["answer"].get("observations", []):
                    yield sha(observation["text"].strip().encode())
                for measure in task["answer"].get("measurements", []):
                    yield digest(measure)
                for field in ("summary", "next"):
                    if field in task["answer"]:
                        yield sha(task["answer"][field].strip().encode())
        for note in p["messages"]:
            if already_known(note.get("at")):
                yield sha(note["body"].strip().encode())
        for lead in p["leads"].values():
            for version in [lead, *lead.get("history", [])]:
                for field in ("reviews", "grades", "external", "decisions", "appraisals"):
                    for entry in version.get(field, []):
                        stamp = entry.get("at") or p["tasks"].get(entry.get("task"),{}).get("updated_at")
                        if not already_known(stamp):
                            continue
                        yield digest(entry)
                        for k in ("summary", "text", "reason", "rationale"):
                            if isinstance(entry.get(k), str):
                                yield sha(entry[k].strip().encode())
                if not already_known(version.get("at")):
                    continue
                for field in ("claim", "title"):
                    if version.get(field):
                        yield sha(version[field].strip().encode())
                for observation in version.get("evidence", []):
                    yield sha(observation["text"].strip().encode())
                for measure in version.get("measurements", []):
                    yield digest(measure)


def require_direct(store, p, src, *, index=None):
    """Validate the exact registered observer input. Raises ValueError on refusal."""
    require(src.get("kind") in ORIGINAL and not src.get("parents") and src.get("masked") is True and
            src["raw"] != src["view"], "直接初读只接收独立原始记录的匿名观察材料")
    string(src.get("transformation"), "匿名观察材料的制备说明")
    if index is None:
        with store.transaction(False) as db:
            index = Index(db)
    pid, sid = p["id"], src["id"]
    require(index.owner.get(sid) == pid and index.items[sid] == src and src["status"] == "active"
            and src["access"] in {"public", "authorized"}, "直接初读材料未获准或已失效")
    index.check(pid, src)
    for key in index.related(src):
        other = index.items[key]
        require(other["kind"] in ORIGINAL and not other.get("parents"),
                "分析、反馈、评分或派生材料不能改名作为原始记录")
        original, excerpt = _text(other, "raw"), _text(other, "view")
        require(original != _text(src, "view") and
                (excerpt == original or excerpt != _text(src, "raw")) and
                (excerpt != _text(src, "view") or original == _text(src, "raw")),
                "匿名视图与原件的映射冲突")
    raw, view = store.load(src["raw"]), store.load(src["view"])
    require(raw.strip() != view.strip(), "匿名观察材料不能与原件相同")
    keys = _hashes(src)
    for data in (raw, view):
        keys.add(sha(data.strip()))
        if data.lstrip().startswith(b"{"):
            try:
                obj = json.loads(data)
            except (ValueError, RecursionError):
                continue
            keys.add(digest(obj))
    require(keys.isdisjoint(_workflow_hashes(index.projects, before=index.original_at(src))),
            "工作记录、反馈或评分不能作为初读材料")


def propagate(store, db, src, status, reason):
    """Apply an invalidation in the caller's write transaction."""
    require(status in WITHDRAWN | {"superseded", "blocked"}, "失效状态无效")
    index = Index(db)
    direct = index.related(src, papers=status in WITHDRAWN)
    affected = index.related(src, papers=status in WITHDRAWN, downstream=True)
    return _apply(store, db, index, direct, affected, status, reason)


def restrict(store, db, src):
    """A later restriction also closes older routes through copies and descendants."""
    index = Index(db)
    pid = index.owner[src["id"]]
    affected = index.related(src, downstream=True)
    direct = set()
    for sid in affected:
        old = index.items[sid]
        if old["status"] != "active" or old["access"] == "local":
            continue
        if old["access"] == "public" or src["access"] == "local":
            direct.add(sid)
    if not direct:
        return {}
    return _apply(store, db, index, direct, direct, "blocked",
                  f"{pid}/{src['id']} 登记了更严格的权限", restriction=src["id"])


def _apply(store, db, index, direct, affected, status, reason, *, restriction=None):
    from .engine import _invalidate
    changed = {}
    for p in index.projects:
        ids = []
        for sid, s in p["sources"].items():
            if sid not in affected or s["status"] in WITHDRAWN:
                continue
            state = status if sid in direct else "blocked"
            if s["status"] == state and not (s.get("restricted_by") and not restriction):
                continue
            s.update(status=state, reason=reason)
            if restriction:
                s["restricted_by"] = restriction
            else:
                s.pop("restricted_by", None)
            ids.append(sid)
        if ids:
            _invalidate(p, ids, reason)
            if any(k in direct for k in ids):
                changed[p["id"]] = [k for k in ids if k in direct]
            store.save(db, p, "invalidate", f"{' '.join(ids)} · {status} · {reason}")
    return {"affected": changed}


def _canonical_keys(data):
    """Check serialized workflow objects even if JSON was reformatted for the new view."""
    keys = {sha(data), sha(data.strip())}
    if len(data) <= 1200000 and data.lstrip().startswith((b"{", b"[")):
        try:
            keys.add(digest(json.loads(data)))
        except (ValueError, UnicodeDecodeError, RecursionError):
            pass
    return keys


def require_measurement(store, pid, sources, *, index=None):
    """Follow aliases AND the provenance of every view entering an independent measurement."""
    if index is None:
        with store.transaction(False) as db:
            index = Index(db)
    forbidden = {}
    inspected = set()
    for sid in sources:
        src = index.items.get(sid)
        require(src and index.owner[sid] == pid and src["status"] == "active" and
                src["kind"] in RECORDS and src["access"] in {"authorized", "public"},
                "复测须使用本委托获准的有效原始记录")
        index.check(pid, src)
        aliases = index.related(src)
        lineage = index.related(src, upstream=True)
        # Type conflicts, withdrawals, access restrictions and conflicting mappings
        # apply to the full alias graph. Work products count against the selected
        # mapping and its real ancestors, not against a different later projection
        # that was never shown to the measurer.
        inputs = set()
        todo = [sid]
        while todo:
            target = todo.pop()
            if target not in inputs:
                inputs.add(target)
                todo.extend(index.items[target].get("parents", ()))
        for key in lineage:
            item = index.items[key]
            # Code may document a projection, but neither code nor a result summary is a record.
            require(item["kind"] in RECORDS or (key not in aliases and item["kind"] == "code"),
                    "复测输入与分析、评分或其他非原始记录具有相同内容或上游关系")
            if item["kind"] == "code":
                continue
            if item.get("parents"):
                string(item.get("transformation"), "复测投影须注明逐行转换方法及映射")
                require(any(index.items[parent]["kind"] in RECORDS for parent in item["parents"]),
                        "逐行投影须关联原始输入")
            if key not in inputs:
                continue
            stamp = index.original_at(item)
            if stamp not in forbidden:
                forbidden[stamp] = set(_workflow_hashes(index.projects, before=stamp))
            for blob in (item["raw"], item["view"]):
                if (blob, stamp) in inspected:
                    continue
                keys = _canonical_keys(store.load(blob))
                require(keys.isdisjoint(forbidden[stamp]), "工作记录、反馈、答案或评分不能用于独立复测")
                inspected.add((blob, stamp))
    return True


def validate_measurements(store, pid, lead, index):
    """A newly recorded alias can reveal a source was circular after a job completed."""
    for review in lead["reviews"]:
        if review["role"] == "re-measurer" and review.get("version") == lead["version"]:
            require_measurement(store, pid, review.get("sources", []), index=index)


def quarantine_changed_tools(store, db, added):
    """A new alias can disqualify an independent validation set after registration."""
    index = Index(db)
    affected = set()
    for sid in index.related(added, downstream=True):
        item = index.items[sid]
        if item["kind"] != "tool-output" or item["status"] != "active":
            continue
        try:
            index.verify_inputs(index.owner[sid], [sid])
        except ValueError:
            affected.update(index.related(item, downstream=True))
    if affected:
        _apply(store, db, index, affected, affected, "blocked",
               "新材料改变了工具输入或对照的独立性，须重新核查")
    return sorted(affected)


def suspend_conflicting_readings(store, db, added):
    """Revoke stale observations when another entry reveals an identity collision.

    The raw bytes and receipts survive. A clean re-registration and reading
    can support a new version without restoring the disputed opinion.
    """
    from .engine import _invalidate
    index = Index(db)
    disputed = set()
    for sid in index.related(added):
        item = index.items[sid]
        if (sid == added["id"] or item["status"] != "active" or not item["masked"]
                or item["kind"] not in ORIGINAL or item.get("parents") or item["access"] == "local"):
            continue
        try:
            require_direct(store, {"id":index.owner[sid]}, item, index=index)
        except (OSError, ValueError):
            disputed.add(sid)
    if not disputed:
        return []
    reason = "后登记的材料与匿名初读资格冲突，旧意见暂停采用"
    for p in index.projects:
        ids = disputed.intersection(p["sources"])
        if not ids:
            continue
        for sid in ids:
            p["sources"][sid].update(status="unknown", reason=reason, dispute=added["id"])
        _invalidate(p, ids, reason)
        store.save(db, p, "disputed", " ".join(sorted(ids)) + " · " + reason)
    return sorted(disputed)



def validate_opinions(store, index, project, lead):
    """Use one gate at qualification, re-endorsement, preflight and final publication."""
    from .calibration import validate
    from .receipts import confirm
    confirm(store, project, lead)
    validate_measurements(store, project["id"], lead, index)
    for grade in lead.get("grades", []):
        tid = grade["task"]
        task = project["tasks"].get(tid)
        require(task and task["status"] == "complete" and task["valid"] and task["lead"] == lead["id"]
                and task["version"] == lead["version"] and task["role"] == "mock-grader",
                "盲评须来自本版本的有效独立回执")
        key = grade.get("calibration")
        require(key == task["job"].get("calibration"), "校准材料与实际派工不符")
        if key is None:
            continue
        source = project["sources"].get(key)
        require(source and source.get("reference") and
                source["reference"] == grade.get("reference") == task.get("calibration_reference"),
                "旧评分缺少可验证的独立校准来源或版本")
        validate(store, index, project, lead, source, exclude_task=tid)
