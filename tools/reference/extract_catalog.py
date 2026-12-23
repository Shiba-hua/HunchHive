#!/usr/bin/env python3
"""Verify a frozen catalogue and export structural metadata, without copying prose."""

import argparse
import csv
import io
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

from capture_catalog import ARTICLE_PATH, INDEX_URL, atomic_write, digest

VOID_TAGS = set("area base br col embed hr img input link meta param source track wbr".split())
SECTION_NAMES = {
    "Outcome": "outcome",
    "Significance if true": "significance",
    "Summary": "summary",
    "Supporting evidence": "support",
    "Experimental evidence": "experiment",
    "Potential follow-ups": "followups",
    "References": "references",
    "Data": "data",
    "Disclosure": "disclosure",
}
CORE = ("significance", "summary", "support", "followups", "references", "data")
WORD = re.compile(r"[^\W_]+(?:[’'\-][^\W_]+)*", re.UNICODE)
TOKEN = r"(?:S\s*)?\d{1,2}[a-z]?"
FIGURES = re.compile(
    rf"\b(?:figs?\.|figures?)\s*({TOKEN}(?:(?:\s*(?:[,–—-]|\band\b)\s*){TOKEN})*)",
    re.I,
)
FIGURE_NUMBER = re.compile(r"(S\s*)?(\d{1,2})(?:[a-z])?", re.I)
PROVENANCE_LABEL = re.compile(r"^(Data|Inputs|Method|Outputs)\b")
CAPTION_START = re.compile(rf"^(?:fig\.|figure)\s*{TOKEN}\s*[:.]", re.I)
INLINE_REF = re.compile(r"\[(\d+)\]")
REFERENCE_START = re.compile(r"^(?:\[(\d+)\]|(\d+)[.)])\s+")
URL = re.compile(r"https?://[^\s<>]+", re.I)
DOI = re.compile(r"\b10\.\d{4,9}/[^\s<>]+", re.I)
UNCERTAINTY = {
    "may": r"\bmay\b",
    "might": r"\bmight\b",
    "could": r"\bcould\b",
    "suggest": r"\bsuggest(?:s|ed|ing)?\b",
    "appear": r"\bappear(?:s|ed|ing)?\s+to\b",
    "likely": r"\blikely\b",
    "consistent_with": r"\bconsistent with\b",
    "hypothesize_propose": r"\b(?:hypothesi[sz]|propos)(?:e|es|ed|ing)\b",
}
OBSERVATION = re.compile(
    r"\b(?:we (?:found|observed|identified|detected|noticed|saw)|"
    r"(?:shows?|reveals?|indicat(?:es?|ed)) that|(?:we|they) measured)\b", re.I,
)
INFERENCE = re.compile(
    r"\b(?:may|might|could|suggest(?:s|ed)?|hypothesi[sz]e|propose|consistent with)\b", re.I,
)
LIMITATION = re.compile(
    r"\b(?:remain(?:s)? (?:unclear|unknown|untested)|we (?:cannot|could not)|"
    r"does not (?:show|prove|establish|distinguish)|"
    r"cannot (?:exclude|rule out|establish|distinguish)|"
    r"(?:has|have) not been (?:tested|shown|demonstrated)|"
    r"further (?:work|testing|evidence)|not yet (?:known|clear|established|tested))\b", re.I,
)
ALTERNATIVE = re.compile(
    r"\b(?:alternatively|alternative (?:explanation|possibility|interpretation)|"
    r"another possibility|cannot (?:exclude|rule out))\b", re.I,
)


@dataclass
class Node:
    tag: str
    attrs: dict = field(default_factory=dict)
    children: list = field(default_factory=list)

    def nodes(self, tag=None):
        for child in self.children:
            if isinstance(child, Node):
                if tag is None or child.tag == tag:
                    yield child
                yield from child.nodes(tag)

    def raw_text(self):
        if self.tag in {"style", "script", "noscript", "template"}:
            return ""
        if self.tag == "br":
            return " "
        content = "".join(c.raw_text() if isinstance(c, Node) else c for c in self.children)
        return f" {content} " if self.tag in {"p", "li", "td", "th", "h1", "h2", "h3", "h4"} else content

    def text(self):
        return " ".join(self.raw_text().split())


