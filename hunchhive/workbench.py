"""Serve and export the read-only HunchHive research workbench."""

import base64
import hashlib
import json
import os
import tempfile
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .typeset import library

_ASSETS = Path(__file__).with_name("board_assets")
_HTML = "text/html; charset=utf-8"
_JSON = "application/json; charset=utf-8"
_PLAIN = "text/plain; charset=utf-8"


def _json(snapshot: dict) -> bytes:
    return json.dumps(
        snapshot, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    ).encode("ascii")


def _hash(content: str) -> str:
    digest = hashlib.sha256(content.encode("utf-8")).digest()
    return "'sha256-" + base64.b64encode(digest).decode("ascii") + "'"


def _page(snapshot: dict | None) -> tuple[bytes, str]:
    style = (_ASSETS / "board.css").read_text(encoding="utf-8")
    script = (_ASSETS / "board.js").read_text(encoding="utf-8")
    template = (_ASSETS / "index.html").read_text(encoding="utf-8")
    css, math = library()
    style = style + "\n" + css
    script = script + "\n;\n" + math
    connect = "'self'" if snapshot is None else "'none'"
    policy = (
        f"default-src 'none'; style-src {_hash(style)}; script-src {_hash(script)}; "
        f"style-src-attr 'unsafe-inline'; font-src data:; connect-src {connect}; base-uri 'none'; form-action 'none'"
    )
    page = (
        template.replace("@@POLICY@@", policy)
        .replace("@@STYLE@@", style)
        .replace("@@SCRIPT@@", script)
        .replace("@@MODE@@", "live" if snapshot is None else "offline")
    )
    if snapshot is not None:
        # The HTML parser recognizes closing tags even in an inert JSON script.
        data = _json(snapshot).decode("ascii")
        data = data.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    else:
        data = "null"
    return page.replace("@@SNAPSHOT@@", data).encode("utf-8"), policy


def export_board(snapshot: dict, dest: Path) -> Path:
    """Write a self-contained HTML snapshot and return its path."""
    page, _ = _page(snapshot)
    dest.mkdir(parents=True, exist_ok=True)
    index = dest / "index.html"
    temp = tempfile.NamedTemporaryFile(dir=dest, prefix=".board-", delete=False)
    pending = Path(temp.name)
    try:
        with temp:
            temp.write(page)
        os.replace(pending, index)
    finally:
        pending.unlink(missing_ok=True)
    return index


class _BoardHandler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, format, *args):
        # Browser-controlled paths and headers are unnecessary in the workbench log.
        pass

    def version_string(self):
        return "HunchHive"

    def _same_origin(self) -> bool:
        authority = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get_all("Host") != [authority]:
            return False
        origins = self.headers.get_all("Origin")
        if origins is not None and origins != [f"http://{authority}"]:
            return False
        fetch_sites = self.headers.get_all("Sec-Fetch-Site")
        return fetch_sites in (None, ["same-origin"], ["none"])

    def _reply(
        self, status: int, content: bytes, content_type: str = _PLAIN, *,
        allow: str | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        policy = self.server.board_policy if content_type == _HTML else "default-src 'none'"
        self.send_header("Content-Security-Policy", policy + "; frame-ancestors 'none'")
        if allow:
            self.send_header("Allow", allow)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def do_GET(self):
        if not self._same_origin():
            self._reply(403, b"Forbidden\n")
        elif self.path in ("/", "/index.html"):
            self._reply(200, self.server.board_page, _HTML)
        elif self.path == "/api/snapshot":
            try:
                content = _json(self.server.get_snapshot())
            except Exception:
                # Provider errors can contain local paths or research data.
                self._reply(503, b"Snapshot unavailable\n")
            else:
                self._reply(200, content, _JSON)
        else:
            self._reply(404, b"Not found\n")

    do_HEAD = do_GET

    def _deny_write(self):
        if not self._same_origin():
            self._reply(403, b"Forbidden\n")
        else:
            self._reply(405, b"Read only\n", allow="GET, HEAD")

    do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _deny_write
    do_CONNECT = do_TRACE = _deny_write


class _BoardServer(ThreadingHTTPServer):
    def __init__(self, get_snapshot: Callable[[], dict], port: int):
        self.board_page, self.board_policy = _page(None)
        self.get_snapshot = get_snapshot
        super().__init__(("127.0.0.1", port), _BoardHandler)


def serve_board(get_snapshot: Callable[[], dict], port: int = 0) -> None:
    """Run the loopback workbench until interrupted."""
    with _BoardServer(get_snapshot, port) as server:
        print(f"http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
