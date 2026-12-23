"""Offline TeX support for plain text in reading copies and workbenches."""
from functools import lru_cache
from pathlib import Path
import re

ASSETS = Path(__file__).with_name("math_assets")
EQUATIONS = re.compile(r"(\\\(.*?\\\)|\\\[.*?\\\]|\$\$.*?\$\$)", re.S)


def outside_math(text, process):
    return "".join(part if i % 2 else process(part) for i, part in enumerate(EQUATIONS.split(text)))


@lru_cache(maxsize=1)
def library():
    def read(name):
        return (ASSETS/name).read_text(encoding="utf-8")
    notice = read("LICENSE.txt")
    code = "/*!\n" + notice + "*/\n" + read("katex.min.js") + "\n;\n" + read("math.js")
    css = read("katex.css") + "\n" + read("math.css")
    if "</script" in code.lower() or "</style" in css.lower():
        raise ValueError("内嵌数学库的资源格式无效")
    return css, code
