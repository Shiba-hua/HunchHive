"""Exercise the portable catalog directly from disk, with optional Chromium checks."""

from collections import Counter
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit
import base64
import json
import os
import re
import subprocess
import tempfile
import unittest

from hunchhive.catalog import render_catalog


ROOT = Path(__file__).resolve().parents[1]
BROWSER = os.environ.get("HUNCHHIVE_TEST_BROWSER")
HISTORY = ("resnet", "lora", "dyt")
DELIMITERS = re.compile(r"\\\((.+?)\\\)|\\\[(.+?)\\\]|\$\$(.+?)\$\$", re.S)
REFERENCES = ("https://example.invalid/paper?a=1&b=2#page=3", "https://example.invalid/b")
LOCAL_MACRO = r"\gdef\hhlocal{z}\hhlocal"
UNDEFINED_MACRO = r"\hhlocal"
UNTRUSTED = (
    r"\href{https://example.invalid/}{x}",
    r"\url{https://example.invalid/}",
    r"\includegraphics{https://example.invalid/image.png}",
    r"\htmlId{injected}{x}",
    r"\htmlClass{injected}{x}",
)
PNG_PIXEL = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/lbcAAAAASUVORK5CYII="
)


def card(title, status, number):
    return {
        "id": f"HH-{number:03}", "chapter": "同名章节", "kind": "conjecture",
        "status": status, "title": title, "significance": "确定适用条件。",
        "summary": ["留出样本检验。"], "evidence": [], "limitations": [],
        "followups": [], "references": [], "data": [], "disclosure": "", "figures": [],
    }


def mixed_cards():
    return [
        card("历史甲", "historical", 1),
        card("新提案甲", "candidate", 1),
        card("历史乙", "historical", 3),
        card("新提案乙", "endorsed", 2),
    ]


def math_card():
    item = card("公式与引用", "candidate", 9)
    item["summary"] = [
        r"价格 $5。行内 \(\sqrt[3]{x}\) [1]，独立 \[x < y\] [2] 和 $$x^2$$。",
        *[fr"\({expr}\)" for expr in (*UNTRUSTED, LOCAL_MACRO, UNDEFINED_MACRO)],
        r"后续公式 \(z+1\)。普通文本 <em id='injected'>保持原样</em>。",
    ]
    item["evidence"] = [{"title": "核对依据", "body": [r"证据 \(x_1\) [1][2]。"]}]
    item["followups"] = [{"question": "如何复算？", "body": r"\(x_2\)"}]
    item["references"] = [{"text": f"来源 {i}", "url": url}
                          for i, url in enumerate(REFERENCES, 1)]
    return item


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.ids = []
        self.links = []
        self.collections = {}
        self.collection = None
        self.feed(path.read_text(encoding="utf-8"))
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if tag == "section" and "collection" in attrs.get("class", "").split():
            self.collection = attrs["id"]
            self.collections[self.collection] = []
        for key in ("href", "src"):
            if key in attrs:
                self.links.append((tag, attrs[key], attrs.get("rel", "")))
        if self.collection and tag == "a":
            self.collections[self.collection].append(attrs["href"])

    def handle_endtag(self, tag):
        if tag == "section":
            self.collection = None


