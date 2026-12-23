"""One atomic writer per transaction; no model or network call inside that lock."""
from __future__ import annotations

import hashlib
import os
import sqlite3
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .precision import dumps, loads


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def seconds(start, end):
    return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()


def load_record(text):
    return loads(text, stored=True)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(obj):
    return sha(dumps(obj).encode())


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def string(x, field="文本", limit=40000):
    require(isinstance(x, str) and bool(x.strip()) and "\0" not in x and len(x) <= limit,
            f"{field} 需要 1–{limit} 个字符")
    return x.strip()


def schema(x, required, extra=""):
    require(isinstance(x, dict), "需要 JSON 对象")
    needed = set(required.split())
    missing, unknown = needed - x.keys(), x.keys() - needed - set(extra.split())
    require(not missing, f"缺少字段 {sorted(missing)}")
    require(not unknown, f"不支持的字段 {sorted(unknown)}")


class Store:
    def __init__(self, path, *, create=False):
        self.path = Path(path).expanduser().absolute()
        self.file = self.path / "state.sqlite"
        if create:
            self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        else:
            require(self.file.is_file(), "工作区不存在，请先 init")
        require(not self.path.is_symlink() and not self.file.is_symlink(), "工作区不允许符号链接")
        if create:
            with self.transaction() as db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                require(version in (0, 1), "工作区版本不兼容")
                db.execute("CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, data TEXT NOT NULL)")
                db.execute("""CREATE TABLE IF NOT EXISTS journal(
                    seq INTEGER PRIMARY KEY, project TEXT, entry TEXT NOT NULL, hash TEXT NOT NULL)""")
                db.execute("PRAGMA user_version=1")

    @contextmanager
    def transaction(self, write=True):
        db = sqlite3.connect(self.file.as_uri() + ("?mode=rwc" if write else "?mode=ro"),
                             uri=True, timeout=15, isolation_level=None)
        try:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if not write:
                require(db.execute("PRAGMA user_version").fetchone()[0] == 1, "未知工作区版本")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def read(db, project):
        row = db.execute("SELECT data FROM projects WHERE id=?", (project,)).fetchone()
        require(row, "找不到研究委托")
        last = db.execute("SELECT entry, hash FROM journal WHERE project=? ORDER BY seq DESC LIMIT 1",
                          (project,)).fetchone()
        require(last and sha(last[0].encode()) == last[1], "事件链不完整")
        state = load_record(row[0])
        require(state["id"] == project and load_record(last[0])["state"] == sha(row[0].encode()),
                "项目与记录不一致")
        return state

    def get(self, project):
        with self.transaction(False) as db:
            return self.read(db, project)

    @staticmethod
    def save(db, state, action, detail):
        stamp = now()
        state["updated_at"] = stamp
        item = {"at": stamp, "type": action, "detail": detail}
        state["events"].append(item)
        project = state["id"]
        last = db.execute("SELECT hash FROM journal ORDER BY seq DESC LIMIT 1").fetchone()
        entry = dict(item, project=project, previous=last[0] if last else None, state=digest(state))
        db.execute("INSERT INTO journal(project,entry,hash) VALUES(?,?,?)",
                   (project, dumps(entry), digest(entry)))
        db.execute("INSERT INTO projects VALUES(?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                   (project, dumps(state)))

    def blob(self, data):
        """Store raw bytes by hash. Aborted writes can only leave unreferenced blobs."""
        root = self.path / "blobs"
        require(not root.is_symlink(), "档案目录异常")
        root.mkdir(mode=0o700, exist_ok=True)
        key = sha(data)
        target = root / key
        if not target.exists():
            with tempfile.NamedTemporaryFile(dir=root, delete=False) as fp:
                fp.write(data)
                fp.flush()
                os.fsync(fp.fileno())
            try:
                os.link(fp.name, target)
            except FileExistsError:
                pass
            finally:
                os.unlink(fp.name)
        require(not target.is_symlink() and sha(target.read_bytes()) == key, "档案校验失败")
        return key

    def load(self, key):
        require(isinstance(key, str) and len(key) == 64 and all(c in "0123456789abcdef" for c in key),
                "档案编号无效")
        f = self.path / "blobs" / key
        require(not f.is_symlink() and not f.parent.is_symlink(), "档案路径异常")
        data = f.read_bytes()
        require(sha(data) == key, f"档案内容已改变 {key[:10]}")
        return data

    def verify(self):
        """Corruption check, not a signature or defense against a hostile local administrator."""
        last, states, count = None, {}, 0
        with self.transaction(False) as db:
            for pid, raw, key in db.execute("SELECT project,entry,hash FROM journal ORDER BY seq"):
                obj = load_record(raw)
                require(obj["project"] == pid and obj["previous"] == last and digest(obj) == key,
                        "事件链不完整")
                last, states[pid] = key, obj["state"]
                count += 1
            for pid, raw in db.execute("SELECT id,data FROM projects"):
                p = load_record(raw)
                require(digest(p) == states.pop(pid, None), "项目与记录不一致")
                for key in p["blobs"]:
                    self.load(key)
            require(not states, "缺少项目")
        return {"events": count, "head": last, "integrity": "ok"}
