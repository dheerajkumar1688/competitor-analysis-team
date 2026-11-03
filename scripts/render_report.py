#!/usr/bin/env python3
"""Validate a report JSON (schema/report.schema.json) and render the T16 markdown report.

Agents fill inputs only. This script computes every derived figure itself (gross margin,
contribution, contribution at the floor price, breakeven volume, CPI score and band), so
those numbers cannot be miscalculated or massaged by a model.

Usage:
  python scripts/render_report.py REPORT.json [-o REPORT.md] [--a8 A8_MEMO.md]
                                  [--gate] [--ledger LEDGER.jsonl] [--today YYYY-MM-DD]

  --a8      fail unless red_team.memo equals A8's raw memo file (GD11, before rendering)
  --gate    run evals/check_report.py on the rendered report and append its Gate Report;
            exit 1 if any gate FAILs
Exit codes: 0 ok · 1 gate FAIL · 2 invalid input (schema or cross-field rule).
"""
import argparse
import datetime as dt
import importlib.util
import json
import math
import re
import sys
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "schema" / "report.schema.json"
TAG = re.compile(r"\[(V|E|A)\]")
URL = re.compile(r"https?://[^\s)>\]|]+")

# --------------------------------------------------------------------------- validation

_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool}


def validate(inst, schema, path="$") -> List[str]:
    """Validate against the JSON Schema subset the report schema uses (no dependencies)."""
    errs: List[str] = []
    t = schema.get("type")
    if t == "integer":
        if not (isinstance(inst, int) and not isinstance(inst, bool)):
            return [f"{path}: expected integer"]
    elif t == "number":
        if not (isinstance(inst, (int, float)) and not isinstance(inst, bool)):
            return [f"{path}: expected number"]
    elif t and not isinstance(inst, _TYPES[t]):
        return [f"{path}: expected {t}"]
    if "enum" in schema and inst not in schema["enum"]:
        errs.append(f"{path}: {inst!r} not one of {schema['enum']}")
    if isinstance(inst, (int, float)) and not isinstance(inst, bool):
        if "minimum" in schema and inst < schema["minimum"]:
            errs.append(f"{path}: {inst} < minimum {schema['minimum']}")
        if "maximum" in schema and inst > schema["maximum"]:
            errs.append(f"{path}: {inst} > maximum {schema['maximum']}")
        if "exclusiveMinimum" in schema and inst <= schema["exclusiveMinimum"]:
            errs.append(f"{path}: {inst} must be > {schema['exclusiveMinimum']}")
    if isinstance(inst, str):
        if len(inst) < schema.get("minLength", 0):
            errs.append(f"{path}: shorter than {schema['minLength']} characters")
        if "pattern" in schema and not re.search(schema["pattern"], inst):
            errs.append(f"{path}: does not match {schema['pattern']} (missing evidence tag?)")
    if isinstance(inst, list):
        if len(inst) < schema.get("minItems", 0):
            errs.append(f"{path}: needs at least {schema['minItems']} items, has {len(inst)}")
        if "maxItems" in schema and len(inst) > schema["maxItems"]:
            errs.append(f"{path}: allows at most {schema['maxItems']} items, has {len(inst)}")
        for i, item in enumerate(inst):
            errs += validate(item, schema.get("items", {}), f"{path}[{i}]")
    if isinstance(inst, dict):
        for k in schema.get("required", []):
            if k not in inst:
                errs.append(f"{path}: missing required '{k}'")
        props = schema.get("properties", {})
        for k, v in inst.items():
            if k in props:
                errs += validate(v, props[k], f"{path}.{k}")
            elif schema.get("additionalProperties") is False:
                errs.append(f"{path}: unexpected field '{k}'")
    return errs


def strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from strings(v)


def cpi(d):
    c = d["wedge"]["cpi"]
    avg = (c["tier_density"] + c["price_compression"] + c["moat_strength"] + c["barrier_severity"]) / 4
    band = "open" if avg <= 2.0 else "workable" if avg <= 3.0 else "contested" if avg <= 4.0 else "near-closed"
    return avg, band


