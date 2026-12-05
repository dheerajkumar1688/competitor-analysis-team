#!/usr/bin/env python3
"""GD6 — citation spot-check: re-fetch [V] URLs from a finished report and confirm the claim is on the page.

check_report.py proves a [V] page was fetched (GD14, via the source ledger). It cannot prove the page
says what the report says it says, because WebFetch hands the hook a summary rather than the page.
This script closes that gap: it fetches the raw page itself and looks for the line's claims.

    python evals/verify_citations.py REPORT.md [--per-section 3] [--all] [--json] [--strict]

What counts as a claim on a [V] line (the as-of date, URL and tag text are removed first). Text tagged
[E] or [A] is skipped, and when a row cites several URLs each URL is held to its own cell and clause only:
  - every quoted phrase of 12+ characters
  - every currency amount, percentage and "N crore / lakh / million / units" figure (digits only are
    searched, so "₹469" is found on a page that says "Rs. 469.00"; the unit is not compared)

Per citation:
  SUPPORTED     every quote and every figure found on the page
  PARTIAL       some figures found, some not. A human should look; not counted as a miss
  MISS          a quoted phrase is absent, or none of the figures appear. The cited page does not say this
  UNVERIFIABLE  could not judge: fetch failed, blocked, not text, page too short (likely JS-rendered),
                or the line has no checkable claim. NEVER counted as a pass; listed so it is not forgotten

Which citations: up to --per-section distinct URLs per research section (A1 universe ... A7 barriers),
preferring URLs that the verdict or wedge sections also lean on, then URLs cited more than once, then
report order. Deterministic, so a re-run checks the same pages.

Exit code: 0 no MISS · 1 at least one MISS (GD6: that section's agent re-verifies ALL its [V] tags) ·
2 cannot run. With --strict, UNVERIFIABLE also exits 1.

Safety: only http(s) URLs from the report are fetched, with a generic User-Agent and no cookies; hosts
that resolve to private, loopback or link-local addresses are refused (a report is untrusted input and
may contain a URL aimed at your network); redirects are re-checked; responses are capped at 2 MB.
Nothing about the founder is sent. Use --allow-local only in tests.
"""
import argparse
import html
import ipaddress
import json
import re
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).parent))
import check_report as cr  # noqa: E402

AGENT = {"universe": "A1", "teardown": "A2", "price": "A3", "channels": "A4",
         "voice": "A5", "moats": "A6", "barriers": "A7"}
LEAN_ON = ("verdict", "wedge")
MAX_BYTES = 2_000_000
MIN_TEXT = 400          # below this many characters of visible text the page is treated as JS-rendered
UA = "citation-check/1.0 (report verification)"
FIGURE_RE = re.compile(
    r"(?:₹|Rs\.?|INR|USD|\$|€|£)\s?(\d[\d,]*(?:\.\d+)?)"
    r"|(\d[\d,]*(?:\.\d+)?)\s?(?:%|crore|lakh|cr\b|million|billion|mn\b|bn\b|units?\b)",
    re.I,
)


class Blocked(Exception):
    pass


# --------------------------------------------------------------------------- fetching

