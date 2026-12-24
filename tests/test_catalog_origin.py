"""Public project identifiers in portable catalogs, including colliding historical IDs."""

from hashlib import sha256
import json
from pathlib import Path
import re
import tempfile
import unittest

from hunchhive.catalog import render_catalog

if __package__:
    from .test_reading_copy import card, mixed_cards
else:
    from test_reading_copy import card, mixed_cards


ORIGIN = {"project": "P001", "versions": {"HH-001": 2}, "updated_at": "2026-12-20T01:02:03.123456+00:00"}
STAMP = re.compile(r'快照 <code title="SHA-256 ([0-9a-f]{64})">([0-9a-f]{12})</code>')


class CatalogOriginTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_only_proposals_receive_their_own_version(self):
        cards = mixed_cards() + [card("新发现", "finding", 4)]
        origin = dict(ORIGIN, versions={"HH-004": 6, "HH-002": 3, "HH-001": 2})
        dest = self.root / "mixed"
        render_catalog(cards, dest, origin=origin, timestamp="2026-12-24T04:05:06.789Z")
        for lid, version in origin["versions"].items():
            html = (dest / f"{lid}.html").read_text(encoding="utf-8")
            self.assertIn(f"委托 P001　·　{lid} v{version}</p>", html)
            footer = html.split("<footer>")[1].split("</footer>")[0]
            self.assertIn("项目记录时间 2026-12-20T01:02:03+00:00", footer)
            self.assertIn("导出时间 2026-12-24T04:05:06Z", footer)
            self.assertNotRegex(html, r"[↗→]|\.123456|\.789")
        for name in ("history-HH-001.html", "HH-003.html", "chapter-2.html", "assets/search.js"):
            text = (dest / name).read_text(encoding="utf-8")
            self.assertNotRegex(text, r"P001|HH-001 v2|2026-12-20|项目记录")

    def test_history_and_empty_catalogs_stay_identical(self):
        for name, cards in (("empty", []), ("history", [card("旧稿", "historical", 1)])):
            plain, tagged = self.root / name, self.root / (name + "-project")
            render_catalog(cards, plain)
            render_catalog(cards, tagged, origin=dict(ORIGIN, versions={}))
            self.assertEqual({p.relative_to(plain): p.read_bytes() for p in plain.rglob("*") if p.is_file()},
                             {p.relative_to(tagged): p.read_bytes() for p in tagged.rglob("*") if p.is_file()})

    def test_record_time_is_not_an_export_time_and_details_are_fingerprinted(self):
        cards = [card("提案", "candidate", 1)]
        stamps = set()
        for i, origin in enumerate((None, ORIGIN, dict(ORIGIN, project="P1000"),
                                    dict(ORIGIN, versions={"HH-001": 3}),
                                    dict(ORIGIN, updated_at="2026-12-21T01:02:03Z"))):
            dest = self.root / str(i)
            render_catalog(cards, dest, origin=origin)
            page = (dest / "HH-001.html").read_text(encoding="utf-8")
            self.assertNotIn("导出时间", page)
            self.assertEqual("项目记录时间" in page, origin is not None)
            manifest = {}
            for path in dest.rglob("*"):
                if not path.is_file():
                    continue
                data = path.read_bytes()
                if path.suffix == ".html":
                    data = STAMP.sub("<!-- snapshot -->", data.decode("utf-8"), count=1).encode("utf-8")
                manifest[path.relative_to(dest).as_posix()] = sha256(data).hexdigest()
            digest = sha256(json.dumps(manifest, sort_keys=True).encode("utf-8")).hexdigest()
            self.assertEqual(STAMP.search(page).groups(), (digest, digest[:12]))
            stamps.add(digest)
        self.assertEqual(len(stamps), 5)

    def test_invalid_origin_fails_before_any_output(self):
        dest = self.root / "invalid"
        cards = [card("提案", "candidate", 1), card("旧稿", "historical", 2)]
        invalid = [False, [], {}, {"project": "P001", "versions": {"HH-001": 2}},
                   dict(ORIGIN, notes="私有笔记"),
                   dict(ORIGIN, versions=[]), dict(ORIGIN, versions={}),
                   dict(ORIGIN, versions={"HH-001": 2, "HH-999": 3}),
                   dict(ORIGIN, versions={"HH-001": 2, "HH-002": 1})]
        invalid.extend(dict(ORIGIN, project=p) for p in
                       (None, "P1", "P000", "P0001", "P００１", "P001\n", "P001<script>", "../P001"))
        invalid.extend(dict(ORIGIN, versions={"HH-001": v}) for v in
                       (True, 0, -1, 1.5, "2", None, {"notes": "私有笔记"}))
        invalid.extend(dict(ORIGIN, updated_at=t) for t in
                       (None, "2026-12-20", "2026-12-20T01:02:03", "2026-12-20T01:02:03+08:00",
                        "2026-02-30T01:02:03Z", "2026-12-20T01:02:03Z<script>"))
        for origin in invalid:
            with self.subTest(origin=origin):
                with self.assertRaisesRegex(ValueError, "origin") as caught:
                    render_catalog(cards, dest, origin=origin)
                self.assertNotIn("私有笔记", str(caught.exception))
                self.assertFalse(dest.exists())