def cross_checks(d) -> List[str]:
    """Rules a JSON Schema cannot express. Each maps to a gate in references/guardrails.md."""
    errs: List[str] = []
    td = d["teardown"]
    n = len(td["competitors"])
    for i, r in enumerate(td["rows"]):
        if len(r["values"]) != n:
            errs.append(f"teardown.rows[{i}]: {len(r['values'])} values for {n} competitors")
    for k in ("evidence", "tradeoffs"):
        if len(td[k]["values"]) != n:
            errs.append(f"teardown.{k}: {len(td[k]['values'])} values for {n} competitors (GC5)")
    tiers = {r["tier"] for r in d["universe"]["rows"]} | {x["tier"] for x in d["universe"].get("none_found", [])}
    for t in (2, 3, 4, 5):
        if t not in tiers:
            errs.append(f"universe: tier {t} has no entrant and no none_found reason (GC1)")
    us = [r for r in d["pricing"]["ladder"] if r.get("is_us")]
    if len(us) != 1:
        errs.append(f"pricing.ladder: exactly one row must have is_us=true, found {len(us)} (GC8)")
    for i, p in enumerate(d["pricing"]["price_points"]):
        at_floor = p["floor"] - p["cogs"] - p["cac"]
        if p["viable"] == "yes" and at_floor < 0:
            errs.append(f"pricing.price_points[{i}]: viable=yes but contribution at the floor is {at_floor:g} (GC6)")
        if p["viable"] == "conditional" and not p.get("condition"):
            errs.append(f"pricing.price_points[{i}]: viable=conditional needs a 'condition' (GC6)")
    if not re.search(r"\d", d["barriers"]["longest_pole"]["time"] + d["barriers"]["longest_pole"]["cost"]):
        errs.append("barriers.longest_pole: time or cost must carry a figure (GC15)")
    cards = d["wedge"]["cards"]
    if sum(c["chosen"] for c in cards) != 1:
        errs.append("wedge.cards: exactly one card must be chosen (GC19)")
    pairs = [(c["segment"].strip().lower(), c["differs_by"].strip().lower()) for c in cards]
    if len(set(pairs)) != len(pairs):
        errs.append("wedge.cards: two cards share the same segment and differs_by (GC19)")
    if sorted(p["day"] for p in d["wedge"]["plan"]) != [30, 60, 90]:
        errs.append("wedge.plan: needs exactly one milestone each for day 30, 60 and 90 (GC21)")
    if cpi(d)[1] == "near-closed" and not d["wedge"].get("unfair_advantage_argument"):
        errs.append("wedge: near-closed CPI band needs unfair_advantage_argument (GC23)")
    opened = {u.rstrip(".,;/").lower() for u in d["sources_opened"]}
    for s in strings({k: v for k, v in d.items() if k not in ("red_team", "sources_opened")}):
        if "[V]" in s:
            if d["meta"]["research_mode"] == "recalled":
                errs.append(f"research_mode is recalled but a [V] tag is present: {s[:60]} (GD4)")
            for u in URL.findall(s):
                if u.rstrip(".,;/").lower() not in opened:
                    errs.append(f"[V] cites {u}, which is not in sources_opened (GD13)")
            if not URL.search(s):
                errs.append(f"[V] without a source URL: {s[:60]} (GD3)")
    return errs


# --------------------------------------------------------------------------- rendering

def money(cur, x):
    return f"{cur}{x:,.0f}" if float(x).is_integer() else f"{cur}{x:,.2f}"


def row(*cells):
    return "| " + " | ".join(str(c).replace("|", "/").replace("\n", " ") for c in cells) + " |"


def table(header, rows):
    return [row(*header), row(*["---"] * len(header))] + [row(*r) for r in rows]


