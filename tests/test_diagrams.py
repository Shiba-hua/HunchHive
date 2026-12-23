"""Offline figure contracts, history data and initial disclosure state."""

import json
from pathlib import Path
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET

from hunchhive import plots
from hunchhive.catalog import render_catalog, validate_card


def history(name):
    path = Path(__file__).resolve().parents[1] / "examples" / "history" / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def branch(**updates):
    return {"type": "branch", "title": "分流", "caption": "相加 [1]", "placement": "summary",
            "input": "u", "bypass": "u", "steps": [{"op": "function", "label": "变换"}],
            "sum": "v", "equation": "v = u + f(u)", **updates}


class Diagrams(unittest.TestCase):
    def export(self, card):
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder)
            render_catalog([card], dest)
            return (dest / (card["id"] + ".html")).read_text(encoding="utf-8")

    def test_invalid_operations(self):
        step = {"op": "relu", "label": "ReLU"}
        cases = [
            branch(steps=[]), branch(steps=[step] * 4), branch(steps=["text"]),
            branch(steps=[dict(step, op="wide")]), branch(steps=[dict(step, size="1")]),
            branch(steps=[dict(step, result=0)]), branch(steps=[dict(step, op=[])]),
            branch(after=dict(step, result="x")), branch(projection=dict(step, op="image")),
            branch(projection=dict(step, href="bad")), branch(svg="<svg/>"), branch(sum=""),
        ]
        for fig in cases:
            with self.subTest(fig=fig), self.assertRaisesRegex(ValueError, r"figures\[0\]"):
                validate_card(dict(history("resnet"), figures=[fig]))

    def test_labels_are_inert_and_zoom_safe(self):
        bad = '"><script>alert(1)</script><image href="bad"/> &'
        fig = branch(title=bad, input=bad, equation=bad, bypass=bad, steps=[
            {"op": "tall", "label": bad, "size": bad, "result": bad}])
        page = self.export(dict(history("resnet"), figures=[fig, fig]))
        svgs = re.findall(r'<svg class="branch".*?</svg>', page, re.S)
        self.assertEqual(len(svgs), 2)
        for source in svgs:
            root = ET.fromstring(source)
            self.assertEqual(root.get("role"), "img")
            self.assertIn(bad, root.get("aria-label"))
            self.assertTrue(root.get("viewBox"))
            self.assertEqual(root.findtext("title"), bad)
            for element in root.iter():
                self.assertIn(element.tag, {"svg", "title", "g", "text", "tspan", "path", "rect", "circle"})
                self.assertFalse(any(k.startswith("on") or k in ("id", "href", "style")
                                     for k in element.attrib))

    def test_invalid_scales_and_facets(self):
        xy = history("resnet")["figures"][1]
        bar = history("lora")["figures"][1]
        ordinary = {k: v for k, v in xy.items() if k in ("title", "caption", "placement")}
        line = dict(ordinary, type="lines", labels=["a", "b"], unit="%",
                    series=[dict(name="a", values=[1, 3], panel="example")])
        cases = [dict(line, y_range=v) for v in
                 (None, [1], [3, 3], [20, 0], [0, 1], [True, 20], [0, float("inf")])]
        cases += [dict(line, x_label=[]), dict(bar, y_range=[1, 800]),
                  dict(line, series=[dict(line["series"][0], panel="")]),
                  dict(line, series=[line["series"][0], {"name": "x", "values": [1]*2}]),
                  dict(xy, panels=[]), dict(xy, panels=[dict(xy["panels"][0], series=[])]),
                  dict(bar, categories=["only one"]), dict(bar, groups=["a"]*4)]
        for fig in cases:
            with self.subTest(fig=fig), self.assertRaises(ValueError):
                validate_card(dict(history("resnet"), figures=[fig]))

    def test_history_curves_and_table(self):
        card = history("resnet")
        chart = card["figures"][1]
        page = self.export(card)
        svg = ET.fromstring(plots.svg(chart))
        self.assertIn(plots.name(chart), page)
        self.assertIn(plots.name(chart, True), page)
        self.assertIn("Matplotlib", plots.svg(chart).decode())
        counts = []
        for i, panel in enumerate(chart["panels"]):
            self.assertEqual(panel["x_range"], [0, 6.4])
            for j, line in enumerate(panel["series"]):
                g = svg.find(f".//*[@id='series-{i}-{j}']")
                path = g.find("{*}path")
                coords = re.findall(r"[ML]\s*([-+.0-9]+)\s+([-+.0-9]+)", path.attrib["d"])
                self.assertIn(line["color"], path.attrib["style"].lower())
                counts.append(len(coords))
                self.assertEqual(len(line["x"]), len(coords))
                # Check every vertex for matching data under the renderer's affine projection.
                for point, values in zip(zip(*coords), [line["x"], line["values"]]):
                    self.assertNotEqual(values[-1], values[0])
                    k = (float(point[-1])-float(point[0])) / (values[-1]-values[0])
                    for t,v in zip(point,values):
                        self.assertAlmostEqual(float(t)-float(point[0]), k*(v-values[0]), places=4)
                self.assertIn(f"<td>{line['values'][-1]}</td>", page)
        self.assertEqual(counts, [62, 47, 61, 44])
        self.assertEqual(chart["y_range"], [0, 20])

    def test_legend_and_bar_values(self):
        chart = history("lora")["figures"][1]
        self.assertEqual(chart["values"], [322, 207, 774, 774])
        for compact in (False, True):
            data = plots.svg(chart, compact=compact)
            self.assertNotIn(b"_nolegend_", data)
            self.assertIn(b"DID", data)
            self.assertIn(b"SAID", data)
            widths = []
            for i in range(4):
                node = ET.fromstring(data).find(f".//*[@id='bar-{i}']/{{*}}path")
                points = re.findall(r"[ML] [0-9.]+ ([0-9.]+)", node.attrib["d"])
                widths.append(max(map(float,points))-min(map(float,points)))
            self.assertAlmostEqual(widths[2], widths[3])
            self.assertAlmostEqual(widths[0]/widths[1], 322/207, places=5)

    def test_overview_paths(self):
        for name, symbols in (("resnet", ["kernel", "relu", "kernel"]),
                              ("lora", ["wide", "tall", "scale"])):
            card = history(name)
            fig = card["figures"][0]
            self.assertEqual([step["op"] for step in fig["steps"]], symbols)
            svg = ET.fromstring(re.search(r'<svg class="branch".*?</svg>', self.export(card), re.S)[0])
            self.assertIsNotNone(svg.find("g[@class='bypass']"))
            self.assertIsNotNone(svg.find("g[@class='transform']"))
            if name == "lora":
                self.assertTrue(svg.findall(".//tspan[@baseline-shift]"))
                self.assertEqual([fig["projection"]["size"], *(s["size"] for s in fig["steps"][:2])],
                                 ["m × n", "r × n", "m × r"])
                self.assertEqual(fig["steps"][-1]["label"], "÷ r")
            else:
                self.assertEqual(fig["after"]["op"], "relu")

    def test_headline_and_disclosures(self):
        card = dict(history("resnet"), article_title="前一部分，后一部分")
        page = self.export(card)
        self.assertIn("<h1><span>前一部分，</span><span>后一部分</span></h1>", page)
        questions = page.split('id="questions">')[1].split("</section>")[0]
        evidence = page.split('id="evidence">')[1].split("</section>")[0]
        self.assertIn('class="followup-intro"', questions)
        self.assertNotIn('<details class="point" open>', questions)
        self.assertEqual(questions.count('<details class="point">'), len(card["followups"]))
        self.assertEqual(evidence.count('<details class="point">'), len(card["evidence"]))
