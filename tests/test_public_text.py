"""Regression checks for the two editions of the offline reading copy."""

import base64
import json
from pathlib import Path
import re
import tempfile
import unittest

from hunchhive.catalog import render_catalog


HISTORY = Path(__file__).resolve().parents[1] / "examples" / "history"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/lbcAAAAASUVORK5CYII="
)
STAMP = re.compile(r'<code title="SHA-256 ([0-9a-f]{64})">([0-9a-f]{12})</code>')
TIME = "2026-12-23T13:29:38.123456+00:00"


class PublicTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cards = [json.loads((HISTORY / f"{name}.json").read_text(encoding="utf-8"))
                 for name in ("resnet", "lora", "dyt")]
        plates = cls.root / "plates"
        plates.mkdir()
        for card in cards:
            for figure in card["figures"]:
                if "original" in figure:
                    (plates / (figure["original"]["key"] + ".png")).write_bytes(PNG)
        cls.public = cls.root / "public"
        cls.original = cls.root / "original"
        render_catalog(cards, cls.public, timestamp=TIME)
        render_catalog(cards, cls.original, timestamp=TIME, originals=plates)

    def test_dyt_distinguishes_each_local_figure_from_the_paper(self):
        public = (self.public / "HH-003.html").read_text(encoding="utf-8")
        original = (self.original / "HH-003.html").read_text(encoding="utf-8")
        for page in (public, original):
            self.assertIn("原论文第 3 页图 2 展示了三个模型各四个 LN 层", page)
            self.assertIn("原论文第 4 页图 4 把 ViT 的部分点按 token 和通道分别着色", page)
            self.assertIn("https://arxiv.org/pdf/2503.10622v1#page=4", page)
            self.assertIn("历史研究重构　·　HH-003", page)

        public_figures = re.findall(r"<figure>(.*?)</figure>", public, re.S)
        original_figures = re.findall(r"<figure>(.*?)</figure>", original, re.S)
        self.assertEqual(len(public_figures), len(original_figures))
        self.assertIn("本页图 1 只重绘 ViT-B 的四个 LN 层", public_figures[0])
        self.assertIn("绘图数值（170 行）", public_figures[0])
        self.assertIn('class="numbers-scroll" role="region"', public_figures[0])
        self.assertIn("<table>", public_figures[1])
        self.assertIn("本页图 2 是代数反例", public_figures[1])
        self.assertIn("全部三个模型", original_figures[0])
        self.assertIn('src="assets/dyt-tokens.png"', original_figures[1])
        self.assertIn("本页图 2 即原论文第 4 页图 4", original_figures[1])
        self.assertFalse(list((self.public / "assets").glob("*.png")))

    def test_resnet_methods_locators_share_existing_source(self):
        for copy in (self.public, self.original):
            page = (copy / "HH-001.html").read_text(encoding="utf-8")
            data = re.search(r'<details class="sources" id="data">(.*?)</details>', page, re.S)[1]
            method = data.split("<li>")[3].split("</li>")[0]
            self.assertEqual(data.count("<li>"), 4)
            self.assertIn('href="https://arxiv.org/pdf/1512.03385v1#page=2"', method)
            self.assertIn('href="https://arxiv.org/pdf/1512.03385v1#page=3"', method)

    def test_snapshot_is_visible_and_identifies_the_copy(self):
        versions = []
        for copy in (self.public, self.original):
            version = None
            for page in copy.glob("*.html"):
                html = page.read_text(encoding="utf-8")
                footer = html.split("<footer>", 1)[1].split("</footer>", 1)[0]
                digest, visible = STAMP.search(footer).groups()
                self.assertTrue(digest.startswith(visible))
                self.assertEqual(digest, version or digest)
                version = digest
                self.assertIn("来源撤回后，相关条目的状态可能失效", footer)
                self.assertNotIn(".123456", html)
                self.assertIn("2026-12-23T13:29:38+00:00", html)
            versions.append(version)
        self.assertNotEqual(*versions)
        first = render_catalog([], self.root / "empty-1").read_text(encoding="utf-8")
        repeat = render_catalog([], self.root / "empty-2").read_text(encoding="utf-8")
        self.assertEqual(STAMP.search(first).groups(), STAMP.search(repeat).groups())