class Document(HTMLParser):
    def __init__(self, data):
        super().__init__()
        self.root = Node("")
        self.stack = [self.root]
        self.feed(data.decode("utf-8"))
        self.close()

    def handle_starttag(self, tag, attrs):
        node = Node(tag, dict(attrs))
        self.stack[-1].children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for offset in range(len(self.stack) - 1, 0, -1):
            if self.stack[offset].tag == tag:
                del self.stack[offset:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def one(values, label):
    found = list(values)
    if len(found) != 1:
        raise ValueError(f"{label}: expected one, got {len(found)}")
    return found[0]


def checked_html(path, url):
    html = path.read_bytes()
    record = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    if (
        record["sha256"] != digest(html) or record["bytes"] != len(html)
        or record["status"] != 200 or record["url"] != url
        or record["content_type"].split(";", 1)[0].strip().lower() != "text/html"
    ):
        raise ValueError("Response record does not match saved public HTML")
    doc = Document(html).root
    canonical = one(
        (node.attrs.get("href") for node in doc.nodes("link") if node.attrs.get("rel") == "canonical"),
        "canonical link",
    )
    if canonical != url:
        raise ValueError("Canonical link does not match requested URL")
    return doc, record


def blocks_text(blocks):
    return " ".join(node.text() for node in blocks)


def tags(blocks):
    for block in blocks:
        yield block
        yield from block.nodes()


def section_blocks(article):
    sections = []
    for node in article.children:
        if not isinstance(node, Node) or node.tag == "h1":
            continue
        if node.tag == "h2":
            key = SECTION_NAMES.get(node.text(), "other")
            if node.text().startswith("Appendix:"):
                key = "appendix"
            elif key == "other" and sections and sections[-1][0] == "experiment":
                key = "experimental_claim"
            sections.append((key, []))
        elif not sections:
            sections.append(("lead_in", [node]))
        else:
            sections[-1][1].append(node)
    return sections


def figure_ids(value):
    ids = set()
    for mention in FIGURES.finditer(value):
        for reference in FIGURE_NUMBER.finditer(mention[1]):
            ids.add(("S" if reference[1] else "") + str(int(reference[2])))
    return sorted(ids, key=lambda label: (label.startswith("S"), int(label.lstrip("S"))))


def ref_ids(text):
    return sorted({int(n) for n in INLINE_REF.findall(text)})


def first_cue_sentence(value, pattern):
    for number, sentence in enumerate(re.split(r"(?<=[.!?])\s+", value), 1):
        if re.search(pattern, sentence, re.I):
            return number
    return None


def cue_order(text):
    obs = OBSERVATION.search(text)
    inf = INFERENCE.search(text)
    if obs and inf:
        return "observation_first" if obs.start() < inf.start() else "inference_first"
    if obs:
        return "observation_only"
    if inf:
        return "inference_only"
    return "neither"


def evidence_groups(blocks):
    groups = []
    for node in blocks:
        if node.tag == "h3" or not groups:
            groups.append([])
        groups[-1].append(node)
    data = []
    for group in groups:
        paragraph_tags = Counter(node.tag for node in tags(group))
        value = blocks_text(group)
        paragraphs = [node for node in group if node.tag == "p"]
        provenance = []
        for node in tags(group):
            if node.tag == "li":
                label = PROVENANCE_LABEL.match(node.text())
                provenance.append(label[1].lower() if label else "other")
        data.append({
            "h3": int(group[0].tag == "h3"),
            "paragraphs": paragraph_tags["p"],
            "list_items": paragraph_tags["li"],
            "block_order": ">".join(node.tag for node in group),
            "provenance_labels": provenance,
            "figure_paragraph_positions": [index for index, node in enumerate(paragraphs, 1)
                                           if FIGURES.search(node.text())],
            "words": len(WORD.findall(value)),
            "figure_ids": figure_ids(value),
            "ref_ids": ref_ids(value),
            "observation_cue": int(bool(OBSERVATION.search(value))),
            "inference_cue": int(bool(INFERENCE.search(value))),
            "limitation_cue": int(bool(LIMITATION.search(value))),
            "alternative_cue": int(bool(ALTERNATIVE.search(value))),
        })
    return data


def pack(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def article_row(path, url, index_title, ordinal):
    doc, record = checked_html(path, url)
    main = one((node for node in doc.nodes("main") if node.attrs.get("id") == "view"), "main#view")
    article = one(main.nodes("article"), "article")
    title = one(article.nodes("h1"), "article h1").text()
    if not title or not index_title:
        raise ValueError("Empty index or article title")
    sections = section_blocks(article)
    order = [name for name, _ in sections]
    if tuple(name for name in order if name in CORE) != CORE:
        raise ValueError("Core headings missing, duplicated or out of order")
    by_name = dict(sections)
    parts = [
        {"section": key, "words": len(WORD.findall(blocks_text(nodes))),
         "paragraphs": sum(node.tag == "p" for node in tags(nodes)),
         "h3": sum(node.tag == "h3" for node in tags(nodes)),
         "tables": sum(node.tag == "table" for node in tags(nodes))}
        for key, nodes in sections
    ]
    content = blocks_text(
        node for key, nodes in sections if key not in {"references", "data"} for node in nodes
    )
    significance = blocks_text(by_name["significance"])
    summary = blocks_text(by_name["summary"])
    support = blocks_text(by_name["support"])
    count = Counter(node.tag for node in article.nodes())
    ref_nodes = [node for node in tags(by_name["references"]) if node.tag in {"p", "li"}]
    refs = [int(m[1] or m[2]) for node in ref_nodes if (m := REFERENCE_START.match(node.text()))]
    data_cited = ref_ids(blocks_text(by_name["data"]))
    referenced = set(ref_ids(content)) | set(data_cited)
    fig_ids = figure_ids(content)
    asset_tags = {"img", "picture", "svg", "canvas", "iframe", "video", "object", "embed"}
    reading = [node for node in tags(by_name["summary"] + by_name["support"]) if node.tag == "p"]
    caption_like = sum(bool(CAPTION_START.match(node.text())) for node in article.nodes("p"))
    back_links = sum(
        urljoin(url, node.attrs.get("href", "")) == INDEX_URL
        for nav in main.nodes("nav") for node in nav.nodes("a")
    )
    title_prefix = title.removesuffix(index_title) if title.endswith(index_title) else ""
    return {
        "catalogue_position": ordinal,
        "article_id": path.stem,
        "source_url": url,
        "canonical_matches": 1,
        "index_title_matches": int(index_title == title),
        "title_experimental_status_prefix": int(bool(re.fullmatch(r"Experimentally supported\W+", title_prefix))),
        "http_status": record["status"],
        "retrieved_utc": record["retrieved_utc"],
        "html_bytes": record["bytes"],
        "html_sha256": record["sha256"],
        "index_sha256": "",
        "h1_words": len(WORD.findall(title)),
        "article_words": len(WORD.findall(article.text())),
        "reading_words_excl_references_data": len(WORD.findall(content)),
        "article_chars_spaced": len(article.text()),
        "h2_count": count["h2"],
        "h3_count": count["h3"],
        "paragraph_count": count["p"],
        "list_item_count": count["li"],
        "table_count": count["table"],
        "table_row_count": count["tr"],
        "section_order": ">".join(order),
        "section_blocks": pack(parts),
        "title_hedges": pack([key for key, pattern in UNCERTAINTY.items() if re.search(pattern, title, re.I)]),
        "index_title_hedges": pack([key for key, pattern in UNCERTAINTY.items() if re.search(pattern, index_title, re.I)]),
        "significance_opens_with_if": int(bool(re.match(r"^if\b", significance, re.I))),
        "significance_first_if_sentence": first_cue_sentence(significance, r"\bif\b"),
        "significance_first_would_sentence": first_cue_sentence(significance, r"\bwould\b"),
        "summary_cue_order": cue_order(summary),
        "summary_paragraph_cues": pack([cue_order(node.text()) for node in by_name["summary"] if node.tag == "p"]),
        "summary_hedge_hits": pack({key: len(re.findall(pattern, summary, re.I)) for key, pattern in UNCERTAINTY.items()}),
        "summary_limitation_cue": int(bool(LIMITATION.search(summary))),
        "support_limitation_cue": int(bool(LIMITATION.search(support))),
        "summary_or_support_alternative_cue": int(bool(ALTERNATIVE.search(summary + " " + support))),
        "support_groups": pack(evidence_groups(by_name["support"])),
        "experiment_groups": pack(evidence_groups(by_name.get("experiment", []))),
        "experimental_claim_groups": pack(evidence_groups(by_name.get("experimental_claim", []))),
        "figure_mentions": len(list(FIGURES.finditer(content))),
        "figure_ids_mentioned_count": len(fig_ids),
        "figure_ids_mentioned": pack(fig_ids),
        "summary_or_support_figure_paragraphs": sum(bool(FIGURES.search(node.text())) for node in reading),
        "rendered_figure_count": None,
        "static_figure_elements": count["figure"],
        "static_figcaption_elements": count["figcaption"],
        "static_caption_like_paragraphs": caption_like,
        "static_media_elements": sum(count[tag] for tag in asset_tags),
        "static_details_elements": count["details"],
        "static_summary_elements": count["summary"],
        "static_article_links": count["a"],
        "static_back_to_index_links": back_links,
        "reference_block_count": len(ref_nodes),
        "numbered_reference_count": len(refs),
        "reference_contiguous_from_one": int(refs == list(range(1, len(refs) + 1)) and bool(refs)),
        "cited_reference_ids": pack(sorted(referenced)),
        "data_cited_reference_ids": pack(data_cited),
        "reference_ids_cited_without_entry": pack(sorted(referenced - set(refs))),
        "reference_ids_without_detected_citation": pack(sorted(set(refs) - referenced)),
        "reference_text_url_count": sum(len(URL.findall(node.text())) for node in ref_nodes),
        "reference_text_doi_count": sum(len(DOI.findall(node.text())) for node in ref_nodes),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--csv", required=True, type=Path)
    parser.add_argument("--expected", type=int, default=270)
    args = parser.parse_args()
    doc, index_record = checked_html(args.snapshot / "index.html", INDEX_URL)
    main = one((node for node in doc.nodes("main") if node.attrs.get("id") == "view"), "index main#view")
    nav = one(main.nodes("nav"), "index nav")
    anchors = []
    for link in nav.nodes("a"):
        url = urljoin(INDEX_URL, link.attrs.get("href", ""))
        match = ARTICLE_PATH.fullmatch(url.removeprefix("https://conjectures.claude.com"))
        if not match:
            raise ValueError("Unexpected anchor in catalogue list")
        anchors.append((match[1], url, link.text()))
    if len(anchors) != args.expected or len({number for number, _, _ in anchors}) != args.expected:
        raise ValueError(f"Expected {args.expected} distinct catalogue anchors, got {len(anchors)}")
    rows = []
    errors = []
    for ordinal, (number, url, title) in enumerate(anchors, 1):
        try:
            row = article_row(args.snapshot / "pages" / f"{number}.html", url, title, ordinal)
        except (ValueError, OSError, KeyError) as exc:
            errors.append(f"{number}: {exc}")
        else:
            row["index_sha256"] = index_record["sha256"]
            rows.append(row)
    if errors:
        for error in errors:
            print(error)
        print(f"Verified {len(rows)}/{args.expected}; output left untouched")
        return 1
    with io.StringIO(newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
        atomic_write(args.csv, stream.getvalue().encode("utf-8"))
    print(f"Verified and exported {len(rows)}/{args.expected} articles")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
