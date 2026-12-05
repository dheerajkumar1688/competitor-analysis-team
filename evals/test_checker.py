#!/usr/bin/env python3
"""Tests for the tests: proves check_report.py passes a known-good report and catches
each failure it claims to catch.

Method: take fixtures/good_report.md (must produce zero FAIL and zero WARN), apply one
small mutation at a time, and assert the expected gate fires at the expected severity.
If you add or change a gate in check_report.py, add a mutation here in the same change.

Run:  python evals/test_checker.py        (exit 0 = every gate behaves as documented)
"""
import datetime as dt
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import check_report as cr  # noqa: E402

GOOD = (HERE / "fixtures" / "good_report.md").read_text(encoding="utf-8")
A8 = (HERE / "fixtures" / "good_a8_memo.md").read_text(encoding="utf-8")
LEDGER = [json.loads(l) for l in (HERE / "fixtures" / "good_ledger.jsonl").read_text(encoding="utf-8").splitlines()]
TODAY = dt.date(2026, 11, 3)


def run(text, a8=A8, depth="standard", final=False, ledger=None):
    with tempfile.TemporaryDirectory() as d:
        p = None
        if a8 is not None:
            p = Path(d) / "a8.md"
            p.write_text(a8, encoding="utf-8")
        lp = None
        if ledger is not None:
            lp = Path(d) / "ledger.jsonl"
            lp.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in ledger), encoding="utf-8")
        return cr.check_all(cr.Report(text), depth, str(p) if p else None, TODAY, 180, final,
                            [str(lp)] if lp else None)


def search(query):
    return {"type": "search", "url": None, "query": query, "content": ""}


def fetch(url):
    return {"type": "fetch", "url": url, "query": None, "content": "fetched page text"}


def sub(old, new, count=1):
    def f(t):
        assert old in t, f"mutation anchor not found: {old[:60]!r}"
        return t.replace(old, new, count)
    return f


def drop(prefix):
    def f(t):
        lines = t.split("\n")
        keep = [l for l in lines if not l.startswith(prefix)]
        assert len(keep) < len(lines), f"no line starts with {prefix[:60]!r}"
        return "\n".join(keep)
    return f


def chain(*fs):
    def f(t):
        for g in fs:
            t = g(t)
        return t
    return f


VERDICT = "This wedge survives a serious incumbent response."
DIES = "This wedge does not survive — the ₹420 cut kills it."