def render(d) -> str:
    m, cur = d["meta"], d["meta"]["currency"]
    mode = (f"live (retrieved {m['research_date']})" if m["research_mode"] == "live"
            else f"recalled (knowledge cutoff {m['research_date']})")
    L = [f"# {m['title']}", "", f"Workflow: {m['workflow']} · Depth: {m['depth']}", f"Research mode: {mode}",
         "Not legal, financial or investment advice; confirm licences with a qualified professional before acting.", ""]

    s = d["scope"]
    L += ["## 1. Locked scope", f"- Venture: {s['venture']}", f"- SKU scope: {s['sku_scope']}",
          f"- Geography: {s['geography']}", f"- Buyer type: {s['buyer_type']}",
          f"- Capital and burn tolerance: {s['capital']}", f"- Founder's unfair advantage: {s['unfair_advantage']}", ""]

    L += ["## 2. Executive verdict", "", d["verdict"], ""]

    u = d["universe"]
    L += ["## 3. Competitor universe", ""]
    L += table(["Name", "Tier", "Geography / reach", "Scale", "Core offer", "Why they compete for this buyer", "Evidence"],
               [[r["name"], r["tier"], r["reach"], r["scale"], r["offer"], r["why_compete"], r["evidence"]]
                for r in sorted(u["rows"], key=lambda r: r["tier"])])
    L += [""] + [f"Tier {x['tier']}: none found, because {x['reason']}" for x in u.get("none_found", [])]
    L += ["", u["closing"], ""]

    td = d["teardown"]
    L += ["## 4. Spec teardown", ""]
    L += table(["Dimension", "Us (proposed)"] + td["competitors"],
               [[r["dimension"], r["us"]] + r["values"] for r in td["rows"]]
               + [["Evidence", td["evidence"]["us"]] + td["evidence"]["values"],
                  ["Trade-off (what a buyer gives up)", td["tradeoffs"]["us"]] + td["tradeoffs"]["values"]])
    L += [""]

    p = d["pricing"]
    L += ["## 5. Price and unit economics", ""]
    if p.get("intro"):
        L += [p["intro"], ""]
    ladder = sorted(p["ladder"], key=lambda r: (r["price"], bool(r.get("is_us"))))
    L += table(["Competitor", "Price point", "Unit", "What's included", "Positioning", "As-of date", "Evidence"],
               [["Us (proposed)" if r.get("is_us") else r["competitor"], money(cur, r["price"]), r["unit"], r["included"],
                 r["positioning"], r["as_of"], r["evidence"]] for r in ladder])
    L += ["", p["floor_notes"], ""]
    L += [f"Conflict: {c}" for c in p.get("conflicts", [])]
    fixed = p["fixed_monthly_cost"]
    L += [f"Fixed monthly cost: {money(cur, fixed)} {p['fixed_cost_basis']}", ""]
    ue_rows, ue_lines = [], []
    for pp in p["price_points"]:
        pr, cg, ca, fl = pp["price"], pp["cogs"], pp["cac"], pp["floor"]
        gm = round((pr - cg) / pr * 100, 1)
        contrib, at_floor = pr - cg - ca, fl - cg - ca
        be = f"{math.ceil(fixed / contrib):,} units" if contrib > 0 else "never (contribution ≤ 0)"
        be_floor = f"{math.ceil(fixed / at_floor):,} units" if at_floor > 0 else "never (contribution ≤ 0)"
        viable = pp["viable"] + (f": {pp['condition']}" if pp.get("condition") else "")
        ue_rows.append([money(cur, pr), money(cur, cg), money(cur, ca), f"{gm}%", money(cur, contrib),
                        money(cur, at_floor), be, be_floor, f"{viable} {pp['tag']}"])
        ue_lines.append(f"ue: price={pr:g} cogs={cg:g} cac={ca:g} floor={fl:g} gm={gm} contrib={contrib:g} "
                        f"contrib_at_floor={at_floor:g} viable={pp['viable']} {pp['tag']}")
    L += table(["Price point", "COGS", "CAC", "Gross margin", "Contribution", "Contribution at floor",
                "Breakeven per month", "Breakeven at floor", "Viable"], ue_rows)
    L += ["", "Derived figures above are computed by scripts/render_report.py from the tagged inputs.", ""]
    L += ue_lines + ["", p["closing"], ""]

    c = d["channels"]
    L += ["## 6. Channels", ""]
    L += table(["Channel", "Who controls it", "Toll (take rate, fee)", "Time to activate", "Gatekeeper power", "Incumbents' position"],
               [[r["channel"], r["controller"], r["toll"], r["time_to_activate"], r["gatekeeper"], r["incumbents"]] for r in c["rows"]])
    L += ["", f"Fastest to first revenue: {c['fastest']} Closed to a new entrant: {c['closed']}", ""]

    v = d["voice"]
    L += ["## 7. Customer voice and unmet needs", ""]
    L += table(["Need", "Segment", "Acuteness", "Currently solved by", "Switching trigger", "Evidence"],
               [[r["need"], r["segment"], r["acuteness"], r["solved_by"], r["trigger"], r["evidence"]] for r in v["rows"]])
    L += ["", v["closing"], ""]

    mo = d["moats"]
    L += ["## 8. Moats and defensibility", ""]
    L += table(["Moat type", "Leader's strength (1-5)", "Evidence", "Our achievable score in 18 months", "Time/capital to close the gap"],
               [[r["moat"], r["strength"], r["evidence"], r["ours"], r["gap"]] for r in mo["rows"]])
    L += ["", mo["closing"], ""]

    b = d["barriers"]
    L += ["## 9. Regulatory and supply barriers", ""]
    L += table(["Barrier", "Type", "Binding or non-binding", "Critical path", "Who has cleared it before"],
               [[r["barrier"], r["type"], "Binding" if r["binding"] else "Non-binding", r["critical_path"], r["cleared_by"]]
                for r in b["rows"]])
    lp = b["longest_pole"]
    L += ["", f"Longest pole: {lp['barrier']} — {lp['time']}, {lp['cost']} {lp['tag']}", ""]

    L += ["## 10. Red-team kill-shot memo", "", d["red_team"]["memo"].strip(), ""]

    w = d["wedge"]
    c4 = w["cpi"]
    avg, band = cpi(d)
    L += ["## 11. Wedge recommendation", "",
          f"cpi: tier_density={c4['tier_density']} price_compression={c4['price_compression']} "
          f"moat_strength={c4['moat_strength']} barrier_severity={c4['barrier_severity']} score={avg:.2f} band={band}", "",
          f"A8 reconciliation: {w['a8_reconciliation']}", ""]
    if w.get("unfair_advantage_argument"):
        L += [f"Unfair advantage: {w['unfair_advantage_argument']}", ""]
    for i, card in enumerate(w["cards"], 1):
        L += [f"### Wedge {i} — {card['name']}{' (CHOSEN)' if card['chosen'] else ''}", ""]
        L += table(["Field", "Value"], [
            ["Wedge name", card["name"]], ["Target buyer segment", card["segment"]], ["Differs by", card["differs_by"]],
            ["Why incumbents can't or won't defend it", card["why_undefended"]],
            ["Capability required to execute", card["capability"]], ["Capital needed", card["capital"]],
            ["Time to first revenue", card["time_to_revenue"]], ["Biggest risk", card["biggest_risk"]],
            ["CPI if scoped to just this wedge", card["cpi_scoped"]]])
        L += [""]
    L += [w["passed_over"], "", "### 90-day plan and kill criteria", ""]
    L += table(["Milestone", "Deliverable", "Leading indicator", "Kill criterion"],
               [[f"Day {x['day']}", x["deliverable"], x["indicator"],
                 x["kill"] if x["kill"].lower().startswith("kill") else "Kill if " + x["kill"]]
                for x in sorted(w["plan"], key=lambda x: x["day"])])
    L += ["", "## Sources opened", ""] + (d["sources_opened"] or ["(none: no [V] tags in this report)"]) + [""]
    return "\n".join(L)


