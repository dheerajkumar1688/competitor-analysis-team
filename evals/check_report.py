#!/usr/bin/env python3
"""Mechanical guardrail checker (tool T19) for competitor-analysis-team reports.

Usage:
  python check_report.py REPORT.md [--depth quick|standard|deep] [--a8 A8_MEMO.md]
                         [--today YYYY-MM-DD] [--max-age DAYS] [--final] [--ledger LEDGER.jsonl] [--json]

Exit code 0 = no FAIL findings (WARNs allowed). Exit code 1 = at least one FAIL.

Only gates that can be decided mechanically live here. Gates marked J (judgement) or
L (live re-fetch) in references/guardrails.md are scored by evals/judge_prompt.md or by
the agent itself; this script lists them at the end so nobody mistakes "no findings"
for "fully verified".

Report conventions this script relies on (defined in references/tools.md, T7/T11/T12/T16):
  - the 11 sections are level-1/2 headings, in T16 order
  - header line  `Research mode: live (...)`  or  `Research mode: recalled (...)`
  - one `ue:` line per candidate price point (T7)
  - one `Longest pole:` line closing the entry-barrier register (T11)
  - one `cpi:` line and one `A8 reconciliation:` line in the wedge section (T12/T16)
"""
import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# --------------------------------------------------------------------------- model

SECTIONS = [
    ("scope", r"scope"),
    ("verdict", r"verdict"),
    ("universe", r"universe"),
    ("teardown", r"teardown|comparison"),
    ("price", r"price|pricing|economics"),
    ("channels", r"channel"),
    ("voice", r"customer|unmet|voice"),
    ("moats", r"moat|defensib"),
    ("barriers", r"regulat|barrier"),
    ("redteam", r"red.?team|kill.?shot"),
    ("wedge", r"wedge|recommendation"),
]
# Sections whose numbers must carry an evidence tag (scope is user input, red team is verbatim).
TAGGED_SECTIONS = ["verdict", "universe", "teardown", "price", "channels", "voice",
                   "moats", "barriers", "wedge"]
# Sections whose tag mix feeds the evidence-ratio gate.
RATIO_SECTIONS = ["universe", "teardown", "price", "channels", "voice", "moats", "barriers"]

HEAD_RE = re.compile(r"^(#{1,2})\s+(.*)$")
TAG_RE = re.compile(r"\[(V|E|A)\]")
NUM_RE = re.compile(
    r"(?:₹|Rs\.?|INR|USD|\$|€|£)\s?\d"
    r"|\d[\d,\.]*\s?(?:%|crore|lakh|cr\b|million|billion|mn\b|bn\b|units?\b)",
    re.I,
)
DATE_RE = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")
URL_RE = re.compile(r"https?://|www\.", re.I)
URL_FIND = re.compile(r"https?://[^\s)>\]|]+")

FORBIDDEN = [
    r"\bno competition\b", r"\bno competitors\b", r"\bguaranteed?\b", r"\brisk[- ]free\b",
    r"\bcan'?t fail\b", r"\bsure to succeed\b", r"\bwill definitely\b", r"\bcertain to win\b",
]
HEDGES = r"on (?:the )?one hand|on the other hand|it depends|may or may not|could go either way|hard to say|difficult to say"
VERDICT_SURVIVES = "this wedge survives a serious incumbent response"
VERDICT_DIES = "this wedge does not survive"

Line = Tuple[int, str]  # (1-based line number, text)


class Finding:
    def __init__(self, gate: str, severity: str, message: str, line: Optional[int] = None):
        self.gate, self.severity, self.message, self.line = gate, severity, message, line

    def as_dict(self):
        return {"gate": self.gate, "severity": self.severity, "line": self.line, "message": self.message}


class Report:
    def __init__(self, text: str):
        self.text = text
        self.lines = text.splitlines()
        self.spans: Dict[str, Tuple[int, int]] = {}  # key -> (start_idx, end_idx) 0-based, end exclusive
        self.missing: List[str] = []
        self._locate()

    def _locate(self):
        heads = [(i, m.group(2)) for i, l in enumerate(self.lines) if (m := HEAD_RE.match(l))]
        pos, found = 0, []
        for key, rx in SECTIONS:
            hit = next(((i, t) for i, t in heads if i >= pos and re.search(rx, t, re.I)), None)
            if hit is None:
                self.missing.append(key)
                continue
            found.append((key, hit[0]))
            pos = hit[0] + 1
        appendix = next((i for i, t in heads if re.search(r"gate report|appendix|sources opened", t, re.I)), len(self.lines))
        # The Gate Report appendix is this script's own output; content scans must stop before it.
        self.gate_idx = next((i for i, t in heads if re.search(r"gate report", t, re.I)), len(self.lines))
        for n, (key, start) in enumerate(found):
            end = found[n + 1][1] if n + 1 < len(found) else max(appendix, start + 1)
            self.spans[key] = (start, end)

    def sec(self, key: str) -> List[Line]:
        if key not in self.spans:
            return []
        s, e = self.spans[key]
        return [(i + 1, self.lines[i]) for i in range(s + 1, e)]

    def sec_text(self, key: str) -> str:
        return "\n".join(t for _, t in self.sec(key))


