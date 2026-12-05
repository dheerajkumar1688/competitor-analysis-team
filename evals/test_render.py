#!/usr/bin/env python3
"""Tests for scripts/render_report.py: the JSON-first report pipeline.

1. fixtures/good_report.json renders, passes its own gate, and the rendered file is clean
   under check_report.py --final (so the hook will accept it).
2. Derived figures are computed by the renderer, not copied from the model.
3. Each schema rule and cross-field rule rejects a bad input with exit code 2.

Run:  python evals/test_render.py        (exit 0 = all behave as documented)
"""
import copy
import datetime as dt
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent
RENDER = ROOT / "scripts" / "render_report.py"
GOOD = json.loads((HERE / "fixtures" / "good_report.json").read_text(encoding="utf-8"))
A8 = HERE / "fixtures" / "good_a8_memo.md"
LEDGER = HERE / "fixtures" / "good_ledger.jsonl"
sys.path.insert(0, str(HERE))
import check_report as cr  # noqa: E402


def render(data, *extra):
    with tempfile.TemporaryDirectory() as d:
        src, out = Path(d) / "r.json", Path(d) / "r.md"
        src.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        r = subprocess.run([sys.executable, str(RENDER), str(src), "-o", str(out), "--today", "2026-11-03", *extra],
                           capture_output=True, text=True, encoding="utf-8")
        return r.returncode, (out.read_text(encoding="utf-8") if out.exists() else ""), r.stderr


def mutate(fn):
    def f():
        d = copy.deepcopy(GOOD)
        fn(d)
        return d
    return f


def setp(path, value):
    def fn(d):
        *head, last = path
        for k in head:
            d = d[k]
        d[last] = value
    return fn


def other_memo():
    p = Path(tempfile.mkdtemp()) / "a8.md"
    p.write_text("A different memo entirely, which A9 has rewritten.\n\nThis wedge survives a serious incumbent response.", encoding="utf-8")
    return str(p)


# (name, data factory, extra args, expected substring in stderr)
REJECTS = [
    ("missing scope input", mutate(lambda d: d["scope"].pop("capital")), [], "missing required 'capital'"),
    ("unknown field", mutate(setp(["meta", "author"], "x")), [], "unexpected field 'author'"),
    ("tier out of range", mutate(lambda d: d["universe"]["rows"][0].update(tier=6)), [], "maximum 5"),
    ("evidence without tag", mutate(lambda d: d["universe"]["rows"][0].update(evidence="company site")), [], "missing evidence tag"),
    ("tier 4 uncovered", mutate(lambda d: d["universe"].update(rows=[r for r in d["universe"]["rows"] if r["tier"] != 4])), [], "GC1"),
    ("teardown width mismatch", mutate(lambda d: d["teardown"]["tradeoffs"]["values"].pop()), [], "GC5"),
    ("two founder rows on ladder", mutate(lambda d: d["pricing"]["ladder"][0].update(is_us=True)), [], "GC8"),
    ("viable=yes below floor", mutate(lambda d: d["pricing"]["price_points"][0].update(floor=300)), [], "GC6"),
    ("conditional without condition", mutate(lambda d: d["pricing"]["price_points"][2].update(viable="conditional")), [], "GC6"),
    ("longest pole without a figure", mutate(lambda d: d["barriers"]["longest_pole"].update(time="months", cost="some fee")), [], "GC15"),
    ("only two wedge cards", mutate(lambda d: d["wedge"]["cards"].pop()), [], "at least 3"),
    ("two chosen wedges", mutate(lambda d: d["wedge"]["cards"][1].update(chosen=True)), [], "GC19"),
    ("duplicate wedges", mutate(lambda d: d["wedge"]["cards"][1].update(segment="Apartment societies in Pune", differs_by="channel")), [], "GC19"),
    ("plan missing day 60", mutate(lambda d: d["wedge"]["plan"][1].update(day=30)), [], "GC21"),
    ("near-closed without argument", mutate(setp(["wedge", "cpi"], {"tier_density": 5, "price_compression": 5, "moat_strength": 4, "barrier_severity": 5})), [], "GC23"),
    ("[V] page not in sources_opened", mutate(lambda d: d["sources_opened"].remove("https://example.com/sattva")), [], "GD13"),
    ("recalled mode with [V]", mutate(setp(["meta", "research_mode"], "recalled")), [], "GD4"),
    ("memo edited by A9", lambda: copy.deepcopy(GOOD), ["--a8", "__OTHER__"], "GD11"),
]


def main():
    failures = 0

    code, md, err = render(GOOD, "--a8", str(A8), "--gate", "--ledger", str(LEDGER))
    if code != 0:
        failures += 1
        print(f"FAIL  clean JSON should render and pass its gate (exit {code}): {err[:300]}")
    else:
        print("ok    clean JSON renders and passes its gate")
    rep = cr.Report(md)
    final = cr.check_all(rep, "standard", str(A8), dt.date(2026, 11, 3), 180, True, [str(LEDGER)])
    if final:
        failures += 1
        print("FAIL  rendered report should be clean under --final:")
        for f in final:
            print(f"        {f.gate} {f.severity} line {f.line}: {f.message}")
    else:
        print("ok    rendered report is clean under --final (the hook will accept it)")

    expect = "| ₹499 | ₹310 | ₹60 | 37.9% | ₹129 | ₹50 | 520 units | 1,340 units | yes [E] |"
    if expect in md and "score=3.00 band=workable" in md:
        print("ok    margins, contributions, breakeven and CPI are computed by the renderer")
    else:
        failures += 1
        print("FAIL  derived figures missing or wrong in rendered report")

    d = copy.deepcopy(GOOD)
    d["pricing"]["ladder"].reverse()
    _, md2, _ = render(d)
    order = [l.split("|")[2].strip() for l in md2.splitlines() if l.startswith("| ") and "per litre" in l]
    if order == sorted(order, key=lambda s: float(s.strip("₹").replace(",", ""))):
        print("ok    price ladder is sorted low to high regardless of input order")
    else:
        failures += 1
        print(f"FAIL  price ladder not sorted: {order}")

    thin = [json.loads(l) for l in LEDGER.read_text(encoding="utf-8").splitlines() if "sattva" not in l]
    with tempfile.TemporaryDirectory() as t:
        lp = Path(t) / "l.jsonl"
        lp.write_text("".join(json.dumps(e) + "\n" for e in thin), encoding="utf-8")
        code, _, _ = render(GOOD, "--gate", "--ledger", str(lp))
    if code == 1:
        print("ok    gate exits 1 when a [V] page is missing from the source ledger (GD14)")
    else:
        failures += 1
        print(f"FAIL  gate should exit 1 on GD14, got {code}")

    for name, factory, extra, needle in REJECTS:
        extra = [other_memo() if a == "__OTHER__" else a for a in extra]
        code, _, err = render(factory(), *extra)
        if code == 2 and needle in err:
            print(f"ok    rejects: {name}")
        else:
            failures += 1
            print(f"FAIL  should reject '{name}' with '{needle}' (exit {code}): {err.strip()[:200]}")

    total = 5 + len(REJECTS)
    print(f"\n{total - failures}/{total} render checks behave as documented")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
