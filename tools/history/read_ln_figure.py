"""Read blue ink in Zhu et al., arXiv:2503.10622v1, p. 3, Fig. 2 (ViT-B).

Run python3 -I read_ln_figure.py PDF with Poppler pdfimages, Pillow and NumPy.
Numeric JSON rows, sorted by layer then signed bin index:
[layer, k, x_left, x_right, x_min, x_at_y50, x_max, y_min, y10, y50, y90, y_max].
The bin is [x_left, x_right). Quantiles describe visible pixel positions.
Only (x_at_y50, y50) is a paired location. No recovery of sample counts.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import zlib

import numpy as np
from PIL import Image


SHA256 = "0a7a9601e1d8084979def010725bd596caaf8fbd6d6b5b58431b0e3f0877d9a1"
SIZE = (6476, 1359)
# Zero-based pixel centers. Interior [left, right), ticks at -step, 0, +step.
PANELS = (
    # LN layer, left, right, horizontal tick centers, step, bin width
    (5, 374, 1826, (658, 1100, 1541), 10, 0.5),
    (15, 1903, 3356, (1999, 2629, 3260), 100, 4),
    (20, 3432, 4885, (3528, 4159, 4789), 100, 4),
    (25, 4962, 6415, (5058, 5688, 6319), 100, 4),
)
Y_TICKS = (1035, 702, 368)  # -20, 0, +20


def read_rgb(pdf):
    if hashlib.sha256(pdf).hexdigest() != SHA256:
        raise ValueError("PDF SHA-256 mismatch. Calibration requires arXiv:2503.10622v1.")
    listing = subprocess.check_output(
        ["pdfimages", "-f", "3", "-l", "3", "-list", "-"], input=pdf
    )
    if not any(line.split()[:12] == b"3 0 image 6476 1359 rgb 3 8 image no 335 0".split()
               for line in listing.splitlines()):
        raise ValueError("Unexpected page 3 image inventory.")

    # These two Flate streams have no predictor in the hash-checked file.
    # Read them in memory so no extracted artwork is written to disk.
    def stream(number):
        start = pdf.index(b"\n%d 0 obj\n" % number)
        return zlib.decompress(pdf[pdf.index(b"stream\n", start) + 7:])

    if stream(359) != b"\xff" * (SIZE[0] * SIZE[1]):
        raise ValueError("Expected an opaque soft mask.")
    return np.asarray(Image.frombytes("RGB", SIZE, stream(335)))


def scale(pixel, ticks, step):
    # Least-squares fit of pixel = intercept + slope * tick value, inverted.
    return (pixel - sum(ticks) / 3) * (2 * step / (ticks[2] - ticks[0]))


def measure(rgb, threshold=13):
    for layer, left, right, ticks, step, width in PANELS:
        patch = rgb[242:1162, left:right].astype(np.int16)
        blue = patch[:, :, 2] - patch[:, :, :2].max(axis=2)
        v, u = np.nonzero(blue >= threshold)  # each selected pixel once
        x = scale(u + left, ticks, step)
        y = scale(v + 242, Y_TICKS, 20)
        bins = np.floor(x / width + 0.5).astype(int)
        for k in np.unique(bins).tolist():
            select = bins == k
            xs, ys = x[select], y[select]
            # Inverse empirical CDF selects actual rows even across gaps.
            q = np.quantile(ys, [0.1, 0.5, 0.9], method="inverted_cdf")
            x_on_row = np.quantile(xs[ys == q[1]], 0.5, method="inverted_cdf")
            values = [xs.min(), x_on_row, xs.max(), ys.min(), *q, ys.max()]
            yield [layer, k, (k - 0.5) * width, (k + 0.5) * width,
                   *(round(float(value), 3) for value in values)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    args = parser.parse_args()
    try:
        rows = list(measure(read_rgb(args.pdf.read_bytes())))
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    sys.stdout.write("[\n" + ",\n".join(json.dumps(row, allow_nan=False) for row in rows) + "\n]\n")


if __name__ == "__main__":
    main()
