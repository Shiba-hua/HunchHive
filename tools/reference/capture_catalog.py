#!/usr/bin/env python3
"""Capture public catalogue HTML without loading subresources or running scripts."""

import argparse
import concurrent.futures
import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

INDEX_URL = "https://conjectures.claude.com/genome-gazing"
ARTICLE_PATH = re.compile(r"/genome-gazing/([1-9][0-9]*)\Z")
RETRYABLE = {408, 429, 500, 502, 503, 504}


class Catalogue(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.ids = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get("href")
        if tag == "a" and href:
            url = urljoin(INDEX_URL, href)
            if url.startswith(INDEX_URL + "/"):
                match = ARTICLE_PATH.fullmatch(url.removeprefix("https://conjectures.claude.com"))
                if match:
                    self.ids.append(int(match[1]))


class ArticlePresence(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.in_article = False
        self.headings = set()
        self.feed(html.decode("utf-8"))
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "article":
            self.in_article = True
        elif self.in_article and tag in {"h1", "h2"}:
            self.headings.add(tag)

    def handle_endtag(self, tag):
        if tag == "article":
            self.in_article = False


def has_article(html):
    return ArticlePresence(html).headings == {"h1", "h2"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Pacer:
    def __init__(self, interval):
        self.interval = interval
        self.next_start = 0
        self.lock = threading.Lock()

    def pause(self):
        with self.lock:
            time.sleep(max(0, self.next_start - time.monotonic()))
            self.next_start = time.monotonic() + self.interval

    def defer(self, seconds):
        with self.lock:
            self.next_start = max(self.next_start, time.monotonic() + seconds)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def atomic_write(path, data):
    pending = path.with_suffix(path.suffix + ".part")
    pending.write_bytes(data)
    pending.replace(path)


def retry_delay(header, attempt):
    if header:
        try:
            return max(0, int(header))
        except ValueError:
            try:
                return max(0, (parsedate_to_datetime(header) - datetime.now(timezone.utc)).total_seconds())
            except (ValueError, TypeError, OverflowError):
                pass
    return 2 ** attempt


def capture(path, url, pacer, article=False):
    sidecar = path.with_suffix(".json")
    if sidecar.is_file() and path.is_file():
        record = json.loads(sidecar.read_text(encoding="utf-8"))
        html = path.read_bytes()
        if record["url"] != url or record["status"] != 200 or record["sha256"] != digest(html):
            raise ValueError(f"Existing capture failed integrity checks: {path.name}")
        if not article or has_article(html):
            return
        preserve_shell(path, html, record)
        path.unlink()
        sidecar.unlink()

    opener = urllib.request.build_opener(NoRedirect)
    for attempt in range(4):
        headers = {"Accept": "text/html"}
        if attempt == 0:
            headers["User-Agent"] = "HunchHive-Editorial-Reference/0.1"
        else:
            headers["Cache-Control"] = "no-cache"
        request = urllib.request.Request(url, headers=headers)
        pacer.pause()
        try:
            with opener.open(request, timeout=25) as response:
                if response.status != 200 or response.url != url:
                    raise ValueError(f"Unexpected response: {response.status}")
                if response.headers.get_content_type() != "text/html":
                    raise ValueError("Response is not HTML")
                html = response.read()
                record = {
                    "url": url,
                    "status": response.status,
                    "content_type": response.headers["Content-Type"],
                    "retrieved_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "sha256": digest(html),
                    "bytes": len(html),
                    "etag": response.headers.get("ETag"),
                    "last_modified": response.headers.get("Last-Modified"),
                }
            if article and not has_article(html):
                preserve_shell(path, html, record)
                if attempt == 3:
                    raise ValueError("HTTP 200 repeated, but no article body was present")
                pacer.defer(2 ** attempt)
                continue
            if path.is_file() and path.read_bytes() != html:
                raise ValueError(f"Existing unrecorded capture differs: {path.name}")
            atomic_write(path, html)
            atomic_write(sidecar, (json.dumps(record, indent=2) + "\n").encode("utf-8"))
            return
        except urllib.error.HTTPError as exc:
            if exc.code not in RETRYABLE or attempt == 3:
                raise
            delay = retry_delay(exc.headers.get("Retry-After"), attempt)
            if delay > 60:
                raise
            pacer.defer(delay)
        except (urllib.error.URLError, TimeoutError):
            if attempt == 3:
                raise
            pacer.defer(2 ** attempt)


def preserve_shell(path, html, record):
    variants = path.parent.parent / "variants"
    variants.mkdir(exist_ok=True)
    name = f'{path.stem}-shell-{record["sha256"][:12]}'
    atomic_write(variants / f"{name}.html", html)
    atomic_write(variants / f"{name}.json", (json.dumps(record, indent=2) + "\n").encode("utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--expected", type=int, default=270)
    parser.add_argument("--article", type=int, action="append",
                        help="Limit capture to selected IDs in the frozen index")
    args = parser.parse_args()
    (args.snapshot / "pages").mkdir(parents=True, exist_ok=True)
    pacer = Pacer(0.35)
    index = args.snapshot / "index.html"
    capture(index, INDEX_URL, pacer)
    ids = Catalogue(index.read_text(encoding="utf-8")).ids
    if len(ids) != args.expected or len(set(ids)) != args.expected:
        parser.error(f"Expected {args.expected} unique article anchors, got {len(ids)} anchors and {len(set(ids))} IDs")
    if args.article:
        if not set(args.article) <= set(ids):
            parser.error("--article requires IDs present in the frozen index")
        ids = [number for number in ids if number in args.article]
    failures = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
        jobs = {
            executor.submit(capture, args.snapshot / "pages" / f"{number}.html",
                            f"{INDEX_URL}/{number}", pacer, article=True): number
            for number in ids
        }
        for job in concurrent.futures.as_completed(jobs):
            number = jobs[job]
            try:
                job.result()
            except (OSError, ValueError) as exc:
                failures.append((number, str(exc)))
    for number, error in sorted(failures):
        print(f"{number}: {error}", flush=True)
    print(f"Article captures verified or saved: {len(ids) - len(failures)}/{len(ids)}", flush=True)
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())