def _load_checker():
    spec = importlib.util.spec_from_file_location("check_report", ROOT / "evals" / "check_report.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("report_json")
    ap.add_argument("-o", "--out")
    ap.add_argument("--a8")
    ap.add_argument("--gate", action="store_true")
    ap.add_argument("--ledger", action="append")
    ap.add_argument("--today", default=dt.date.today().isoformat())
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")

    d = json.loads(Path(args.report_json).read_text(encoding="utf-8"))
    errs = validate(d, json.loads(SCHEMA.read_text(encoding="utf-8")))
    if not errs:
        errs = cross_checks(d)
    if not errs and args.a8:
        cr = _load_checker()
        if cr.norm(Path(args.a8).read_text(encoding="utf-8")) != cr.norm(d["red_team"]["memo"]):
            errs.append("red_team.memo differs from A8's raw memo; A9 may not edit it (GD11)")
    if errs:
        print("Report JSON rejected:\n" + "\n".join(f"  - {e}" for e in errs), file=sys.stderr)
        return 2

    md = render(d)
    status = 0
    if args.gate:
        cr = _load_checker()
        rep = cr.Report(md)
        findings = cr.check_all(rep, d["meta"]["depth"], args.a8, dt.date.fromisoformat(args.today), 180,
                                False, args.ledger)
        md = md + "\n" + cr.render_md(rep, findings) + "\n"
        status = 1 if any(f.severity == "FAIL" for f in findings) else 0
    if args.out:
        Path(args.out).write_text(md, encoding="utf-8")
    else:
        print(md)
    return status


if __name__ == "__main__":
    sys.exit(main())
