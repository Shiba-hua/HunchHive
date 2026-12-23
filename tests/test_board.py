import base64
import hashlib
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from hunchhive.workbench import export_board


ROOT = Path(__file__).resolve().parents[1]
UNSAFE = '</script><img src=x onerror="window.injected=true">&研究\u2028'
STAMP = "2026-01-02T03:04:00+00:00"


def snapshot():
    lead_id = "L&一"
    return {
        "updated_at": STAMP,
        "projects": [
            {
                "id": "P/一",
                "question": "训练轨迹的顺序如何影响迁移？",
                "status": "running",
                "budget": {"max_workers": 3, "max_calls": 10, "max_minutes": 20},
                "usage": {"active": 1, "calls": 4, "minutes": 3.5},
                "tasks": [{
                    "id": "T-1", "role": "re-measurer", "model": "测试模型", "status": "running",
                    "lead": lead_id, "summary": "按固定口径复算", "updated_at": STAMP,
                }],
                "leads": [{
                    "id": lead_id, "title": "轨迹排序可能影响迁移",
                    "claim": UNSAFE, "status": "candidate",
                    "resources": "记录有效任务数及复算用时",
                    "evidence": [{"text": "原始对照记录", "source": "S-1", "locator": "表 2，第 4 行"}],
                    "reviews": [{"role": "auditor", "summary": "核对样本范围"}],
                    "card": {
                        "id": "HH-123", "chapter": "适应", "title": "该排序可能影响性能",
                        "kind": "conjecture", "status": "candidate", "significance": "选择轨迹的依据",
                        "summary": ["在划定样本中先复算"], "evidence": [{"title": "复算", "body": ["待查 [1]"]}],
                        "limitations": ["样本量有限"], "followups": [{"question": "更换划分？", "body": "保持任务不变"}],
                        "references": [
                            {"text": "安全引用", "url": "https://example.org/paper#table-2"},
                            {"text": "不安全引用", "url": "javascript:window.injected=true"},
                        ],
                        "data": [{"title": "资料", "body": "离线记录", "url": "file:///example.txt"}],
                        "figures": [{
                            "title": "分组计数", "caption": "固定条件", "type": "bars", "placement": "evidence:0",
                            "labels": ["A", "B"], "values": [2, 1], "unit": "项",
                        }],
                        "disclosure": "测试条目",
                    },
                }],
                "messages": [
                    {"author": "复测员", "body": "论坛线索消息", "lead": lead_id, "at": STAMP},
                    {"author": "协调者", "body": "另一条一般讨论", "lead": None, "at": STAMP},
                ],
                "sources": [{"id": "S-1", "name": "原始表格", "uri": "https://example.org/table", "status": "verified"}],
                "events": [{"at": STAMP, "type": "task-started", "detail": "已领取复算任务"}],
            },
            {
                "id": "P-2", "question": "第二个研究问题", "status": "paused",
                "budget": {"max_workers": 2, "max_calls": 3, "max_minutes": 10},
                "usage": {"active": 0, "calls": 0, "minutes": 0},
                "tasks": [], "leads": [], "messages": [], "sources": [], "events": [],
            },
        ],
    }


