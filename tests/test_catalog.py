"""Tests for card validation and the exported, movable reading copy."""

from html.parser import HTMLParser
import json
from pathlib import Path
import re
import tempfile
import unittest
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

from hunchhive.catalog import render_catalog, validate_card


def card(**changes):
    return {
        "id": "HH-003", "chapter": "第一组", "kind": "conjecture", "status": "candidate",
        "title": "测试标题", "significance": "意义", "summary": ["第一段 [1]", "第二段"],
        "evidence": [{"title": "观察", "body": ["细节 [1]"]}],
        "limitations": ["适用条件"], "followups": [{"question": "问题？", "body": "待检验"}],
        "references": [{"text": "出处", "url": "https://example.org/a?x=1&y=2#page=2"}],
        "data": [{"title": "数据来源", "body": "说明 [1]", "url": "https://example.org/data"}],
        "figures": [], "disclosure": "说明", **changes
    }


def figure(kind, **fields):
    return {"title": "图题", "caption": "图注 [1]", "type": kind, "placement": "summary", **fields}


class Validation(unittest.TestCase):
    def test_required_fields(self):
        for field in card():
            item = card()
            del item[field]
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                validate_card(item)
        self.assertIsNone(validate_card(card()))

    def test_rejects_invalid_structure(self):
        for value in (None, [], card(status=[]), card(kind="other"), card(chapter=" "),
                      card(summary=[]), card(title="\ud800"), card(extra="field"),
                      card(evidence=[{"title": "观察", "body": "段落"}]),
                      card(followups=[{"question": "?"}]), card(data=None),
                      card(limitations=[None]), card(references=[{}]), card(figures=[None])):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_card(value)

    def test_ids_and_citations(self):
        for key in ("../HH-003", "index", "HH-1/2", "HH-003\n", "HH-００３", "HH-003.html"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_card(card(id=key))
        for value in ("[0]", "[01]", "[2]", "[" + "9" * 5000 + "]"):
            with self.assertRaises(ValueError):
                validate_card(card(summary=[value]))
        item = card()
        item["data"][0]["body"] = "缺失 [2]"
        with self.assertRaisesRegex(ValueError, "data"):
            validate_card(item)

    def test_urls_in_both_lists(self):
        for url in ("javascript:alert(1)", "data:text/html,test", "file:///a", "//host", "https:",
                    "https://bad host/", "https://u:p@host", 'https://example.org/"onclick="',
                    "https://[bad", "https://host:65536/", "https://x\\y", "https://x\ny"):
            for key in ("references", "data"):
                item = card()
                item[key][0]["url"] = url
                with self.subTest(key=key, url=url), self.assertRaises(ValueError):
                    validate_card(item)

    def test_shapes_and_numbers(self):
        rows = [
            figure("other"), figure("flow", nodes=[]), figure("flow", nodes=[1]),
            figure("flow", nodes=["x"], placement="evidence:1"),
            figure("table", headers=["甲", "乙"], rows=[["少一列"]]),
            figure("table", headers=["甲"], rows=["x"]),
            figure("lines", labels=["甲"], series=[], unit=""),
            figure("lines", labels=["甲"], series=[{"name":"n","values":[1, 2]}], unit=""),
        ]
        for v in (True, None, "1", float("inf"), float("-inf"), float("nan"), 10**500):
            rows.append(figure("bars", labels=["甲"], values=[v], unit="%"))
        for fig in rows:
            with self.subTest(fig=fig), self.assertRaises(ValueError):
                validate_card(card(figures=[fig]))


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.ids = []
        self.links = []
        self.tags = []
        self.feed(path.read_text(encoding="utf-8"))
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.append(attrs["id"])
        for attr in ("href", "src"):
            if attr in attrs:
                self.links.append((tag, attrs[attr], attrs.get("rel", "")))
        if any(key.startswith("on") for key in attrs):
            raise AssertionError("unexpected event attribute")


class Export(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dest = Path(temp.name) / "目录"

    def check_links(self, dest):
        for path in dest.glob("*.html"):
            page = Page(path)
            self.assertEqual(len(page.ids), len(set(page.ids)))
            for tag, target, rel in page.links:
                url = urlsplit(target)
                if url.scheme:
                    self.assertEqual((tag, url.scheme), ("a", "https"))
                    self.assertIn("noreferrer", rel)
                elif url.path:
                    self.assertFalse(url.netloc or Path(url.path).is_absolute())
                    self.assertTrue((dest / url.path).is_file(), target)
                else:
                    self.assertIn(url.fragment, page.ids)
        assets = dest / "assets"
        css = (assets / "reader.css").read_text(encoding="utf-8")
        self.assertNotIn("@import", css)
        for path in re.findall(r"url\((.*?)\)", css):
            self.assertTrue((assets / path).is_file())
        for svg in assets.glob("*.svg"):
            for element in ET.parse(svg).iter():
                for key, value in element.attrib.items():
                    if key.endswith("href"):
                        self.assertTrue(value.startswith("#"))
        script = (assets / "reader.js").read_text(encoding="utf-8")
        for unsafe in ("innerHTML", "document.write(", "fetch(", "eval("):
            self.assertNotIn(unsafe, script)

    def test_preflight(self):
        for cards in ([card(), card()], [card(), card(title="")], {}):
            with self.assertRaises(ValueError):
                render_catalog(cards, self.dest)
            self.assertFalse(self.dest.exists())

    def test_empty(self):
        page = render_catalog([], self.dest)
        self.assertEqual(page, self.dest / "index.html")
        self.assertIn("暂无推荐", page.read_text(encoding="utf-8"))
        self.check_links(self.dest)

    def test_empty_sections(self):
        item = card(summary=["段落"], references=[], evidence=[], data=[], limitations=[],
                    disclosure="", followups=[])
        render_catalog([item], self.dest)
        page = Page(self.dest / "HH-003.html")
        for name in ("data", "references", "questions", "evidence", "related", "limits"):
            self.assertNotIn(name, page.ids)
        self.check_links(self.dest)

    def test_reading_order(self):
        render_catalog([card(), card(id="HH-004", chapter="第二组"), card(id="HH-005")], self.dest)
        self.check_links(self.dest)
        self.assertIn(("a", "HH-005.html", "next"), Page(self.dest / "HH-003.html").links)
        self.assertIn(("a", "HH-005.html", "prev"), Page(self.dest / "HH-004.html").links)
        self.assertIn(("a", "chapter-2.html", "next"), Page(self.dest / "chapter-1.html").links)

    def test_markup_stays_text(self):
        bad = '</script><img src=x onerror="alert(1)"> & \u2028'
        render_catalog([card(title=bad, chapter=bad, summary=[bad], figures=[
            figure("lines", labels=[bad], unit=bad, series=[{"name":bad, "values":[0]}])])],
            self.dest, title=bad, timestamp=bad)
        self.check_links(self.dest)
        for path in self.dest.glob("*.html"):
            page = Page(path)
            self.assertEqual(page.tags.count("img"), 2 if path.name == "HH-003.html" else 1)
            self.assertNotIn('src=x onerror', str(page.links))
            self.assertEqual(page.tags.count("script"), 2)
        script = (self.dest / "assets/search.js").read_text(encoding="utf-8")
        self.assertNotIn("<", script)
        self.assertEqual(json.loads(script.split("=",1)[1].strip()[:-1])[0][1], bad)

    def test_charts(self):
        figs = [figure("lines", labels=["甲", "乙"], unit="分", series=[
                    {"name":"上下界", "values":[-1e308, 1e308]}, {"name":"平线", "values":[0,0]}]),
                figure("bars", labels=["甲", "乙"], values=[-5,0], unit="分"),
                figure("bars", labels=["甲"], values=[0], unit="")]
        render_catalog([card(figures=figs)], self.dest)
        page = Page(self.dest / "HH-003.html")
        self.assertEqual(page.tags.count("picture"), 3)
        self.assertEqual(page.tags.count("source"), 3)
        assets = list((self.dest / "assets").glob("plot-*.svg"))
        self.assertEqual(len(assets), 6)
        self.assertTrue(all(b"Matplotlib" in file.read_bytes() for file in assets))
        self.assertEqual(sum(file.read_bytes().count(b'id="bar-') for file in assets), 6)
        self.assertEqual(page.tags.count("table"), 3)
        self.check_links(self.dest)

    def test_extended_article(self):
        item = card(article_title="正文标题", prologue=["无标题导语"], outcome="已有进展",
                    experiment=["实验记录"], experimental_claim={
                        "title": "子主张", "body": ["实验依据"],
                        "provenance": {"outputs": "输出 [1]"}},
                    appendix={"title": "附录 <A>", "body": ["附文 [1]"]},
                    figures=[figure("table", placement="appendix", headers=["列"], rows=[["甲"]])])
        item["evidence"][0]["provenance"] = {"data": "数据 [1]", "method": ["甲", "乙"]}
        index = render_catalog([item], self.dest)
        self.check_links(self.dest)
        self.assertNotIn("正文标题", index.read_text(encoding="utf-8"))
        html = (self.dest / "HH-003.html").read_text(encoding="utf-8")
        sequence = ("<h1>正文标题", "无标题导语", "已有进展", "若成立", "第一段",
                    "<dt>数据", "<dt>方法", "实验记录", "实验依据", "<dt>输出", "适用条件",
                    "待检验", 'id="data"', 'id="references"', 'id="appendix"', "<table>")
        positions = [html.index(s) for s in sequence]
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn("<dt>输入", html)
        self.assertNotIn("<A>", html)

    def test_extension_contract(self):
        for value in (card(outcome=12), card(article_title=[]), card(experiment={}),
                      card(appendix=["不存在 [2]"]), card(prologue=" "),
                      card(experimental_claim={"body":["x"], "provenance":{"method":42}})):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_card(value)
        item = card()
        item["evidence"][0]["provenance"] = {"data": "[9]"}
        with self.assertRaisesRegex(ValueError, "provenance"):
            validate_card(item)

    def test_does_not_replace_existing_files(self):
        self.dest.mkdir()
        saved = self.dest / "index.html"
        saved.write_text("内容", encoding="utf-8")
        with self.assertRaises(ValueError):
            render_catalog([], self.dest)
        self.assertEqual(saved.read_text(encoding="utf-8"), "内容")

    def test_movable_history(self):
        folder = Path(__file__).resolve().parents[1] / "examples" / "history"
        items = [json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
                 for name in ("resnet", "lora")]
        render_catalog(items, self.dest, title="历史研究重构", timestamp="2026")
        moved = self.dest.rename(self.dest.with_name("移动后"))
        self.check_links(moved)
        for item in items:
            file = moved / (item["id"] + ".html")
            html = file.read_text(encoding="utf-8")
            self.assertIn("历史研究重构", html)
            self.assertLess(html.index("<figure>"), html.index('id="evidence"'))
            self.assertGreater(html.rindex("<figure>"), html.index('id="evidence"'))
            self.assertEqual(Page(file).tags.count("figure"), len(item["figures"]))
            self.assertEqual(html.count('id="ref-'), len(item["references"]))