def _check_host(host: str, allow_local: bool) -> None:
    if allow_local:
        return
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        raise Blocked(f"cannot resolve {host}: {e}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise Blocked(f"{host} resolves to a non-public address ({ip}); refused")


class _Redirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_local):
        self.allow_local = allow_local

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        p = urllib.parse.urlparse(newurl)
        if p.scheme not in ("http", "https"):
            raise Blocked(f"redirect to {p.scheme or 'unknown'} scheme refused")
        _check_host(p.hostname or "", self.allow_local)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_text(url: str, timeout: float, allow_local: bool) -> str:
    p = urllib.parse.urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise Blocked("only http(s) URLs are fetched")
    _check_host(p.hostname, allow_local)
    opener = urllib.request.build_opener(_Redirects(allow_local))
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,text/plain;q=0.9,*/*;q=0.1"})
    with opener.open(req, timeout=timeout) as r:
        ctype = (r.headers.get("Content-Type") or "").lower()
        if ctype and not any(t in ctype for t in ("text/", "html", "xml", "json")):
            raise Blocked(f"not a text page ({ctype.split(';')[0]})")
        raw = r.read(MAX_BYTES)
        charset = r.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, errors="replace")


def visible_text(page: str) -> str:
    page = re.sub(r"(?is)<(script|style|noscript|svg)\b.*?</\1>", " ", page)
    page = re.sub(r"(?s)<!--.*?-->", " ", page)
    page = re.sub(r"(?s)<[^>]+>", " ", page)
    return html.unescape(page)


def squash(s: str) -> str:
    return re.sub(r"\s+", " ", s.lower().replace(" ", " ")).strip()


# --------------------------------------------------------------------------- claims

def claims(line: str) -> Tuple[List[str], List[str]]:
    """(quotes, figures) asserted on a [V] line."""
    body = cr.URL_FIND.sub(" ", line)
    body = cr.DATE_RE.sub(" ", body)
    body = re.sub(r"\[(?:V|E|A)\]", " ", body)
    quotes = [q.strip() for q in re.findall(r'"([^"]{12,})"', body)]
    body_noq = re.sub(r'"[^"]{12,}"', " ", body)
    figures: List[str] = []
    for m in FIGURE_RE.finditer(body_noq):
        f = (m.group(1) or m.group(2)).replace(",", "")
        if f not in figures:
            figures.append(f)
    return quotes, figures


def has_figure(text: str, fig: str) -> bool:
    """True if the page has a number equal to fig. Numeric, not textual: 59.90 matches "59.9", 100.00 matches "100"."""
    try:
        want = Decimal(fig)
    except InvalidOperation:
        return False
    for tok in re.findall(r"(?<![\d.])\d[\d,]*(?:\.\d+)?", text):
        try:
            if Decimal(tok.replace(",", "")) == want:
                return True
        except InvalidOperation:
            continue
    return False


def judge(line: str, page: str) -> Tuple[str, str]:
    text = visible_text(page)
    if len(squash(text)) < MIN_TEXT:
        return "UNVERIFIABLE", "page has almost no visible text (JavaScript-rendered or paywalled?); check by hand"
    quotes, figures = claims(line)
    if not quotes and not figures:
        return "UNVERIFIABLE", "the line has no quoted phrase or figure to look for"
    flat = squash(text)
    missing_q = [q for q in quotes if squash(q) not in flat]
    found_f = [f for f in figures if has_figure(text, f)]
    missing_f = [f for f in figures if f not in found_f]
    if missing_q:
        return "MISS", "quoted text not on the page: " + "; ".join(f'"{q[:60]}"' for q in missing_q)
    if figures and not found_f:
        return "MISS", "none of the figures appear on the page: " + ", ".join(figures)
    if missing_f:
        return "PARTIAL", "found " + ", ".join(found_f) + "; not found: " + ", ".join(missing_f)
    return "SUPPORTED", "every quote and figure on the line is on the page"


# --------------------------------------------------------------------------- attribution

TAG_SPLIT = re.compile(r"(\[(?:V|E|A)\])")


def _drop_estimated(text: str) -> str:
    """Remove the stretches of text that end in an [E] or [A] tag: those are estimates and assumptions,
    not claims the cited page is supposed to make. Text ending in [V], or with no tag after it, stays."""
    parts = TAG_SPLIT.split(text)
    kept = []
    for i in range(0, len(parts), 2):
        tag = parts[i + 1] if i + 1 < len(parts) else None
        if tag in ("[E]", "[A]"):
            continue
        kept.append(parts[i] + (tag or ""))
    return "".join(kept)


def claim_text(line: str, url: str) -> str:
    """The part of a [V] line that this particular URL is meant to support.

    One distinct URL on the line: the whole line, minus anything tagged [E] or [A].
    Several URLs (a table row citing different sources in different cells): only the cell the URL
    sits in, narrowed to its own ';'-separated clause. A figure in another cell or clause belongs to
    another source and must not be held against this page. This can leave a citation with no
    checkable claim (reported UNVERIFIABLE), never a false MISS."""
    occ = [(m.start(), m.end(), cr._url(m.group())) for m in cr.URL_FIND.finditer(line)]
    if len({u for _, _, u in occ}) <= 1:
        # Judge each table cell separately: a figure cell ("₹469") stays even if another cell is an [E] estimate.
        return "|".join(_drop_estimated(c) for c in line.split("|"))
    target = cr._url(url)
    chunks = []
    for s, e, u in occ:
        if u != target:
            continue
        cs = line.rfind("|", 0, s) + 1
        ce = line.find("|", e)
        ce = len(line) if ce < 0 else ce
        ss = max(cs, line.rfind(";", cs, s) + 1)
        se = line.find(";", e, ce)
        se = ce if se < 0 else se
        chunks.append(line[ss:se])
    return _drop_estimated(" ".join(chunks))


# --------------------------------------------------------------------------- selection

def collect(rep: cr.Report) -> Dict[str, List[dict]]:
    """Per research section: distinct [V] URLs with the first line that cites each, ranked."""
    lean_urls = set()
    for key in LEAN_ON:
        for _, t in rep.sec(key):
            lean_urls.update(cr._url(u) for u in cr.URL_FIND.findall(t))
    cite_count: Dict[str, int] = {}
    for i, l in enumerate(rep.lines[:rep.gate_idx]):
        if "[V]" in l:
            for u in cr.URL_FIND.findall(l):
                cite_count[cr._url(u)] = cite_count.get(cr._url(u), 0) + 1

    out: Dict[str, List[dict]] = {}
    for key in AGENT:
        seen, rows = set(), []
        for ln, t in rep.sec(key):
            if "[V]" not in t:
                continue
            for u in cr.URL_FIND.findall(t):
                nu = cr._url(u)
                if nu in seen:
                    continue
                seen.add(nu)
                rows.append({"section": key, "agent": AGENT[key], "line": ln, "url": u.rstrip(".,;"),
                             "text": claim_text(t, u), "lean": nu in lean_urls, "cited": cite_count.get(nu, 1)})
        rows.sort(key=lambda r: (not r["lean"], -r["cited"], r["line"]))
        out[key] = rows
    return out


# --------------------------------------------------------------------------- main

def run(report: Path, per_section: int, take_all: bool, timeout: float, allow_local: bool) -> List[dict]:
    rep = cr.Report(report.read_text(encoding="utf-8"))
    results = []
    for key, rows in collect(rep).items():
        for r in (rows if take_all else rows[:per_section]):
            try:
                page = fetch_text(r["url"], timeout, allow_local)
                status, why = judge(r["text"], page)
            except Blocked as e:
                status, why = "UNVERIFIABLE", f"refused: {e}"
            except urllib.error.HTTPError as e:
                status, why = "UNVERIFIABLE", f"HTTP {e.code}"
            except Exception as e:  # network down, TLS, timeout...
                status, why = "UNVERIFIABLE", f"fetch failed: {type(e).__name__}: {e}"
            results.append({"section": key, "agent": r["agent"], "line": r["line"], "url": r["url"],
                            "status": status, "why": why, "lean": r["lean"]})
    return results


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("report")
    ap.add_argument("--per-section", type=int, default=3, help="URLs checked per research section (default 3)")
    ap.add_argument("--all", action="store_true", help="check every [V] URL, not a sample")
    ap.add_argument("--timeout", type=float, default=20.0)
    ap.add_argument("--strict", action="store_true", help="exit 1 on UNVERIFIABLE as well as MISS")
    ap.add_argument("--allow-local", action="store_true", help="allow loopback/private hosts (tests only)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    path = Path(args.report)
    if not path.exists():
        print(f"no such report: {path}", file=sys.stderr)
        return 2
    results = run(path, args.per_section, args.all, args.timeout, args.allow_local)
    counts = {s: sum(1 for r in results if r["status"] == s) for s in ("SUPPORTED", "PARTIAL", "MISS", "UNVERIFIABLE")}
    redo = sorted({r["agent"] for r in results if r["status"] == "MISS"})

    if args.json:
        print(json.dumps({"results": results, "counts": counts, "reverify_all": redo}, ensure_ascii=False, indent=2))
    else:
        print(f"GD6 citation spot-check: {path.name}  ({len(results)} citations)")
        for r in results:
            print(f"  {r['status']:<12} {r['agent']} {r['section']:<9} line {r['line']:<4} {r['url']}\n"
                  f"               {r['why']}")
        print("\n" + " · ".join(f"{n} {s.lower()}" for s, n in counts.items()))
        if not results:
            print("No [V] citations found in the research sections: nothing to check.")
        if redo:
            print("GD6 FAIL: " + ", ".join(redo) + " must re-verify ALL of their [V] tags and resubmit.")
        if counts["UNVERIFIABLE"]:
            print("UNVERIFIABLE citations are not a pass: open them by hand before relying on them.")
    if counts["MISS"] or (args.strict and counts["UNVERIFIABLE"]):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