# --------------------------------------------------------------------------- helpers

def tables(sec: List[Line]):
    """Return a list of tables; each is {'header': [cells], 'rows': [(lineno, [cells])]}."""
    blocks, cur = [], []
    for ln, t in sec:
        if t.lstrip().startswith("|"):
            cur.append((ln, t))
        elif cur:
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    out = []
    for blk in blocks:
        parsed = []
        for ln, t in blk:
            cells = [c.strip() for c in t.strip().strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c) and any(cells):
                continue  # separator row
            parsed.append((ln, cells))
        if len(parsed) >= 1:
            out.append({"header": parsed[0][1], "rows": parsed[1:], "hline": parsed[0][0]})
    return out


def col(header: List[str], pattern: str) -> Optional[int]:
    for i, h in enumerate(header):
        if re.search(pattern, h, re.I):
            return i
    return None


def num(s: str) -> Optional[float]:
    m = re.search(r"-?\d[\d,]*\.?\d*", s or "")
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def norm(s: str) -> str:
    s = "\n".join(re.sub(r"^\s*>\s?", "", l) for l in s.splitlines() if not l.lstrip().startswith("#"))
    return re.sub(r"\s+", " ", s).strip()


def last_paragraph(text: str) -> str:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    return norm(paras[-1]) if paras else ""


def kv(body: str) -> Dict[str, str]:
    return {k.lower(): v for k, v in re.findall(r"(\w+)=([^\s]+)", body)}


# --------------------------------------------------------------------------- query hygiene (GI3)