class InlineContent(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.snapshot = ""
        self.assets = []
        self.remote_dependencies = []
        self.policy = ""
        self._kind = None
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if attr.get("src") or (tag == "link" and attr.get("href")):
            self.remote_dependencies.append(attr)
        if tag in {"script", "style"}:
            self._kind = attr.get("id", tag)
        if attr.get("http-equiv") == "Content-Security-Policy":
            self.policy = attr["content"]

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self._kind = None

    def handle_data(self, data):
        if self._kind == "snapshot":
            self.snapshot += data
        elif self._kind:
            self.assets.append(data)


class OfflineBoardTests(unittest.TestCase):
    def test_export_is_self_contained_and_escapes_script_closing_tags(self):
        original = snapshot()
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "offline"
            path = export_board(original, dest)
            self.assertEqual(path, dest / "index.html")
            self.assertEqual(list(dest.iterdir()), [path])
            html = path.read_text(encoding="utf-8")
            content = InlineContent(html)
            self.assertEqual(json.loads(content.snapshot), original)
            self.assertNotIn(UNSAFE, html)
            self.assertNotIn("<img src=x", html)
            self.assertEqual(content.remote_dependencies, [])
            self.assertIn("connect-src 'none'", content.policy)
            self.assertEqual(len(content.assets), 2)
            for asset in content.assets:
                digest = base64.b64encode(hashlib.sha256(asset.encode("utf-8")).digest()).decode()
                self.assertIn(f"'sha256-{digest}'", content.policy)

            empty = {"updated_at": STAMP, "projects": []}
            export_board(empty, dest)
            self.assertEqual(json.loads(InlineContent(path.read_text()).snapshot), empty)
            self.assertEqual(list(dest.iterdir()), [path])


class LiveBoardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", 0))
            except PermissionError as error:
                raise unittest.SkipTest("当前环境禁止回环监听") from error
        fixture = tempfile.TemporaryDirectory()
        cls.addClassCleanup(fixture.cleanup)
        cls.state = Path(fixture.name) / "state.json"
        cls.state.write_text(json.dumps(snapshot()))
        # Print a real bound URL, including when the OS assigns the port.
        script = (
            "from pathlib import Path\n"
            "import json, sys\n"
            "from hunchhive.workbench import serve_board\n"
            "state = Path(sys.argv[1])\n"
            "serve_board(lambda: json.loads(state.read_text()))\n"
        )
        output = Path(fixture.name) / "stdout.txt"
        with output.open("w+") as stream:
            process = subprocess.Popen(
                [sys.executable, "-c", script, str(cls.state)],
                cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT,
            )
            cls.addClassCleanup(cls.stop, process)
            # A separate file handle avoids sharing the child's stream offset.
            with output.open() as results:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    line = results.readline()
                    if line.startswith("http://"):
                        parsed = urlsplit(line.strip())
                        cls.host, cls.port = parsed.hostname, parsed.port
                        return
                    if process.poll() is not None:
                        break
                    time.sleep(0.02)
        raise RuntimeError(output.read_text())

    @staticmethod
    def stop(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)

    def setUp(self):
        self.state.write_text(json.dumps(snapshot()))

    def request(self, method, target, headers=None):
        connection = http.client.HTTPConnection(self.host, self.port, timeout=3)
        self.addCleanup(connection.close)
        connection.request(method, target, headers=headers or {})
        reply = connection.getresponse()
        return reply.status, dict(reply.getheaders()), reply.read()

    def test_serve_board_and_refresh_from_provider(self):
        self.assertEqual(self.host, "127.0.0.1")
        status, headers, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["X-Frame-Options"], "DENY")
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertIn("connect-src 'self'", headers["Content-Security-Policy"])
        self.assertEqual(json.loads(InlineContent(body.decode()).snapshot), None)
        status, headers, body = self.request("GET", "/api/snapshot")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(json.loads(body), snapshot())

        refreshed = {"updated_at": "2026-01-02T04:04:00+00:00", "projects": []}
        self.state.write_text(json.dumps(refreshed))
        self.assertEqual(json.loads(self.request("GET", "/api/snapshot")[2]), refreshed)
        status, _, body = self.request("HEAD", "/")
        self.assertEqual((status, body), (200, b""))

    def test_paths_and_write_methods(self):
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "CONNECT", "TRACE"):
            with self.subTest(method=method):
                status, headers, _ = self.request(method, "/api/snapshot")
                self.assertEqual(status, 405)
                self.assertEqual(headers["Allow"], "GET, HEAD")
        for path in ("/state.json", "/board.js", "/api/other", "/../index.html", "/%2e%2e/index.html"):
            with self.subTest(path=path):
                self.assertEqual(self.request("GET", path)[0], 404)

    def test_rejects_rebinding_and_cross_origin(self):
        for headers in (
            {"Host": "example.org"},
            {"Origin": "http://example.org"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Sec-Fetch-Site": "same-site"},
        ):
            with self.subTest(headers=headers):
                self.assertEqual(self.request("GET", "/api/snapshot", headers)[0], 403)
        local = {"Origin": f"http://{self.host}:{self.port}", "Sec-Fetch-Site": "same-origin"}
        self.assertEqual(self.request("GET", "/api/snapshot", local)[0], 200)

    def test_provider_failure_is_generic_and_recovers(self):
        self.state.write_text("invalid snapshot")
        status, _, body = self.request("GET", "/api/snapshot")
        self.assertEqual((status, body), (503, b"Snapshot unavailable\n"))
        self.state.write_text(json.dumps(snapshot()))
        self.assertEqual(self.request("GET", "/api/snapshot")[0], 200)


@unittest.skipUnless(os.environ.get("HUNCHHIVE_TEST_BROWSER"), "未指定本地 Chromium 浏览器")
class BrowserBoardTests(unittest.TestCase):
    def test_offline_browser_navigation_and_security(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            url = export_board(snapshot(), root).as_uri()
            browser = os.environ["HUNCHHIVE_TEST_BROWSER"]
            cases = [
                ({"project": "P/一", "view": "overview"},
                 ("调查预算", "已领取复算任务"), ()),
                ({"project": "P/一", "view": "leads", "lead": "L&一"},
                 ("主张", "检验资源", "核对样本范围", "更换划分", "HH-123", "分组计数",
                  'href="https://example.org/paper#table-2"', "&lt;img"),
                 ('href="javascript:', 'href="file:///example.txt"', '<img src="x"')),
                ({"project": "P/一", "view": "team"},
                 ("复测员", "测试模型", "按固定口径复算"), ()),
                ({"project": "P/一", "view": "forum", "lead": "L&一"},
                 ("论坛线索消息",), ("另一条一般讨论",)),
                ({"project": "P/一", "view": "evidence", "source": "S-1"},
                 ("原始表格", "原始对照记录", "表 2，第 4 行"), ()),
                ({"project": "P-2", "view": "leads", "lead": "missing"},
                 ("第二个研究问题", "找不到线索 missing"), ("原始对照记录",)),
            ]
            for target, included, excluded in cases:
                with self.subTest(target=target):
                    result = subprocess.run(
                        [browser, "--headless", "--disable-gpu", "--disable-background-networking",
                         "--no-first-run", f"--user-data-dir={root / 'browser'}", "--dump-dom",
                         url + "#" + urlencode(target)],
                        cwd=ROOT, capture_output=True, text=True, timeout=25, check=True,
                    )
                    # Use the rendered body, excluding the inline JS and inert JSON.
                    dom = re.search(r'<body\b.*?(?=<script\b)', result.stdout, flags=re.DOTALL)
                    self.assertIsNotNone(dom, result.stderr)
                    text = dom.group()
                    self.assertIn("离线快照", text)
                    for value in included:
                        self.assertIn(value, text)
                    for value in excluded:
                        self.assertNotIn(value, text)