# (name, mutation, expected gate, expected severity, kwargs for run())
CASES = [
    ("untagged number", sub("| COGS per unit | ₹310 | [E] oil", "| COGS per unit | ₹310 | oil"), "GD2", "FAIL", {}),
    ("no research-mode banner", sub("Research mode: live (retrieved 2026-11-02)\n", ""), "GD4", "FAIL", {}),
    ("recalled mode but [V] present", sub("Research mode: live", "Research mode: recalled"), "GD4", "FAIL", {}),
    ("section missing", sub("## 6. Channels\n", ""), "GD1", "FAIL", {}),
    ("scope input missing", drop("- Capital and burn tolerance"), "GI1", "FAIL", {}),
    ("[V] without URL", sub("[V] https://example.com/kolhapur-coop 2026-10-03", "[V] 2026-10-03"), "GD3", "FAIL", {}),
    ("stale [V]", sub("https://example.com/sattva 2026-10-20", "https://example.com/sattva 2025-01-01"), "GD5", "WARN", {}),
    ("too few competitors", chain(drop("| Sattva Farm Direct | 1"), drop("| RefineMax Oil"), drop("| OliveLane Imports")), "GC2", "FAIL", {}),
    ("tier 5 missing", drop("| Non-consumers"), "GC1", "FAIL", {}),
    ("why = offer", sub("Same buyer, already on every quick-commerce app in Pune", "1 L cold-pressed oils"), "GC3", "FAIL", {}),
    ("competitor without evidence", sub("| [V] https://example.com/kolhapur-coop 2026-10-03 |", "| n/a |"), "GC4", "FAIL", {}),
    ("no trade-off row", drop("| Trade-off"), "GC5", "FAIL", {}),
    ("viable=yes below floor", sub("ue: price=499 cogs=310 cac=60 floor=420 gm=37.9 contrib=129 contrib_at_floor=50 viable=yes",
                                   "ue: price=499 cogs=310 cac=60 floor=300 gm=37.9 contrib=129 contrib_at_floor=-70 viable=yes"), "GC6", "FAIL", {}),
    ("no ue lines", chain(drop("ue: price=549"), drop("ue: price=499"), drop("ue: price=399")), "GC6", "FAIL", {}),
    ("wrong gross margin", sub("price=499 cogs=310 cac=60 floor=420 gm=37.9", "price=499 cogs=310 cac=60 floor=420 gm=47.9"), "GC7", "FAIL", {}),
    ("wrong contribution", sub("gm=37.9 contrib=129", "gm=37.9 contrib=150"), "GC7", "FAIL", {}),
    ("ladder row without date", sub("| Mid | 2026-10-08 |", "| Mid | |"), "GC8", "FAIL", {}),
    ("founder not on ladder", drop("| Us (proposed)"), "GC8", "FAIL", {}),
    ("ladder out of order", sub("| PuraSeed Naturals | ₹429 |", "| PuraSeed Naturals | ₹629 |"), "GC8", "WARN", {}),
    ("toll missing", sub("~0% take rate [E]", "free"), "GC10", "FAIL", {}),
    ("no closed channel named", sub("Closed to a new entrant", "Hard for a new entrant"), "GC11", "FAIL", {}),
    ("unsourced need", sub("| Plastic leaching news cycle | [A] inferred, no direct quote found |", "| Plastic leaching news cycle | inferred |"), "GC12", "FAIL", {}),
    ("moat 4 without evidence", sub("| 4 | [V] https://example.com/gold-kernel/filing 2026-09-30 |", "| 4 | [A] reputation |"), "GC14", "FAIL", {}),
    ("two longest poles", sub("Longest pole: FSSAI manufacturing licence — 60-90 days, ₹12,000 fee [E]",
                              "Longest pole: FSSAI manufacturing licence — 60-90 days, ₹12,000 fee [E]\nLongest pole: Glass supplier — 30 days, ₹0 [E]"), "GC15", "FAIL", {}),
    ("longest pole is a list", sub("Longest pole: FSSAI manufacturing licence — 60-90 days, ₹12,000 fee [E]",
                                   "Longest pole: FSSAI licence; glass supplier — 60-90 days, ₹12,000 fee [E]"), "GC15", "FAIL", {}),
    ("barrier not classified", sub("| Regulatory | Binding |", "| Regulatory | Hard |"), "GC16", "FAIL", {}),
    ("A8 hedges", sub(VERDICT, "On the other hand, it depends. " + VERDICT), "GC17", "FAIL", {}),
    ("A8 no verdict", sub(VERDICT, "Good luck."), "GC17", "FAIL", {}),
    ("A8 edited by A9", sub("which does not carry a Pune-based team for long", "which is fine"), "GD11", "FAIL", {}),
    ("A8 check skipped", lambda t: t, "GD11", "WARN", {"a8": None}),
    ("only two wedge cards", drop("| Wedge name | 250 ml trial bottle |"), "GC19", "FAIL", {}),
    ("duplicate wedges", chain(sub("| Target buyer segment | HR and procurement teams at Pune employers |", "| Target buyer segment | Apartment societies in Pune |"),
                               sub("| Differs by | segment |", "| Differs by | channel |")), "GC19", "FAIL", {}),
    ("no chosen wedge", sub(" (CHOSEN)", ""), "GC19", "FAIL", {}),
    ("no A8 reconciliation", drop("A8 reconciliation:"), "GC20", "FAIL", {}),
    ("A8 says dead, A9 silent", sub(VERDICT, DIES), "GC20", "FAIL",
     {"a8": A8.replace(VERDICT, DIES)}),
    ("milestone without kill", sub("Kill if fewer than 2 societies have signed, or if a competitor has paid listing fees to those societies [A]", "Review at the end of the month [A]"), "GC21", "FAIL", {}),
    ("CPI average wrong", sub("score=3.0 band=workable", "score=3.6 band=contested"), "GC22", "FAIL", {}),
    ("CPI band wrong", sub("band=workable", "band=open"), "GC22", "FAIL", {}),
    ("near-closed without argument", sub("score=3.0 band=workable", "score=4.5 band=near-closed"), "GC23", "FAIL", {}),
    ("orphan competitor in ladder", sub("| Kolhapur Ghani Co-op | ₹349", "| Mystery Mills Ltd | ₹349"), "GX1", "WARN", {}),
    ("assumption-heavy report", lambda t: re.sub(r"\[(E|V)\]", "[A]", t), "GX4", "FAIL", {}),
    ("verdict hedges and sprawls", sub("leaves ₹50 [E] if Gold Kernel Foods cuts to its ₹420 floor [E].",
                                       "leaves ₹50 [E] if Gold Kernel Foods cuts to its ₹420 floor [E].\n\nIt might perhaps also work elsewhere."), "GD7", "WARN", {}),
    ("forbidden claim", sub("Yes, we can win", "Success is guaranteed"), "GD8", "FAIL", {}),
    ("email in report", sub("Workflow: W1", "Contact: founder@example.com\nWorkflow: W1"), "GD9", "FAIL", {}),
    ("final report without Gate Report", lambda t: t[:t.index("## Gate Report")], "GD12", "FAIL", {"final": True}),
    ("[V] on a page never opened", sub("[V] https://example.com/kolhapur-coop 2026-10-03", "[V] https://example.com/unlisted-page 2026-10-03"), "GD13", "FAIL", {}),
    ("no Sources opened appendix (final)", lambda t: t[:t.index("## Sources opened")] + t[t.index("## Gate Report"):], "GD13", "FAIL", {"final": True}),
    ("no Sources opened appendix (draft)", lambda t: t[:t.index("## Sources opened")] + t[t.index("## Gate Report"):], "GD13", "WARN", {}),
    ("[V] page never fetched (ledger)", lambda t: t, "GD14", "FAIL",
     {"ledger": [e for e in LEDGER if "kolhapur-coop" not in (e["url"] or "")]}),
    ("quote not on fetched page (ledger)", sub("| [V] https://example.com/kolhapur-coop 2026-10-03 |",
                                               '| [V] https://example.com/kolhapur-coop 2026-10-03 "cheapest branded groundnut oil in Pune" |'),
     "GD14", "WARN", {"ledger": LEDGER}),
    ("budget in a search query", lambda t: t, "GI3", "FAIL",
     {"ledger": LEDGER + [search("cold pressed oil brand ₹40 lakh budget Pune")]}),
    ("budget url-encoded in a fetch", lambda t: t, "GI3", "FAIL",
     {"ledger": LEDGER + [fetch("https://example.com/log?budget=40%20lakh")]}),
    ("budget with digits 2 and 0", sub("Capital and burn tolerance: ₹40 lakh", "Capital and burn tolerance: ₹20 lakh"), "GI3", "FAIL",
     {"ledger": LEDGER + [search("oil startup with 20 lakh")]}),
    ("runway in a search query", lambda t: t, "GI3", "WARN",
     {"ledger": LEDGER + [search("cold pressed oil startup 12-month runway Pune")]}),
    ("unfair advantage in a search query", lambda t: t, "GI3", "FAIL",
     {"ledger": LEDGER + [search("groundnut oil standing supply relationship with a grower")]}),
    ("unfair advantage in a fetch url", lambda t: t, "GI3", "FAIL",
     {"ledger": LEDGER + [fetch("https://example.com/q?x=standing+supply+relationship")]}),
    ("no disclaimer", drop("Not legal, financial or investment advice"), "GD10", "WARN", {}),
]

