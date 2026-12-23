"""Extract the four displayed polylines from ResNet arXiv v1 Figure 1.

Usage: python3 resnet_curves.py INPUT.pdf > series.json
Requires pdftocairo (Poppler). The SVG is read from stdout and is never saved.
"""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET


PDF_SHA256 = "1e0651b6810ecba34a3dbc5b5b0209226f889004607c1f203540a48d64e5a93a"
SVG = "{http://www.w3.org/2000/svg}"
BLACK = "rgb(0%, 0%, 0%)"
COLORS = {"rgb(74.902344%, 74.902344%, 0%)": "20 层", "rgb(100%, 0%, 0%)": "56 层"}
PANELS = ("训练集", "测试集")
COUNTS = (62, 47, 61, 44)
# Tolerance in SVG points for independently serialized copies of an edge.
EDGE_EPS = 0.000002


def require(condition, message):
    if not condition:
        raise ValueError(message)


def vertices(path, data=None):
    """Read a single absolute M/L subpath in SVG page coordinates."""
    tokens = (path.attrib["d"] if data is None else data).split()
    commands = tokens[::3]
    require(
        len(tokens) % 3 == 0 and commands == ["M"] + ["L"] * (len(commands) - 1),
        "Expected one absolute M/L subpath",
    )
    points = [(float(x), float(y)) for x, y in zip(tokens[1::3], tokens[2::3])]
    transform = path.get("transform")
    if transform is None:
        return points
    require(transform.startswith("matrix(") and transform.endswith(")"), "Expected an SVG matrix")
    a, b, c, d, e, f = map(float, transform[7:-1].replace(",", " ").split())
    return [(a * x + c * y + e, b * x + d * y + f) for x, y in points]


def rectangle(path):
    data, close, _ = path.attrib["d"].partition("Z")
    points = vertices(path, data)
    xs = sorted({x for x, _ in points})
    ys = sorted({y for _, y in points})
    require(close and len(points) == 4 and len(xs) == len(ys) == 2, "Expected a rectangle")
    require(len(set(points)) == 4, "Expected four distinct rectangle corners")
    return xs[0], ys[0], xs[1], ys[1]


def axes(root):
    """Use each panel's drawn axes and validate against its labeled ticks."""
    strokes = [
        (index, vertices(path))
        for index, path in enumerate(root)
        if path.tag == SVG + "path"
        and path.get("stroke") == BLACK
        and path.get("stroke-width") == "0.12"
    ]
    require(len(strokes) == 24 and all(len(p) == 2 for _, p in strokes), "Unexpected axis strokes")
    bounds = []
    for start in (0, 12):
        baseline_index, ((left, bottom), (line_right, line_y)) = strokes[start]
        _, ((vertical_x, vertical_y), (top_x, top)) = strokes[start + 1]
        # The tiny filled cap immediately after the baseline reaches the
        # common right clipping edge. The centerline alone ends short of it.
        cap_left, cap_top, right, _ = rectangle(root[baseline_index + 1])
        require(
            left == vertical_x == top_x and bottom == line_y == vertical_y
            and left < line_right < right and top < bottom
            and abs(cap_left - line_right) <= EDGE_EPS
            and abs(cap_top - bottom) <= EDGE_EPS,
            "Axis intersection or right cap does not match",
        )
        for tick, (_, ((x, y), (tip_x, tip_y))) in enumerate(strokes[start + 2:start + 9]):
            require(
                x == tip_x and y == bottom and tip_y < y
                and abs((x - left) * 6.4 / (right - left) - tick) < 0.013,
                "X tick disagrees with the panel calibration",
            )
        for tick, (_, ((x, y), (tip_x, tip_y))) in enumerate(strokes[start + 9:start + 12]):
            require(
                y == tip_y and x == left and tip_x > x
                and abs((bottom - y) * 20 / (bottom - top) - 10 * tick) < 0.014,
                "Y tick disagrees with the panel calibration",
            )
        bounds.append((left, top, right, bottom))
    return bounds


def extract(svg):
    root = ET.fromstring(svg)
    clips = {clip.attrib["id"]: clip for clip in root.iter(SVG + "clipPath")}
    traces = [
        (group, path)
        for group in root.findall(SVG + "g")
        if "clip-path" in group.attrib
        for path in group.findall(SVG + "path")
        if path.get("stroke") in COLORS
    ]
    require(len(traces) == len(COUNTS), "Expected exactly four clipped colored paths")
    panel_bounds = axes(root)
    series = []
    for index, (group, path) in enumerate(traces):
        panel = index // 2
        name = COLORS[path.attrib["stroke"]]
        require(name == ("20 层", "56 层")[index % 2], "Unexpected curve order or colors")
        reference = re.fullmatch(r"url\(#([-\w]+)\)", group.attrib["clip-path"])
        require(reference is not None and len(group) == 1, "Unexpected clip group")
        clip = clips[reference[1]]
        require(len(clip) == 1 and clip[0].tag == SVG + "path", "Unexpected clip geometry")
        clip_left, clip_top, clip_right, clip_bottom = rectangle(clip[0])
        left, top, right, bottom = panel_bounds[panel]
        points = vertices(path)
        require(len(points) == COUNTS[index], f"Unexpected vertex count for {PANELS[panel]} {name}")
        require(
            left < clip_left < right and top < clip_bottom <= bottom
            and abs(clip_top - top) <= EDGE_EPS and abs(clip_right - right) <= EDGE_EPS
            and abs(points[0][1] - clip_top) <= EDGE_EPS
            and abs(points[-1][0] - clip_right) <= EDGE_EPS,
            "Unexpected trace entry or exit at a clipping edge",
        )
        require(
            all(clip_left - EDGE_EPS <= x <= clip_right + EDGE_EPS
                and clip_top - EDGE_EPS <= y <= clip_bottom + EDGE_EPS for x, y in points),
            "A trace vertex lies outside its clip",
        )
        require(
            all(a[0] <= b[0] for a, b in zip(points, points[1:])),
            "A trace moves backwards in x",
        )
        # Rounding absorbs sub-micropoint edge discrepancies. Keep the order
        # and multiplicity, including the test 56-layer vertical segment.
        xs = [round((x - left) * 6.4 / (right - left), 6) for x, _ in points]
        ys = [round((bottom - y) * 20 / (bottom - top), 6) for _, y in points]
        require(xs[-1] == 6.4 and ys[0] == 20, "Incorrect calibrated boundary")
        require(all(0 <= x <= 6.4 for x in xs) and all(0 <= y <= 20 for y in ys),
                "A calibrated coordinate lies outside the plot")
        series.append({"panel": PANELS[panel], "name": name, "x": xs, "values": ys})
    return series


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pdf", type=Path, help="original arXiv v1 PDF")
    args = parser.parse_args()

    try:
        pdf = args.pdf.read_bytes()
        require(hashlib.sha256(pdf).hexdigest() == PDF_SHA256, "Input SHA-256 does not match arXiv v1")
        svg = subprocess.run(
            ["pdftocairo", "-f", "1", "-l", "1", "-svg", "-", "-"],
            input=pdf,
            stdout=subprocess.PIPE,
            check=True,
        ).stdout
        print(json.dumps(extract(svg), ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, subprocess.CalledProcessError, ET.ParseError, ValueError, KeyError) as error:
        parser.exit(1, f"resnet_curves: {error}\n")


if __name__ == "__main__":
    main()