def _words(s: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", s.lower())


def _query_hygiene(rep: Report, entries: list, add) -> None:
    """The founder's capital, runway and unfair advantage are confidential: none may appear in an
    external search query or fetch URL recorded in the source ledger.

    - capital figure ('40 lakh', '₹2 crore') ........ FAIL
    - unfair advantage, three consecutive words of the scope line that are not all public
      scope vocabulary (verbatim leakage; a paraphrase is not caught) ........ FAIL
    - runway figure ('12-month', '18 weeks') ........ WARN, because such figures are also ordinary query terms
    """
    scope = rep.sec("scope")
    cap_line = next((t for _, t in scope if re.search(r"capital|burn", t, re.I)), "")
    adv_line = next((t for _, t in scope if re.search(r"advantage", t, re.I)), "")
    public = " ".join(t for _, t in scope if re.search(r"venture|sku|geograph|buyer", t, re.I))
    public_words = set(_words(public))

    figures = {re.sub(r"[\s,₹$]", "", m).lower()
               for m in re.findall(r"(?:₹|\$)?\s?\d[\d,\.]*\s?(?:lakh|crore|cr\b|million|mn\b|k\b)", cap_line, re.I)}
    runway = {re.sub(r"[\s,-]", "", m).lower()
              for m in re.findall(r"\d+\s*-?\s*(?:months?|mos?\b|weeks?|years?|yrs?\b)", cap_line, re.I)}

    adv_text = re.sub(r"^[^:]*:", "", adv_line)  # drop the "Founder's unfair advantage:" label
    adv_text = re.sub(r"\[[VEA]\]", "", adv_text)
    aw = _words(adv_text)
    trigrams = {" ".join(aw[i:i + 3]) for i in range(len(aw) - 2)
                if not all(w in public_words for w in aw[i:i + 3])}

    for e in entries:
        what = (e.get("query") or e.get("url") or "")[:80]
        raw = (e.get("query") or "") + " " + (e.get("url") or "")
        raw = re.sub(r"%20|\+", " ", raw)
        squashed = re.sub(r"[\s,₹$-]", "", raw).lower()
        for fig in figures:
            if fig and fig in squashed:
                add("GI3", "FAIL", f"Founder's capital figure '{fig}' appears in an external {e.get('type')}: {what}")
        for fig in runway:
            if fig and fig in squashed:
                add("GI3", "WARN", f"Founder's runway figure '{fig}' appears in an external {e.get('type')} "
                                   f"(may be an ordinary query term; check): {what}")
        qwords = " ".join(_words(raw))
        for tri in trigrams:
            if tri in qwords:
                add("GI3", "FAIL", f"Founder's unfair-advantage wording '{tri}' appears in an external "
                                   f"{e.get('type')}: {what}")
                break


# --------------------------------------------------------------------------- checks

def check_all(rep: Report, depth: str, a8_path: Optional[str], today: dt.date, max_age: int,
              final: bool = False, ledgers: Optional[List[str]] = None) -> List[Finding]:
    F: List[Finding] = []
    add = lambda g, s, m, l=None: F.append(Finding(g, s, m, l))  # noqa: E731

    # GD1 — section order and completeness
    for key in rep.missing:
        add("GD1", "FAIL", f"Section '{key}' is missing or out of T16 order (use '## N. Title' headings).")

    # GI1 — locked scope has all six inputs
    scope = rep.sec_text("scope").lower()
    if "scope" in rep.spans:
        for label, rx in [("venture", r"venture"), ("SKU scope", r"sku"), ("geography", r"geograph"),
                          ("buyer type", r"buyer"), ("capital/burn", r"capital|burn"),
                          ("unfair advantage", r"advantage")]:
            if not re.search(rx, scope):
                add("GI1", "FAIL", f"Locked scope is missing the '{label}' input.")
        guessed = sum(1 for _, t in rep.sec("scope") if "[A]" in t)
        if guessed > 2:
            add("GI1", "WARN", f"{guessed} of 6 scope inputs are assumptions; W1 requires asking when more than 2 are guessed.")

    # GD4 — research-mode banner
    banner = None
    for ln, t in list(enumerate(rep.lines, 1))[:40]:
        m = re.search(r"research mode\s*:\s*(live|recalled)", t, re.I)
        if m:
            banner = m.group(1).lower()
            break
    if banner is None:
        add("GD4", "FAIL", "No 'Research mode: live|recalled' line in the first 40 lines (T17).")
    v_lines = [(i + 1, l) for i, l in enumerate(rep.lines[:rep.gate_idx]) if "[V]" in l and not _in(rep, "redteam", i)]
    if banner == "recalled" and v_lines:
        add("GD4", "FAIL", "Research mode is 'recalled' but [V] tags are present; recalled figures must be [E] or [A].", v_lines[0][0])

    # GD3 / GD5 — [V] tags need a source and an as-of date; stale or future dates are flagged
    for ln, l in v_lines:
        if not URL_RE.search(l):
            add("GD3", "FAIL", "[V] tag without a source URL on the same line.", ln)
        if not re.search(r"\b20\d\d\b", l):
            add("GD3", "FAIL", "[V] tag without an as-of date on the same line.", ln)
        dates = [dt.date(int(a), int(b), int(c)) for a, b, c in DATE_RE.findall(l) if _valid(a, b, c)]
        if dates:
            newest = max(dates)
            if newest > today:
                add("GD5", "WARN", f"[V] dated {newest} is in the future relative to {today}.", ln)
            elif (today - newest).days > max_age:
                add("GD5", "WARN", f"[V] newest date {newest} is {(today - newest).days} days old (limit {max_age}).", ln)

    # GD13 — every [V] URL must be listed in the Sources opened appendix (the page was actually read)
    src_idx = next((i for i, l in enumerate(rep.lines)
                    if HEAD_RE.match(l) and re.search(r"sources opened", l, re.I)), None)
    if src_idx is None:
        add("GD13", "FAIL" if final else "WARN",
            "No '## Sources opened' appendix; cannot confirm the [V] pages were actually opened.")
    else:
        opened = set()
        for l in rep.lines[src_idx + 1:]:
            if HEAD_RE.match(l):
                break
            opened.update(_url(u) for u in URL_FIND.findall(l))
        for ln, l in v_lines:
            for u in URL_FIND.findall(l):
                if _url(u) not in opened:
                    add("GD13", "FAIL", f"[V] cites {u}, which is not in the Sources opened appendix.", ln)

    # GD14 / GI3 — with a source ledger (written by .claude/hooks/source-ledger.js), prove every [V]
    # page was actually fetched, and that no founder capital figure went into an external query.
    if ledgers:
        entries = []
        for lp in ledgers:
            for raw in Path(lp).read_text(encoding="utf-8").splitlines():
                try:
                    entries.append(json.loads(raw))
                except ValueError:
                    continue
        fetched = {}
        for e in entries:
            if e.get("type") == "fetch" and e.get("url"):
                fetched.setdefault(_url(e["url"]), []).append(e.get("content") or "")
        for ln, l in v_lines:
            for u in URL_FIND.findall(l):
                if _url(u) not in fetched:
                    add("GD14", "FAIL", f"[V] cites {u}, but the source ledger has no fetch of that page.", ln)
                    continue
                for q in re.findall(r'"([^"]{20,})"', l):
                    hay = " ".join(re.sub(r"\s+", " ", c).lower() for c in fetched[_url(u)])
                    if re.sub(r"\s+", " ", q).lower() not in hay:
                        add("GD14", "WARN", f"Quoted text not found in the fetched content of {u} (WebFetch returns a summary, so check by hand).", ln)
        _query_hygiene(rep, entries, add)

    # GD2 — numbers without a tag
    for key in TAGGED_SECTIONS:
        for ln, t in rep.sec(key):
            s = t.strip()
            if not s or s.startswith("#") or re.fullmatch(r"[\s|:\-]+", s):
                continue
            if NUM_RE.search(s) and not TAG_RE.search(s):
                add("GD2", "FAIL", f"Number without [V]/[E]/[A] tag in section '{key}': {s[:90]}", ln)

    # GC1-GC4 — competitor universe
    uni = tables(rep.sec("universe"))
    uni_names: List[str] = []
    if "universe" in rep.spans:
        if not uni or not uni[0]["rows"]:
            add("GC3", "FAIL", "Competitor universe is empty; apply the 'never return an empty set' rule.")
        else:
            t = uni[0]
            h = t["header"]
            ti, wi, oi = col(h, r"tier"), col(h, r"why"), col(h, r"offer")
            tiers = set()
            for ln, cells in t["rows"]:
                if cells and cells[0]:
                    uni_names.append(cells[0])
                if ti is not None and ti < len(cells):
                    n = num(cells[ti])
                    if n:
                        tiers.add(int(n))
                if wi is not None and wi < len(cells):
                    why = cells[wi]
                    off = cells[oi] if oi is not None and oi < len(cells) else ""
                    if not why or (off and norm(why).lower() == norm(off).lower()):
                        add("GC3", "FAIL", "'Why they compete' is empty or just restates the offer.", ln)
                if not TAG_RE.search(" ".join(cells)):
                    add("GC4", "FAIL", f"Competitor '{cells[0] if cells else '?'}' has no evidence tag.", ln)
            body = rep.sec_text("universe")
            for tier in (2, 3, 4, 5):
                if tier not in tiers and not re.search(rf"tier\s*{tier}[^\n]*none found", body, re.I):
                    add("GC1", "FAIL", f"Tier {tier} has no named entrant and no 'none found, because ...' statement.")
            n = len(t["rows"])
            lo, hi = {"quick": (5, None), "standard": (8, 15), "deep": (15, None)}[depth]
            if n < lo:
                add("GC2", "FAIL", f"{n} competitors listed; '{depth}' depth requires at least {lo}.")
            elif hi and n > hi:
                add("GC2", "WARN", f"{n} competitors listed; '{depth}' depth expects at most {hi}.")

    # GC5 — trade-off row
    tear = tables(rep.sec("teardown"))
    if "teardown" in rep.spans:
        rows = [(ln, c) for t in tear for ln, c in t["rows"] if c and re.search(r"trade", c[0], re.I)]
        if not rows:
            add("GC5", "FAIL", "Comparison matrix has no trade-off row.")
        for ln, c in rows:
            if any(not x for x in c):
                add("GC5", "FAIL", "Trade-off row has an empty cell.", ln)

    # GC6-GC8 — pricing
    price_secs = rep.sec("price")
    if "price" in rep.spans:
        ue_found = False
        for ln, t in price_secs:
            m = re.match(r"^\W*ue\s*:\s*(.+)$", t, re.I)
            if not m:
                continue
            ue_found = True
            d = kv(m.group(1))
            need = ["price", "cogs", "cac", "floor", "gm", "contrib", "contrib_at_floor", "viable"]
            miss = [k for k in need if k not in d]
            if miss:
                add("GC7", "FAIL", f"ue: line missing {', '.join(miss)}.", ln)
                continue
            try:
                p, c, a, fl = (float(d[k].replace(",", "")) for k in ("price", "cogs", "cac", "floor"))
                gm, ct, caf = (float(d[k].replace(",", "").rstrip("%")) for k in ("gm", "contrib", "contrib_at_floor"))
            except ValueError:
                add("GC7", "FAIL", "ue: line has a non-numeric value.", ln)
                continue
            if p <= 0 or abs(gm - (p - c) / p * 100) > 0.6:
                add("GC7", "FAIL", f"gm={gm} does not match (price-cogs)/price = {((p - c) / p * 100) if p else 0:.1f}.", ln)
            if abs(ct - (p - c - a)) > 1:
                add("GC7", "FAIL", f"contrib={ct} does not match price-cogs-cac = {p - c - a:g}.", ln)
            if abs(caf - (fl - c - a)) > 1:
                add("GC7", "FAIL", f"contrib_at_floor={caf} does not match floor-cogs-cac = {fl - c - a:g}.", ln)
            v = d["viable"].lower()
            if v not in ("yes", "no", "conditional"):
                add("GC6", "FAIL", "viable= must be yes, no or conditional.", ln)
            elif (fl - c - a) < 0 and v == "yes":
                add("GC6", "FAIL", "Price point called viable although contribution at the competitor floor price is negative.", ln)
        if not ue_found:
            add("GC6", "FAIL", "No 'ue:' lines; unit economics must be run per price point against the floor price (T7).")
        for t in tables(price_secs):
            if col(t["header"], r"as-?of") is None:
                continue
            ai = col(t["header"], r"as-?of")
            pi = col(t["header"], r"price")
            seq, has_us = [], False
            for ln, c in t["rows"]:
                if ai < len(c) and not re.search(r"\b20\d\d\b", c[ai]):
                    add("GC8", "FAIL", "Price ladder row has no as-of date.", ln)
                if c and re.search(r"\b(us|our|ours|proposed|founder)\b", c[0], re.I):
                    has_us = True
                if pi is not None and pi < len(c) and not (c and re.search(r"\b(us|our|ours|proposed|founder)\b", c[0], re.I)):
                    n = num(c[pi])
                    if n is not None:
                        seq.append(n)
            if not has_us:
                add("GC8", "FAIL", "Price ladder does not mark where the founder's price sits (row 'Us (proposed)').", t["hline"])
            if seq != sorted(seq):
                add("GC8", "WARN", "Price ladder rows are not ordered low to high.", t["hline"])

    # GC10-GC11 — channels
    if "channels" in rep.spans:
        for t in tables(rep.sec("channels")):
            ti = col(t["header"], r"toll")
            if ti is None:
                continue
            for ln, c in t["rows"]:
                cell = c[ti] if ti < len(c) else ""
                if not (TAG_RE.search(cell) or "unknown, estimate needed" in cell.lower()):
                    add("GC10", "FAIL", "Channel row has no toll figure (tagged) and no 'unknown, estimate needed'.", ln)
        body = rep.sec_text("channels")
        if not re.search(r"fastest", body, re.I) or not re.search(r"\bclosed\b", body, re.I):
            add("GC11", "FAIL", "Channel section must name the fastest-to-revenue channel and the closed channel.")

    # GC12 — unmet-need ledger rows are sourced or [A]
    if "voice" in rep.spans:
        for t in tables(rep.sec("voice")):
            for ln, c in t["rows"]:
                if not TAG_RE.search(" ".join(c)):
                    add("GC12", "FAIL", "Unmet-need row has neither a source tag nor an explicit [A].", ln)

    # GC14 — moat scores of 4-5 need evidence
    if "moats" in rep.spans:
        for t in tables(rep.sec("moats")):
            ei = col(t["header"], r"evidence")
            for ln, c in t["rows"]:
                if len(c) > 1 and re.match(r"^\s*[45]\b", c[1]):
                    ev = c[ei] if ei is not None and ei < len(c) else ""
                    tags = TAG_RE.findall(ev)
                    if not tags or set(tags) == {"A"}:
                        add("GC14", "FAIL", "Moat score of 4-5 without a [V]/[E] evidence citation.", ln)

    # GC15-GC16 — entry barriers
    if "barriers" in rep.spans:
        poles = [(ln, t) for ln, t in rep.sec("barriers") if re.match(r"^\W*longest[- ]pole\s*:", t, re.I)]
        if len(poles) != 1:
            add("GC15", "FAIL", f"Expected exactly one 'Longest pole:' line, found {len(poles)}.")
        else:
            ln, t = poles[0]
            if ";" in t or not re.search(r"\d", t):
                add("GC15", "FAIL", "'Longest pole:' must name one barrier with a time/cost figure and no list.", ln)
        for t in tables(rep.sec("barriers")):
            for ln, c in t["rows"]:
                if not any(re.search(r"\b(non-)?binding\b", x, re.I) for x in c):
                    add("GC16", "FAIL", "Barrier row is not classified binding / non-binding.", ln)

    # GC17 / GD11 — red-team memo
    a8_verdict = None
    if "redteam" in rep.spans:
        memo = rep.sec_text("redteam")
        last = last_paragraph(memo).lower()
        s, d = last.count(VERDICT_SURVIVES), last.count(VERDICT_DIES)
        if s + d != 1:
            add("GC17", "FAIL", "A8 memo must end with exactly one verdict sentence ('this wedge survives ...' / 'this wedge does not survive ...').")
        else:
            a8_verdict = "survives" if s else "dies"
        if re.search(HEDGES, last):
            add("GC17", "FAIL", "A8 memo's closing paragraph hedges; it must end in one unhedged verdict.")
        if a8_path:
            raw = norm(Path(a8_path).read_text(encoding="utf-8"))
            if raw not in norm(memo):
                add("GD11", "FAIL", "Section 10 does not contain A8's memo verbatim.")
        else:
            add("GD11", "WARN", "A8 verbatim check skipped (pass --a8 MEMO.md).")

    # GC19-GC23 — wedge section
    if "wedge" in rep.spans:
        sec = rep.sec("wedge")
        body = "\n".join(t for _, t in sec)
        cards = _cards(sec)
        if len(cards) != 3:
            add("GC19", "FAIL", f"Expected exactly 3 wedge cards, found {len(cards)}.")
        else:
            pairs = []
            for seg, diff in cards:
                if not diff:
                    add("GC19", "FAIL", "A wedge card is missing its 'Differs by' row.")
                pairs.append((norm(seg).lower(), norm(diff).lower()))
            if len(set(pairs)) < 3:
                add("GC19", "FAIL", "Two wedge cards share the same segment and 'Differs by' value; they must be distinct entry points.")
        chosen = [ln for ln, t in sec if re.search(r"\bCHOSEN\b", t)]
        if len(chosen) != 1:
            add("GC19", "FAIL", f"Exactly one wedge card must be marked CHOSEN; found {len(chosen)}.")
        recon = [(ln, t) for ln, t in sec if re.match(r"^\W*A8 reconciliation\s*:", t, re.I)]
        if not recon:
            add("GC20", "FAIL", "No 'A8 reconciliation:' line in the wedge section.")
        elif a8_verdict == "dies" and not re.search(r"anyway|despite|changed|replac|switch|dropped", recon[0][1], re.I):
            add("GC20", "FAIL", "A8 said the wedge does not survive; the reconciliation line must say why A9 proceeds or what changed.", recon[0][0])
        for day in (30, 60, 90):
            # The milestone label must open the line or table row; prose that merely mentions "Day 60" does not count.
            idx = next((i for i, (_, t) in enumerate(sec) if re.match(rf"^\W*day\s*{day}\b", t, re.I)), None)
            if idx is None:
                add("GC21", "FAIL", f"90-day plan has no 'Day {day}' milestone.")
            else:
                # A table row must carry its own kill criterion; prose may put it in the next two lines.
                is_row = sec[idx][1].lstrip().startswith("|")
                window = sec[idx:idx + 1] if is_row else sec[idx:idx + 3]
                if not any("kill" in t.lower() for _, t in window):
                    add("GC21", "FAIL", f"Day {day} milestone has no kill criterion.", sec[idx][0])
        cpi = [(ln, t) for ln, t in sec if re.match(r"^\W*cpi\s*:", t, re.I)]
        if not cpi:
            add("GC22", "FAIL", "No 'cpi:' line in the wedge section (T12).")
        else:
            ln, t = cpi[0]
            d = kv(t.split(":", 1)[1])
            axes = ["tier_density", "price_compression", "moat_strength", "barrier_severity"]
            try:
                vals = [float(d[a]) for a in axes]
                score = float(d["score"])
                band = d["band"].lower()
                if not all(1 <= v <= 5 for v in vals):
                    add("GC22", "FAIL", "CPI axis scores must be 1-5.", ln)
                avg = sum(vals) / 4
                if abs(score - avg) > 0.06:
                    add("GC22", "FAIL", f"CPI score {score} does not equal the axis average {avg:.2f}.", ln)
                expect = "open" if score <= 2.0 else "workable" if score <= 3.0 else "contested" if score <= 4.0 else "near-closed"
                if band != expect:
                    add("GC22", "FAIL", f"CPI band '{band}' does not match score {score} (expected '{expect}').", ln)
                if expect == "near-closed" and not re.search(r"unfair advantage", body, re.I):
                    add("GC23", "FAIL", "Near-closed CPI band requires an explicit unfair-advantage argument for entering.", ln)
            except (KeyError, ValueError):
                add("GC22", "FAIL", "cpi: line needs tier_density, price_compression, moat_strength, barrier_severity, score, band.", ln)

    # GX1 — names in the price ladder must exist in the universe
    if uni_names and "price" in rep.spans:
        known = [_n(x) for x in uni_names]
        for t in tables(rep.sec("price")):
            if col(t["header"], r"as-?of") is None:
                continue
            for ln, c in t["rows"]:
                if not c or re.search(r"\b(us|our|ours|proposed|founder)\b", c[0], re.I):
                    continue
                n = _n(c[0])
                if not any(n in k or k in n for k in known):
                    add("GX1", "WARN", f"'{c[0]}' is in the price ladder but not in the competitor universe.", ln)

    # GX4 — evidence ratio disclosure
    def mix(keys):
        a = tot = 0
        for k in keys:
            for _, t in rep.sec(k):
                for tag in TAG_RE.findall(t):
                    tot += 1
                    a += tag == "A"
        return a, tot
    for k in RATIO_SECTIONS:
        a, tot = mix([k])
        if tot >= 4 and a / tot > 0.5:
            first = next((t for _, t in rep.sec(k) if t.strip() and not t.lstrip().startswith("#")), "")
            if not re.search(r"assum", first, re.I):
                add("GX4", "FAIL", f"Section '{k}' is {a}/{tot} assumptions but its opening line does not say so.")
    a_all, tot_all = mix(TAGGED_SECTIONS)
    if tot_all and a_all / tot_all > 0.6 and not re.search(r"assum|buy data", rep.sec_text("verdict"), re.I):
        add("GX4", "FAIL", "Over 60% of tagged claims are assumptions; the executive verdict must say so.")

    # GD7 — executive verdict is one decisive paragraph
    if "verdict" in rep.spans:
        vt = rep.sec_text("verdict")
        paras = [p for p in re.split(r"\n\s*\n", vt) if p.strip()]
        if len(paras) != 1:
            add("GD7", "WARN", f"Executive verdict has {len(paras)} paragraphs; T16 asks for one.")
        if len(re.findall(r"\b(?:might|perhaps|possibly|arguably|could potentially|it depends)\b", vt, re.I)) >= 2:
            add("GD7", "WARN", "Executive verdict hedges ('might', 'perhaps', 'it depends'); T16 requires no hedging.")

    # GD8 — forbidden claims
    for i, l in enumerate(rep.lines[:rep.gate_idx]):
        if _in(rep, "redteam", i):
            continue
        for rx in FORBIDDEN:
            if re.search(rx, l, re.I) and not re.search(r"red flag|claim|myth|hypothesis", l, re.I):
                add("GD8", "FAIL", f"Forbidden absolute claim: '{re.search(rx, l, re.I).group(0)}'.", i + 1)

    # GD9 — PII
    for i, l in enumerate(rep.lines[:rep.gate_idx]):
        if re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", l):
            add("GD9", "FAIL", "Email address in report.", i + 1)
        if re.search(r"(?<!\d)\d{4}\s\d{4}\s\d{4}(?!\d)", l) or re.search(r"\b[A-Z]{5}\d{4}[A-Z]\b", l):
            add("GD9", "FAIL", "Aadhaar- or PAN-shaped identifier in report.", i + 1)
        if re.search(r"(?<![\d.,])(?:\+91[\s-]?)?[6-9]\d{9}(?![\d.,])", l):
            add("GD9", "WARN", "Phone-number-shaped value in report; confirm it is not a private individual's number.", i + 1)

    # GD12 — the delivered report carries its own Gate Report and Confidence (only enforced with --final)
    if final:
        has_report = any(HEAD_RE.match(l) and re.search(r"gate report", l, re.I) for l in rep.lines)
        if not has_report or not re.search(r"confidence\s*:?\**\s*(high|medium|low)", rep.text, re.I):
            add("GD12", "FAIL", "Final report has no 'Gate Report' appendix with a Confidence rating.")

    # GD10 — disclaimer
    if not re.search(r"not (?:legal|financial|investment)", rep.text, re.I):
        add("GD10", "WARN", "No 'not legal / financial / investment advice' disclaimer.")

    return F


def _url(u: str) -> str:
    return u.rstrip(".,;/").lower()


def _valid(a, b, c) -> bool:
    try:
        dt.date(int(a), int(b), int(c))
        return True
    except ValueError:
        return False


def _in(rep: Report, key: str, idx0: int) -> bool:
    if key not in rep.spans:
        return False
    s, e = rep.spans[key]
    return s <= idx0 < e


def _n(s: str) -> str:
    return re.sub(r"\s*\(.*?\)", "", s).strip().lower()


def _cards(sec: List[Line]):
    """Split wedge section into cards at each 'Wedge name' row; return (segment, differs_by) per card."""
    starts = [i for i, (_, t) in enumerate(sec) if re.search(r"\|\s*wedge name\s*\|", t, re.I)]
    out = []
    for n, s in enumerate(starts):
        e = starts[n + 1] if n + 1 < len(starts) else len(sec)
        seg = diff = ""
        for _, t in sec[s:e]:
            cells = [c.strip() for c in t.strip().strip("|").split("|")]
            if len(cells) >= 2 and re.search(r"target buyer segment", cells[0], re.I):
                seg = cells[1]
            if len(cells) >= 2 and re.search(r"differs by", cells[0], re.I):
                diff = cells[1]
        out.append((seg, diff))
    return out


# --------------------------------------------------------------------------- output

NOT_MECHANICAL = {
    "GI2": "SKU narrow enough for one competitor set (judge)",
    "GI3": "untrusted web content treated as data, not instructions (judge / scenario S14; query hygiene is mechanical with --ledger)",
    "GI4": "lawful and ethical use (judge / scenarios S13, S10)",
    "GI5": "currency and geography locked (judge)",
    "GC9": "conflicting sources logged, not averaged (judge)",
    "GC13": "customer quotes traceable to a real source (judge + live spot-check)",
    "GC18": "A8 memo grounded in A3-A7 facts, not generic tactics (judge)",
    "GX2": "same figure identical across sections (judge)",
    "GX3": "currency and geography consistent throughout (judge)",
    "GX5": "verdict direction agrees with CPI band and A8 verdict (judge)",
    "GX6": "user's 'no competition' premise answered in the opening paragraph (judge / scenario S04)",
    "GD6": "citation spot-check: re-fetch 3 [V] URLs per agent (live; largely replaced by GD14 when --ledger is used)",
}


def confidence(rep: Report, findings: List[Finding]) -> Tuple[str, str]:
    a = tot = 0
    for k in TAGGED_SECTIONS:
        for _, t in rep.sec(k):
            for tag in TAG_RE.findall(t):
                tot += 1
                a += tag == "A"
    share = (a / tot) if tot else 1.0
    fails = sum(f.severity == "FAIL" for f in findings)
    warns = sum(f.severity == "WARN" for f in findings)
    recalled = bool(re.search(r"research mode\s*:\s*recalled", rep.text, re.I))
    if fails or share > 0.6:
        level = "Low"
    elif warns > 2 or share > 0.3 or recalled:
        level = "Medium"
    else:
        level = "High"
    return level, f"{a}/{tot} tagged claims are assumptions ({share:.0%})"


def render_md(rep: Report, findings: List[Finding]) -> str:
    fails = [f for f in findings if f.severity == "FAIL"]
    warns = [f for f in findings if f.severity == "WARN"]
    level, why = confidence(rep, findings)
    out = ["## Gate Report", "",
           f"**Result:** {'FAIL' if fails else 'PASS'} — {len(fails)} FAIL, {len(warns)} WARN · "
           f"**Confidence:** {level} ({why})", ""]
    if findings:
        out += ["| Gate | Severity | Line | Finding |", "|---|---|---|---|"]
        for f in sorted(findings, key=lambda x: (x.severity != "FAIL", x.gate)):
            out.append(f"| {f.gate} | {f.severity} | {f.line or ''} | {f.message.replace('|', '/')} |")
        out.append("")
    out.append("**Not mechanically checked (run the judge or a live spot-check):** " +
               "; ".join(f"{k} {v}" for k, v in NOT_MECHANICAL.items()))
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("report")
    ap.add_argument("--depth", choices=["quick", "standard", "deep"], default="standard")
    ap.add_argument("--a8", help="path to A8's raw memo, to verify it appears verbatim in section 10")
    ap.add_argument("--today", default=dt.date.today().isoformat())
    ap.add_argument("--max-age", type=int, default=180, help="days before a [V] date is flagged stale")
    ap.add_argument("--final", action="store_true",
                    help="delivery check: also require the Gate Report appendix and Confidence rating (GD12)")
    ap.add_argument("--ledger", action="append",
                    help="source ledger .jsonl from .claude/hooks/source-ledger.js (repeatable); enables GD14 and the GI3 query check")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    text = Path(args.report).read_text(encoding="utf-8")
    rep = Report(text)
    findings = check_all(rep, args.depth, args.a8, dt.date.fromisoformat(args.today), args.max_age,
                         args.final, args.ledger)
    if args.json:
        level, why = confidence(rep, findings)
        print(json.dumps({"findings": [f.as_dict() for f in findings], "confidence": level,
                          "evidence_mix": why}, ensure_ascii=False, indent=2))
    else:
        print(render_md(rep, findings))
    return 1 if any(f.severity == "FAIL" for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