class ReadingCopyExportTests(unittest.TestCase):
    def test_chinese_categories_keep_equal_chapters_and_ids_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "离线目录"
            index = render_catalog(mixed_cards(), dest)
            pages = {path.name: Page(path) for path in dest.glob("*.html")}
            directory = index.read_text(encoding="utf-8")
            self.assertIn("新研究提案", directory)
            self.assertIn("历史重要研究的回归测试", directory)
            self.assertEqual(pages[index.name].collections, {
                "new": ["chapter-1.html", "HH-001.html", "HH-002.html"],
                "history": ["chapter-2.html", "history-HH-001.html", "HH-003.html"],
            })

            groups = (
                ("chapter-1.html", "新研究提案", ("HH-001.html", "HH-002.html"), ("新提案甲", "新提案乙")),
                ("chapter-2.html", "历史重要研究的回归测试",
                 ("history-HH-001.html", "HH-003.html"), ("历史甲", "历史乙")),
            )
            for chapter, category, entries, titles in groups:
                with self.subTest(category=category):
                    chapter_html = (dest / chapter).read_text(encoding="utf-8")
                    self.assertIn(category, chapter_html)
                    self.assertIn("同名章节", chapter_html)
                    self.assertEqual(
                        [href for tag, href, _ in pages[chapter].links if tag == "a" and "HH-" in href],
                        list(entries),
                    )
                    for i, (entry, title) in enumerate(zip(entries, titles)):
                        self.assertIn(title, (dest / entry).read_text(encoding="utf-8"))
                        self.assertEqual(
                            [(href, rel) for _, href, rel in pages[entry].links if rel in {"next", "prev"}],
                            [(entries[1 - i], ("next", "prev")[i])],
                        )
                        # The other item is linked both by the pager and as a related item.
                        self.assertEqual(pages[entry].links.count(("a", entries[1 - i], "")), 1)
                        self.assertIn(("a", chapter, ""), pages[entry].links)

            for name, page in pages.items():
                with self.subTest(page=name):
                    self.assertEqual(len(set(page.ids)), len(page.ids))
                    for _, href, _ in page.links:
                        url = urlsplit(href)
                        self.assertFalse(url.scheme or url.netloc, href)
                        path = dest / unquote(url.path) if url.path else dest / name
                        self.assertTrue(path.is_file(), href)
                        if url.fragment:
                            self.assertIn(unquote(url.fragment), pages[path.name].ids)

    def test_tex_brackets_are_not_citations(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "math"
            item = math_card()
            render_catalog([item], dest)
            path = dest / "HH-009.html"
            page = Page(path)
            self.assertIn(r"\(\sqrt[3]{x}\)", path.read_text(encoding="utf-8"))
            self.assertNotIn("ref-3", page.ids)
            self.assertEqual(Counter(href for _, href, _ in page.links if href.startswith("#ref-")),
                             {"#ref-1": 2, "#ref-2": 2})
            for number in (1, 2):
                for occurrence in (1, 2):
                    anchor = f"cite-{number}-{occurrence}"
                    self.assertIn(anchor, page.ids)
                    self.assertIn(("a", f"#{anchor}", ""), page.links)


def expected_math(text):
    return [
        ["inline" if hit[1] is not None else "block", next(s for s in hit.groups() if s is not None).strip()]
        for hit in DELIMITERS.finditer(text)
    ]


def history_locations(item, originals):
    """Map each rendered source paragraph, caption and cell to its corresponding DOM position."""
    locations = {}

    def expect(selector, texts):
        locations[selector] = [expected_math(text) for text in texts]

    expect("article h1", [item.get("article_title", item["title"])])
    expect(".meaning > p", [item["significance"]])
    expect(".abstract > p", item["summary"])
    expect("#limits > p", item["limitations"])
    expect(".followup-intro", [item["followup_intro"]] if "followup_intro" in item else [])
    expect("#questions .point > div > p", [question["body"] for question in item["followups"]])
    expect("#data > ol > li > p", [source["body"] for source in item["data"]])
    expect(".disclosure > p", [item["disclosure"]] if item["disclosure"] else [])

    placements = {"summary": ".abstract"}
    for i, evidence in enumerate(item["evidence"], 1):
        point = f"#evidence > details:nth-of-type({i})"
        expect(f"{point} summary h3", [evidence["title"]])
        expect(f"{point} > div > p", evidence["body"])
        provenance = evidence.get("provenance", {})
        expect(f"{point} .provenance dd > p", [
            line for key in ("data", "inputs", "method", "outputs")
            for value in [provenance.get(key, [])]
            for line in ([value] if isinstance(value, str) else value)
        ])
        placements[f"evidence:{i - 1}"] = f"{point} > div"

    numbers = Counter()
    for figure in item["figures"]:
        placement = figure["placement"]
        numbers[placement] += 1
        selector = f"{placements[placement]} > figure:nth-of-type({numbers[placement]})"
        original = figure.get("original") if originals else None
        expect(f"{selector} figcaption", [(original or {}).get("caption", figure["caption"])])
        if original:
            continue
        if figure["type"] == "table":
            expect(f"{selector} th", figure["headers"])
            expect(f"{selector} td", [cell for row in figure["rows"] for cell in row])
        elif figure["type"] == "xy":
            # Axis/series text also appears in the HTML figure's numeric disclosure.
            expect(f"{selector} th", ["分面", "系列", figure["x_label"], figure["y_label"]])
            expect(f"{selector} td", [
                text for panel in figure["panels"] for series in panel["series"]
                for _ in series["x"] for text in (panel["title"], series["name"], "", "")
            ])
        elif figure["type"] in {"bars", "lines"}:
            # Units drawn exclusively inside external SVG plots have no HTML text node.
            columns = 1 if figure["type"] == "bars" else len(figure["series"])
            expect(f"{selector} td", [text for label in figure["labels"] for text in [label] + [""] * columns])
    return locations


PROBE = r"""
const diagnostics = [];
addEventListener("error", event => {
  diagnostics.push(event.message || event.target.getAttribute?.("src") ||
                   event.target.getAttribute?.("href") || "resource error");
}, true);
addEventListener("unhandledrejection", event => diagnostics.push(String(event.reason)));
addEventListener("securitypolicyviolation", event => {
  diagnostics.push(event.violatedDirective + ": " + event.blockedURI);
});

const one = selector => document.querySelector(selector);
const all = (selector, root = document) => [...root.querySelectorAll(selector)];
const settle = () => new Promise(resolve => setTimeout(resolve, 0));

function formula(host) {
  const math = host.querySelector("math");
  const annotation = math?.querySelector('annotation[encoding="application/x-tex"]');
  const visual = host.querySelector(".katex-html");
  const block = host.classList.contains("hh-block");
  return {
    mode: block ? "block" : "inline",
    source: annotation?.textContent ?? host.textContent,
    mathml: math?.namespaceURI === "http://www.w3.org/1998/Math/MathML" &&
            !!math.querySelector("semantics > :not(annotation)"),
    visual: !!visual?.textContent && visual.getAttribute("aria-hidden") === "true",
    display: !!host.querySelector(".katex-display"),
    layout: getComputedStyle(host).display,
    error: host.classList.contains("hh-error")
  };
}

function inaccessibleFormulaBoxes() {
  const failures = [];
  for (const host of all("article .hh-math:not(.hh-error)")) {
    const source = formula(host).source;
    const bases = all(".katex-html > :is(.base, .katex-base)", host);
    if (!bases.length || bases.some(base => !base.getBoundingClientRect().width)) {
      failures.push([source, "no visible formula box"]);
      continue;
    }
    // Allow intentional scroll regions. Check their entire reachable extent.
    for (const base of bases) {
      const box = base.getBoundingClientRect();
      for (let ancestor = base.parentElement; ancestor; ancestor = ancestor.parentElement) {
        const rect = ancestor.getBoundingClientRect();
        const css = getComputedStyle(ancestor);
        for (const [start, end, overflow, border, scroll, client, extent] of [
          ["left", "right", css.overflowX, "clientLeft", "scrollLeft", "clientWidth", "scrollWidth"],
          ["top", "bottom", css.overflowY, "clientTop", "scrollTop", "clientHeight", "scrollHeight"],
        ]) {
          if (overflow === "visible") continue;
          const low = rect[start] + ancestor[border];
          const scrollable = overflow === "auto" || overflow === "scroll";
          const high = low + ancestor[scrollable ? extent : client];
          const offset = scrollable ? ancestor[scroll] : 0;
          if (box[start] + offset < low - 2 || box[end] + offset > high + 2) {
            failures.push([source, start, ancestor.tagName, ancestor.className]);
          }
        }
      }
    }
  }
  return failures;
}

addEventListener("load", async () => {
  let result;
  try {
    result = await inspect();
  } catch (error) {
    diagnostics.push(String(error));
  }
  await settle();
  const report = document.createElement("pre");
  report.id = "hh-test-report";
  report.hidden = true;
  report.textContent = JSON.stringify({
    result, diagnostics, protocol: location.protocol, width: innerWidth,
    ready: document.documentElement.classList.contains("ready"),
    broken: all("img").filter(img => !img.complete || !img.naturalWidth)
                     .map(img => img.getAttribute("src")),
    remote: performance.getEntriesByType("resource").map(entry => new URL(entry.name).protocol)
                       .filter(protocol => protocol !== "file:" && protocol !== "data:")
  });
  document.body.append(report);
});
"""

HISTORY_PROBE = r"""
async function inspect() {
  const everyEvidenceOpen = () => all("#evidence details.point").every(item => item.open);
  const initial = all("#evidence details.point").map(item => item.open);
  const toggle = one("#evidence button.all");
  toggle.click();
  const expanded = [everyEvidenceOpen(), toggle.textContent];
  toggle.click();
  const collapsed = [all("#evidence details.point").every(item => !item.open), toggle.textContent];
  toggle.click();
  for (const item of all("article details")) item.open = true;
  await document.fonts.ready;
  const locations = Object.fromEntries(selectors.map(selector => [
    selector, all(selector).map(node => all(".hh-math", node).map(formula))
  ]));
  const walker = document.createTreeWalker(one("article"), NodeFilter.SHOW_TEXT);
  const raw = [];
  while (walker.nextNode()) {
    const text = walker.currentNode;
    if (!text.parentElement.closest(".hh-math, svg") && /\\\(|\\\[|\$\$/.test(text.data)) {
      raw.push(text.data.trim());
    }
  }
  return {
    initial, expanded, collapsed, locations, raw,
    total: all("article .hh-math").length,
    clipped: inaccessibleFormulaBoxes(),
    localFont: [...document.fonts].some(face => face.family.includes("KaTeX") && face.status === "loaded")
  };
}
"""

SEARCH_PROBE = r"""
async function inspect() {
  one(".search").click();
  const dialog = one("#search");
  const input = dialog.querySelector("input");
  const focus = document.activeElement === input;
  const cases = [];
  for (const query of ["", "ＨＨ－００１", "同名章节 留出核对词", "历史研究重构 历史甲", "完全不存在"]) {
    input.value = query;
    input.dispatchEvent(new Event("input", {bubbles: true}));
    cases.push([dialog.querySelector("p").textContent,
                all("ol a", dialog).map(link => link.getAttribute("href"))]);
  }
  const opened = dialog.open;
  input.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true, cancelable: true}));
  return {opened, focus, cases, closed: !dialog.open};
}
"""

EDGE_PROBE = r"""
async function inspect() {
  const question = one("#questions details");
  const questionFold = [question.open];
  for (let i = 0; i < 2; i++) {
    question.querySelector("summary").click();
    questionFold.push(question.open);
  }
  const ref = one("#ref-1");
  const initiallyRevealed = ref.closest("details").open && document.activeElement === ref;
  const backlink = ref.querySelector('a[href="#cite-1-2"]');
  const changed = new Promise(resolve => addEventListener("hashchange", resolve, {once: true}));
  backlink.click();
  await changed;
  const cite = one("#cite-1-2");
  const reached = [location.hash, cite.closest("details").open, document.activeElement === cite];
  cite.click();
  const note = one(".note:popover-open");
  const abstract = one(".abstract");
  return {
    questionFold, initiallyRevealed, reached,
    popover: all("a", note).map(link => link.getAttribute("href")),
    formulas: all(".hh-math", abstract).map(formula),
    fallback: all(".hh-error", abstract).map(node => [node.textContent, node.title]),
    citations: all("sup a", abstract).map(link => link.getAttribute("href")),
    unexpectedMarkup: !!abstract.querySelector("img, #injected, .injected, em"),
    abstractLinks: all("a", abstract).map(link => link.getAttribute("href")),
    literal: abstract.textContent.includes("价格 $5。") && abstract.textContent.includes("<em")
  };
}
"""


@unittest.skipUnless(BROWSER, "未指定 HUNCHHIVE_TEST_BROWSER")
class ReadingCopyBrowserTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="hh-reading-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def dump(self, path, probe, *, width=1280, fragment="", selectors=()):
        # Instrument a sibling of the actual export, under its unchanged file:// CSP.
        script = path.with_name("hh-test-probe.js")
        script.write_text("(() => {\n" + f"const selectors = {json.dumps(list(selectors))};\n"
                          + PROBE + probe + "\n})();", encoding="utf-8")
        instrumented = path.with_name(f"probe-{path.name}")
        source = path.read_text(encoding="utf-8")
        self.assertIn("</head>", source)
        instrumented.write_text(source.replace(
            "</head>", '<script src="hh-test-probe.js"></script></head>', 1), encoding="utf-8")
        with tempfile.TemporaryDirectory(dir=self.root, prefix="profile-") as profile:
            result = subprocess.run([
                BROWSER, "--headless", "--disable-gpu", "--disable-background-networking",
                "--disable-component-update", "--disable-extensions", "--disable-sync",
                "--no-first-run", "--no-default-browser-check",
                "--proxy-server=http://127.0.0.1:9", "--proxy-bypass-list=<-loopback>",
                "--host-resolver-rules=MAP * ~NOTFOUND",
                f"--user-data-dir={profile}", f"--window-size={width},900",
                "--virtual-time-budget=4000", "--dump-dom", instrumented.as_uri() + fragment,
            ], cwd=ROOT, capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = re.search(r'<pre id="hh-test-report"[^>]*>(.*?)</pre>', result.stdout, re.S)
        self.assertIsNotNone(report, "DOM did not report completion\n" + result.stderr)
        data = json.loads(unescape(report[1]))
        self.assertEqual(data["protocol"], "file:")
        self.assertEqual(data["diagnostics"], [])
        self.assertEqual(data["remote"], [])
        self.assertEqual(data["broken"], [])
        self.assertTrue(data["ready"], "The local reader script did not initialize")
        if width < 600:
            self.assertLess(data["width"], 600)
        else:
            self.assertGreaterEqual(data["width"], 1024)
        return data["result"]

    def assert_formulas(self, observed, expected):
        self.assertEqual([[hit["mode"], hit["source"]] for hit in observed], expected)
        for hit in observed:
            self.assertFalse(hit["error"], hit["source"])
            self.assertTrue(hit["mathml"], hit["source"])
            self.assertTrue(hit["visual"], hit["source"])
            self.assertEqual(hit["display"], hit["mode"] == "block", hit["source"])
            self.assertEqual(hit["layout"], hit["mode"], hit["source"])

    def test_all_historical_formula_locations_in_moved_copy(self):
        cards = [json.loads((ROOT / "examples" / "history" / f"{name}.json").read_text(encoding="utf-8"))
                 for name in HISTORY]
        originals = self.root / "originals"
        originals.mkdir()
        for item in cards:
            for figure in item["figures"]:
                if "original" in figure:
                    (originals / (figure["original"]["key"] + ".png")).write_bytes(PNG_PIXEL)

        for use_originals, widths in ((False, (1280, 500)), (True, (500,))):
            export = self.root / "export"
            render_catalog(cards, export, originals=originals if use_originals else None)
            moved = export.rename(self.root / f"搬移 后 {use_originals}")
            for name, item in zip(HISTORY, cards):
                locations = history_locations(item, use_originals)
                for width in widths:
                    with self.subTest(example=name, originals=use_originals, width=width):
                        dom = self.dump(moved / f'{item["id"]}.html', HISTORY_PROBE,
                                        width=width, selectors=locations)
                        self.assertEqual(dom["initial"], [False] * len(item["evidence"]))
                        self.assertEqual(dom["expanded"], [True, "全部收起"])
                        self.assertEqual(dom["collapsed"], [True, "全部展开"])
                        self.assertEqual(dom["raw"], [])
                        self.assertTrue(dom["localFont"], "No bundled KaTeX font loaded")
                        expected_total = sum(len(hits) for texts in locations.values() for hits in texts)
                        self.assertGreater(expected_total, 0)
                        self.assertEqual(dom["total"], expected_total)
                        self.assertTrue(any(mode == "block" for texts in locations.values()
                                            for hits in texts for mode, _ in hits))
                        for selector, texts in locations.items():
                            with self.subTest(location=selector):
                                nodes = dom["locations"][selector]
                                self.assertEqual(len(nodes), len(texts))
                                for actual, expected in zip(nodes, texts):
                                    self.assert_formulas(actual, expected)
                        self.assertEqual(dom["clipped"], [])

    def test_search_returns_separate_links_for_colliding_ids(self):
        items = mixed_cards()
        items[1]["evidence"] = [{"title": "额外核对", "body": ["只有证据中出现留出核对词"]}]
        index = render_catalog(items, self.root / "mixed")
        dom = self.dump(index, SEARCH_PROBE)
        self.assertTrue(dom["opened"] and dom["focus"] and dom["closed"])
        self.assertEqual(dom["cases"], [
            ["共 4 项", ["HH-001.html", "HH-002.html", "history-HH-001.html", "HH-003.html"]],
            ["共 2 项", ["HH-001.html", "history-HH-001.html"]],
            ["共 1 项", ["HH-001.html"]],
            ["共 1 项", ["history-HH-001.html"]],
            ["没有匹配的条目", []],
        ])

    def test_delimiters_untrusted_macros_and_citation_navigation(self):
        index = render_catalog([math_card()], self.root / "edges")
        dom = self.dump(index.with_name("HH-009.html"), EDGE_PROBE, fragment="#ref-1")
        self.assertEqual(dom["questionFold"], [False, True, False])
        self.assertTrue(dom["initiallyRevealed"])
        self.assertEqual(dom["reached"], ["#cite-1-2", True, True])
        self.assertEqual(dom["popover"], [REFERENCES[0], "#ref-1"])
        self.assertEqual(dom["citations"], ["#ref-1", "#ref-2"])
        self.assertEqual(dom["abstractLinks"], dom["citations"])
        self.assertFalse(dom["unexpectedMarkup"])
        self.assertTrue(dom["literal"])
        self.assertEqual(dom["fallback"], [[fr"\({expr}\)", "公式无法排版，请核对原式"]
                                           for expr in (*UNTRUSTED, UNDEFINED_MACRO)])
        self.assert_formulas([hit for hit in dom["formulas"] if not hit["error"]], [
            ["inline", r"\sqrt[3]{x}"], ["block", "x < y"], ["block", "x^2"],
            ["inline", LOCAL_MACRO], ["inline", "z+1"],
        ])


if __name__ == "__main__":
    unittest.main()
