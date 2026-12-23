"""Rebuild pinned offline math assets from the official package and OFL text."""
import argparse
from base64 import b64encode
from hashlib import sha256, sha512
from pathlib import Path
import re
import tarfile

VERSION = "0.19.1"
INTEGRITY = "jG8uKntjSEcm2EpQOh0XturpPuuC9r3Sq5HLHdsFdWZT27E672SF19QEi+of0/YeOy15lDgRhKvr5614uRrEfA=="
OFL_SHA = "1d361a8f8e8ce6e68457dcd93fb56e162e6baa3bbb7e7573a290d44399f6b57e"


def build(src, ofl, out):
    if b64encode(sha512(src.read_bytes()).digest()).decode() != INTEGRITY:
        raise ValueError("npm KaTeX package integrity mismatch")
    if sha256(ofl.read_bytes()).hexdigest() != OFL_SHA:
        raise ValueError("OFL text changed")
    names = set()
    with tarfile.open(src) as ar:
        def read(path):
            return ar.extractfile("package/" + path).read()
        def embed(match):
            name = match[1]
            font = read("dist/fonts/" + name + ".woff2")
            if not font.startswith(b"wOF2"):
                raise ValueError("Expected a WOFF2 file")
            names.add(name.split("-")[0])
            return 'src:url("data:font/woff2;base64,' + b64encode(font).decode() + '") format("woff2")'
        css, count = re.subn(r'src:url\(fonts/([\w-]+)\.woff2\)[^}]+', embed,
                             read("dist/katex.min.css").decode())
        if count != 20 or "url(fonts/" in css:
            raise ValueError("Unresolved or missing fonts")
        license_text = (
            f"KaTeX {VERSION}\nhttps://github.com/KaTeX/KaTeX/tree/v{VERSION}\n\n"
            + read("LICENSE").decode()
            + "\n\nBundled WOFF2 fonts (unchanged)\n"
            + "Copyright (c) 2009-2010, Design Science, Inc. (<www.mathjax.org>)\n"
            + "Copyright (c) 2014-2018 Khan Academy (<www.khanacademy.org>),\n"
            + "with Reserved Font Names " + ", ".join(sorted(names)) + ".\n\n"
            + ofl.read_text(encoding="utf-8").split("\n\n", 1)[1]
        )
        out.mkdir(parents=True, exist_ok=True)
        (out/"katex.min.js").write_bytes(read("dist/katex.min.js"))
        (out/"katex.css").write_text(css, encoding="utf-8")
        (out/"LICENSE.txt").write_text(license_text, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("ofl", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    build(args.archive, args.ofl, args.dest)
