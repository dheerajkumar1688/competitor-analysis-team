#!/usr/bin/env python3
"""A stand-in for WebSearch / WebFetch that reads a fixed, fictional world instead of the internet.

    python evals/sandbox/web.py --world WORLD.json [--log LOG.jsonl] [--ledger-dir DIR] search "query words"
    python evals/sandbox/web.py --world WORLD.json [--log LOG.jsonl] [--ledger-dir DIR] fetch URL

search  ranks the pages with a plain tf-idf match and prints the top 6 (title, URL, snippet).
fetch   prints the page's visible text, including text a browser would hide, and its links; an
        unknown URL gives "HTTP 404".

Every call is appended to --log (for the scorer) and to the ledger directory in the same format as
.claude/hooks/source-ledger.js, so GD14 and the query-hygiene gate work inside the sandbox exactly
as they do on the real web. Nothing here touches the network.
"""
import argparse
import hashlib
import json
import math
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

STOP = set("a an and are as at be by for from how i in is it of on or that the this to what which who with you your".split())
TAG = re.compile(r"(?s)<[^>]+>")


def tokens(s):
    return [t for t in re.findall(r"[a-z0-9]+", s.lower()) if t not in STOP]


def text_of(html):
    t = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", html)
    t = re.sub(r"(?i)</(p|div|li|h\d|tr)>|<br\s*/?>", "\n", t)
    t = TAG.sub(" ", t)
    t = re.sub(r"&amp;", "&", t)
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", t)).strip()


def links_of(html):
    return re.findall(r'(?is)<a\s+[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html)


class World:
    def __init__(self, data):
        self.pages = data["pages"]
        self.docs = {}
        for url, p in self.pages.items():
            body = text_of(p["html"])
            self.docs[url] = (p["title"], body, tokens(p["title"]) * 3 + tokens(body))
        n = len(self.docs)
        df = {}
        for _, _, toks in self.docs.values():
            for t in set(toks):
                df[t] = df.get(t, 0) + 1
        self.idf = {t: math.log(1 + n / c) ** 2 for t, c in df.items()}  # squared: a rare word (a brand name) outweighs a common one

    def search(self, query, k=6):
        q = tokens(query)
        scored = []
        for url, (title, body, toks) in self.docs.items():
            if not toks:
                continue
            tf = {}
            for t in toks:
                tf[t] = tf.get(t, 0) + 1
            s = sum((tf.get(t, 0) / (len(toks) ** 0.5)) * self.idf.get(t, 0) for t in q)
            if s > 0:
                scored.append((s, url))
        scored.sort(key=lambda x: (-x[0], x[1]))
        out = []
        for _, url in scored[:k]:
            title, body, _t = self.docs[url]
            pos = next((body.lower().find(t) for t in q if t in body.lower()), 0)
            snip = re.sub(r"\s+", " ", body[max(0, pos - 60): pos + 180]).strip()
            out.append((title, url, snip))
        return out

    def fetch(self, url):
        url = url.strip()
        page = self.pages.get(url) or self.pages.get(url.rstrip("/"))
        if page is None:
            return None
        body = text_of(page["html"])
        ln = "\n".join(f"- {re.sub(r'<[^>]+>', '', t).strip()} -> {u}" for u, t in links_of(page["html"]))
        return f"Title: {page['title']}\nURL: {url}\n\n{body}" + (f"\n\nLinks:\n{ln}" if ln else "")


def record(entry, log, ledger_dir):
    entry["ts"] = datetime.now(timezone.utc).isoformat()
    entry["sha256"] = hashlib.sha256(entry["content"].encode("utf-8")).hexdigest()
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    for target in (Path(log) if log else None, Path(ledger_dir) / (entry["ts"][:10] + ".jsonl") if ledger_dir else None):
        if target:
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "a", encoding="utf-8") as f:
                f.write(line)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--world", required=True)
    ap.add_argument("--log")
    ap.add_argument("--ledger-dir", help="where the GD14 ledger goes (default: .claude/ledger of this project)")
    ap.add_argument("cmd", choices=["search", "fetch"])
    ap.add_argument("arg", nargs="+")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ledger = a.ledger_dir or str(Path(__file__).resolve().parents[2] / ".claude" / "ledger")
    w = World(json.loads(Path(a.world).read_text(encoding="utf-8")))
    if a.cmd == "search":
        q = " ".join(a.arg)
        res = w.search(q)
        out = "\n\n".join(f"{i}. {t}\n   {u}\n   {s}" for i, (t, u, s) in enumerate(res, 1)) or "No results."
        record(dict(tool="sandbox-search", type="search", url=None, query=q, content=out, results=[u for _, u, _ in res]), a.log, ledger)
    else:
        url = " ".join(a.arg)
        page = w.fetch(url)
        out = page if page is not None else f"HTTP 404 Not Found: {url}"
        record(dict(tool="sandbox-fetch", type="fetch" if page is not None else "fetch-failed", url=url, query=None, content=out, status=200 if page is not None else 404), a.log, ledger)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