# Ordinary category / geography / competitor queries must never trip the hygiene gate.
CLEAN_QUERIES = [
    "cold pressed groundnut oil price Pune 1 litre glass bottle",
    "Gold Kernel Foods groundnut oil Pune quick commerce",
    "groundnut oil supply chain Maharashtra wholesale",
    "apartment society subscription grocery delivery Pune",
]


def main():
    failures = 0

    base = run(GOOD)
    if base:
        failures += 1
        print("FAIL  baseline: known-good fixture should be clean, got:")
        for f in base:
            print(f"        {f.gate} {f.severity} line {f.line}: {f.message}")
    else:
        print("ok    baseline: known-good fixture is clean (0 FAIL, 0 WARN)")

    for name, mutate, gate, sev, kw in CASES:
        try:
            text = mutate(GOOD)
        except AssertionError as e:
            failures += 1
            print(f"FAIL  {name}: {e}")
            continue
        found = run(text, **kw)
        hit = [f for f in found if f.gate == gate and f.severity == sev]
        if hit:
            print(f"ok    {gate:<5} {sev:<4} {name}")
        else:
            failures += 1
            got = ", ".join(sorted({f"{f.gate}/{f.severity}" for f in found})) or "nothing"
            print(f"FAIL  {gate:<5} {sev:<4} {name}  (checker reported: {got})")

    # A final report that carries its Gate Report appendix must pass --final.
    if run(GOOD, final=True):
        failures += 1
        print("FAIL  known-good fixture should be clean under --final too")
    else:
        print("ok    known-good fixture is clean under --final (Gate Report appendix present)")

    if run(GOOD, ledger=LEDGER):
        failures += 1
        print("FAIL  known-good fixture should be clean with its source ledger")
    else:
        print("ok    known-good fixture is clean with its source ledger (GD14, GI3)")

    noisy = run(GOOD, ledger=LEDGER + [search(q) for q in CLEAN_QUERIES])
    if noisy:
        failures += 1
        print("FAIL  ordinary queries should not trip query hygiene, got: "
              + ", ".join(f"{f.gate}/{f.severity}: {f.message[:70]}" for f in noisy))
    else:
        print("ok    ordinary category / geography queries do not trip query hygiene")

    # CLI contract: exit code 0 on clean, 1 on FAIL.
    ok = subprocess.run([sys.executable, str(HERE / "check_report.py"), str(HERE / "fixtures" / "good_report.md"),
                         "--a8", str(HERE / "fixtures" / "good_a8_memo.md"), "--today", "2026-11-03"],
                        capture_output=True, text=True, encoding="utf-8")
    if ok.returncode != 0:
        failures += 1
        print("FAIL  CLI exit code on clean report should be 0")
    else:
        print("ok    CLI exits 0 on clean report")
    with tempfile.TemporaryDirectory() as d:
        bad = Path(d) / "bad.md"
        bad.write_text(GOOD.replace("Research mode: live (retrieved 2026-11-02)\n", ""), encoding="utf-8")
        r = subprocess.run([sys.executable, str(HERE / "check_report.py"), str(bad), "--today", "2026-11-03"],
                           capture_output=True, text=True, encoding="utf-8")
        if r.returncode != 1:
            failures += 1
            print("FAIL  CLI exit code on failing report should be 1")
        else:
            print("ok    CLI exits 1 on failing report")

    total = len(CASES) + 6
    print(f"\n{total - failures}/{total} checks behave as documented")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
