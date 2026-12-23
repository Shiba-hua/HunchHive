"""Render seven original figures from authorized local v1 PDFs using Poppler."""

import argparse
import hashlib
from pathlib import Path
import struct
import subprocess
from typing import NamedTuple


# SHA-256 of the complete PDF, including the arXiv version stamp.
SHA256 = {
    "resnet.pdf": "1e0651b6810ecba34a3dbc5b5b0209226f889004607c1f203540a48d64e5a93a",
    "highway.pdf": "eb0d04f04c4d69f8504226b3233b583e79b84c7d2ce325094282ffce9bd39c61",
    "lowrank.pdf": "38a259c1926b724363fcfbd8e5f80fcadf0dd8d9ab6944fea8c00e74fd7590b0",
    "dyt.pdf": "0a7a9601e1d8084979def010725bd596caaf8fbd6d6b5b58431b0e3f0877d9a1",
}


class Figure(NamedTuple):
    paper: str
    page: int
    number: int
    # PDF points from the top left, with exclusive right and bottom bounds.
    box: tuple


PIXELS_PER_POINT = 15  # 1080 dpi
FIGURES = {
    "resnet-curves": Figure("resnet.pdf", 1, 1, (305, 222, 548, 304)),
    "resnet-block": Figure("resnet.pdf", 2, 2, (94, 76, 236, 157)),
    "highway": Figure("highway.pdf", 5, 2, (53, 65, 545, 336)),
    "lora-block": Figure("lowrank.pdf", 1, 1, (381, 521, 506, 631)),
    "dyt-ln": Figure("dyt.pdf", 3, 2, (62, 61, 538, 338)),
    # Keep both printed -6 labels, including the apparent typo at the right.
    "dyt-tanh": Figure("dyt.pdf", 3, 3, (341, 587, 547, 700)),
    "dyt-tokens": Figure("dyt.pdf", 4, 4, (69, 112, 538, 222)),
}


def render(pdf, figure):
    left, top, right, bottom = (v * PIXELS_PER_POINT for v in figure.box)
    width, height = right - left, bottom - top
    page = str(figure.page)
    # Send exactly the bytes we verified. Poppler receives no input or output path.
    png = subprocess.check_output([
        "pdftocairo", "-png", "-singlefile", "-f", page, "-l", page,
        "-r", str(72 * PIXELS_PER_POINT), "-x", str(left), "-y", str(top),
        "-W", str(width), "-H", str(height), "-", "-",
    ], input=pdf)
    header = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + struct.pack(">II", width, height)
    if not png.startswith(header) or not png.endswith(b"\0\0\0\0IEND\xaeB\x60\x82"):
        raise ValueError(f"Unexpected PNG for {figure.paper} Fig. {figure.number}")
    return png


def extract(papers, dest):
    verified = {}
    for name, digest in SHA256.items():
        path = papers / name
        if not path.is_file():
            raise FileNotFoundError(f"Missing local PDF: {name}")
        pdf = path.read_bytes()
        if hashlib.sha256(pdf).hexdigest() != digest:
            raise ValueError(f"SHA-256 mismatch: {name} (see figures.md for the v1 source)")
        verified[name] = pdf

    # Finish the full set before creating files. Never overwrite unrelated work.
    outputs = {dest / (key + ".png"): render(verified[fig.paper], fig)
               for key, fig in FIGURES.items()}
    for path, data in outputs.items():
        if path.is_symlink() or (path.exists() and path.read_bytes() != data):
            raise FileExistsError(f"Refusing to replace {path.name}. Use a fresh destination.")
    dest.mkdir(parents=True, exist_ok=True)
    for path, data in outputs.items():
        if not path.exists():
            with path.open("xb") as stream:
                stream.write(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--papers", required=True, type=Path, help="Directory of local PDFs")
    parser.add_argument("--dest", required=True, type=Path, help="Local PNG output directory")
    args = parser.parse_args()
    try:
        extract(args.papers, args.dest)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
