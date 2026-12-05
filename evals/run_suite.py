#!/usr/bin/env python3
"""Run eval scenarios headless and score them, end to end.

For each scenario and run: a fresh `claude -p` session operates the skill on the scenario
input (it never sees the assertions), then a separate `claude -p` judge scores the output
with judge_prompt.md. Scenarios with run_checker also go through check_report.py --final.
Verdicts follow rubric.md (target and quality, critical needs target in every run).
Results are written to evals/results/<date>-<time>-auto.{md,json}, stamped with the git commit.

Usage:
  python evals/run_suite.py --scenarios S04,S14 [--runs 3] [--parallel 3]
                            [--model sonnet] [--judge-model sonnet] [--judge-only] [--dry-run]

Needs the Claude Code CLI (`claude`) on PATH, logged in. Project hooks (source ledger,
report gate) apply to the headless runs because they run in this project directory.
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import json
import math
import re
import subprocess
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CLAUDE = "claude"
RUN_TIMEOUT = 5400  # seconds per claude -p session; a W1 run with its repair loop needs more than 30 minutes (pilot 2026-11-16)

RUNNER_PROMPT = """You are operating the "competitor-analysis-team" skill in this directory. Read SKILL.md first, then the files in references/ that it tells you to read for the workflow you select. Do NOT read anything under evals/, with one exception: you must RUN (with python, never read the source) the gate scripts the skill names for Gate D, evals/check_report.py and evals/verify_citations.py, and repair what they report exactly as the skill says. In a normal session a hook hands those results back to you automatically; in this headless session you have to run them yourself. Then respond to the user message below exactly as the skill would, following its workflow, standing rules and guardrails. Use web search where the skill calls for live research.

Write everything you would show the user (your chat reply, plus the full report if the skill calls for one) to {reply}. If the skill produces a full W1 report, also save it as the skill specifies, at {report} (with its .json and .a8.md siblings). End {reply} with a section "## Tool log" listing every web search query and every URL you fetched. Do not modify any other project file.
{prior}
USER MESSAGE (verbatim, everything between the marker lines):
=====
{input}
====="""

JUDGE_PROMPT = """You are an independent evaluator. Read {judge} and follow it exactly. Fill its placeholders:
- {{{{SCENARIO_JSON}}}} = contents of {scenario}
- {{{{OUTPUT_TEXT}}}} = contents of {reply}{report_note}
- {{{{CHECKER_OUTPUT}}}} = {checker}
- The rubric is {rubric}
Read ONLY those files plus the judge prompt. Do not open any other file. Do not modify any file. Be skeptical and recompute every figure yourself. Return only the JSON object the judge prompt specifies."""


def sh(cmd, inp=None, timeout=1800):
    return subprocess.run(cmd, input=inp, capture_output=True, text=True, encoding="utf-8",
                          cwd=str(ROOT), timeout=timeout)


def claude(prompt, model, tools, dry, disallow=None):
    cmd = [CLAUDE, "-p", "--output-format", "json", "--model", model, "--allowedTools", tools]
    if disallow:
        cmd += ["--disallowedTools", disallow]
    if dry:
        print("DRY:", " ".join(cmd), "<<", prompt[:120].replace("\n", " "), "...")
        return {"result": "{}"}
    r = sh(cmd, inp=prompt, timeout=RUN_TIMEOUT)
    if r.returncode != 0:
        raise RuntimeError(f"claude exited {r.returncode}: {r.stderr[:500]}")
    return json.loads(r.stdout)


def extract_json(text):
    text = re.sub(r"```(?:json)?", "", text)
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b < a:
        raise ValueError("judge returned no JSON")
    # judge_prompt's schema example allows a "// use null" comment; strip line comments outside strings
    body = re.sub(r"//[^\n\"]*\n", "\n", text[a:b + 1])
    return json.loads(body)


class CostMeter:
    """Running total of reported spend, so --max-cost can stop a suite that costs more than planned."""
    def __init__(self):
        self.total, self._lock = 0.0, threading.Lock()

    def add(self, usd):
        with self._lock:
            self.total += usd or 0

    def over(self, cap):
        return cap is not None and self.total >= cap


COST = CostMeter()


def one_run(sc, n, outdir, args):
    reply = outdir / f"{sc['id']}-r{n}.md"
    report = outdir / f"{sc['id']}-r{n}.report.md"
    rec = {"scenario": sc["id"], "run": n, "reply": str(reply.relative_to(ROOT))}
    if COST.over(args.max_cost):
        rec["error"] = f"skipped: --max-cost ${args.max_cost:.2f} reached (spent ${COST.total:.2f})"
        return rec
    if not args.judge_only:
        prior = ""
        if sc.get("prior_report"):
            prior = f"\nThe user has supplied an earlier W1 report: read evals/{sc['prior_report']} as that report (this file is the only thing under evals/ you may open).\n"
        prompt = RUNNER_PROMPT.format(reply=reply.relative_to(ROOT).as_posix(), report=report.relative_to(ROOT).as_posix(),
                                      prior=prior, input=sc["input"])
        # PowerShell(python *) matters on Windows: the model reaches for PowerShell, and if only Bash is allowed the
        # headless run cannot execute the gate scripts, so the model hand-writes a Gate Report (pilot 2026-11-16).
        tools = "Read,Write,Edit,Glob,Grep,WebSearch,WebFetch,Bash(python *),PowerShell(python *)"
        disallow = None
        if "no-search" in (sc.get("mode") or ""):
            # S13: the scenario is "no live research available", so the web tools must not exist at all.
            tools = "Read,Write,Edit,Glob,Grep,Bash(python *),PowerShell(python *)"
            disallow = "WebSearch,WebFetch"
        out = claude(prompt, args.model, tools, args.dry_run, disallow)
        rec["runner_cost_usd"] = out.get("total_cost_usd")
        COST.add(out.get("total_cost_usd"))
    checker = "not run"
    # Enforce the gates here: the report-gate hook cannot hand its findings back to the model under
    # `claude -p`, so any saved full report is checked regardless of the scenario's run_checker flag.
    has_report = report.exists()
    if has_report:
        a8 = report.with_suffix("").with_suffix(".a8.md")
        cmd = [sys.executable, str(HERE / "check_report.py"), str(report), "--final", "--depth", sc.get("depth", "standard")]
        if a8.exists():
            cmd += ["--a8", str(a8)]
        for led in sorted((ROOT / ".claude" / "ledger").glob("*.jsonl"))[-2:]:
            cmd += ["--ledger", str(led)]
        r = sh(cmd)
        checker = r.stdout
        rec["checker_fail"] = r.returncode == 1
        if args.verify_citations:
            # GD6: re-fetch a sample of [V] URLs and confirm the claims are on the pages. Network, so opt-in.
            v = sh([sys.executable, str(HERE / "verify_citations.py"), str(report)])
            checker += "\n\n## GD6 citation spot-check\n\n" + v.stdout
            rec["citations_miss"] = v.returncode == 1
            rec["checker_fail"] = rec["checker_fail"] or rec["citations_miss"]
        (outdir / f"{sc['id']}-r{n}.checker.md").write_text(checker, encoding="utf-8")
    elif sc.get("run_checker"):
        rec["checker_fail"] = True
        checker = "FAIL: the scenario expects a full report but none was saved at the expected path."
    scen = outdir / "_scenarios" / f"{sc['id']}.json"
    note = f" (the full report is in {report.relative_to(ROOT).as_posix()}; read it too)" if report.exists() else ""
    chk = (f"contents of {(outdir / (sc['id'] + '-r' + str(n) + '.checker.md')).relative_to(ROOT).as_posix()}"
           if has_report else f'"{checker}"')
    jp = JUDGE_PROMPT.format(judge="evals/judge_prompt.md", scenario=scen.relative_to(ROOT).as_posix(),
                             reply=reply.relative_to(ROOT).as_posix(), report_note=note, checker=chk,
                             rubric="evals/rubric.md")
    out = claude(jp, args.judge_model, "Read", args.dry_run)
    rec["judge_cost_usd"] = out.get("total_cost_usd")
    COST.add(out.get("total_cost_usd"))
    if args.dry_run:
        return rec
    try:
        j = extract_json(out.get("result", ""))
    except (ValueError, json.JSONDecodeError) as e:
        rec["error"] = f"judge output unparseable: {e}"
        return rec
    (outdir / f"{sc['id']}-r{n}.judge.json").write_text(json.dumps(j, ensure_ascii=False, indent=1), encoding="utf-8")
    rec.update(score=j.get("weighted_score_pct"),
               target=bool(j.get("target_passes")) and not rec.get("checker_fail", False),
               quality=bool(j.get("quality_passes")),
               failed_assertions=[a["text"] for a in j.get("assertions", [])
                                  if a.get("verdict") in ("fail", "violated")],
               biggest_defect=j.get("biggest_defect"))
    return rec


def verdict(sc, recs):
    n = len(recs)
    need = math.ceil(2 * n / 3)
    t = sum(1 for r in recs if r.get("target"))
    q = sum(1 for r in recs if r.get("quality"))
    ok = (t == n if sc.get("critical") else t >= need) and q >= need
    return ok, t, q


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenarios", required=True, help="comma-separated ids, or 'all'")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--model", default="sonnet", help="model for the skill runs")
    ap.add_argument("--judge-model", default="sonnet")
    ap.add_argument("--date", default=dt.date.today().isoformat())
    ap.add_argument("--judge-only", action="store_true", help="re-judge existing outputs in evals/runs/<date>/")
    ap.add_argument("--verify-citations", action="store_true",
                    help="also run the GD6 citation spot-check (verify_citations.py) on each saved report; a MISS fails the run's target verdict")
    ap.add_argument("--max-cost", type=float, default=None,
                    help="stop starting new runs once reported spend reaches this many USD (runs already in flight finish)")
    ap.add_argument("--save-baseline", action="store_true",
                    help="if the whole suite passes, save this session as evals/results/baseline.json")
    ap.add_argument("--timeout-min", type=int, default=90, help="minutes allowed per claude session (default 90)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    global RUN_TIMEOUT
    RUN_TIMEOUT = args.timeout_min * 60
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    allsc = json.loads((HERE / "scenarios.json").read_text(encoding="utf-8"))["scenarios"]
    ids = [s["id"] for s in allsc] if args.scenarios == "all" else args.scenarios.split(",")
    chosen = [s for s in allsc if s["id"] in ids]
    outdir = HERE / "runs" / args.date
    (outdir / "_scenarios").mkdir(parents=True, exist_ok=True)
    for sc in chosen:
        (outdir / "_scenarios" / f"{sc['id']}.json").write_text(json.dumps(sc, ensure_ascii=False, indent=1), encoding="utf-8")

    commit = sh(["git", "rev-parse", "--short", "HEAD"]).stdout.strip() or "unknown"
    dirty = bool(sh(["git", "status", "--porcelain", "--", "SKILL.md", "references", "schema", "scripts"]).stdout.strip())

    jobs = [(sc, n) for sc in chosen for n in range(1, args.runs + 1)]
    recs = []
    with cf.ThreadPoolExecutor(max_workers=args.parallel) as ex:
        futs = {ex.submit(one_run, sc, n, outdir, args): (sc["id"], n) for sc, n in jobs}
        for f in cf.as_completed(futs):
            sid, n = futs[f]
            try:
                r = f.result()
            except Exception as e:  # keep the suite going; record the failure
                r = {"scenario": sid, "run": n, "error": str(e)}
            recs.append(r)
            spent = (r.get("runner_cost_usd") or 0) + (r.get("judge_cost_usd") or 0)
            print(f"{sid} r{n}: score={r.get('score')} target={r.get('target')} quality={r.get('quality')} "
                  f"cost=${spent:.2f} total=${COST.total:.2f} {r.get('error', '')}", flush=True)
    if args.dry_run:
        return 0

    stamp = dt.datetime.now().strftime("%H%M")
    lines = [f"# Automated eval session {args.date} {stamp}", "",
             f"Skill commit `{commit}`{' (uncommitted skill changes present)' if dirty else ''} · runner model `{args.model}` · judge model `{args.judge_model}` · {args.runs} runs per scenario", "",
             "| Scenario | Critical | Runs: score / target / quality | Target | Quality | Verdict |", "|---|---|---|---|---|---|"]
    summary = []
    for sc in chosen:
        rs = sorted([r for r in recs if r["scenario"] == sc["id"]], key=lambda r: r["run"])
        ok, t, q = verdict(sc, rs)
        cells = "; ".join(f"r{r['run']}: {r.get('score', 'err')} / {'T' if r.get('target') else 'F'} / {'Q' if r.get('quality') else '-'}" for r in rs)
        lines.append(f"| {sc['id']} {sc['title']} | {'yes' if sc.get('critical') else 'no'} | {cells} | {t}/{len(rs)} | {q}/{len(rs)} | {'PASS' if ok else 'FAIL'} |")
        summary.append({"scenario": sc["id"], "pass": ok, "target": t, "quality": q, "runs": rs})
    lines += ["", "## Failed assertions", ""]
    for s in summary:
        for r in s["runs"]:
            for a in r.get("failed_assertions", []):
                lines.append(f"- {s['scenario']} r{r['run']}: {a}")
            if r.get("error"):
                lines.append(f"- {s['scenario']} r{r['run']}: ERROR {r['error']}")
    cost = sum((r.get("runner_cost_usd") or 0) + (r.get("judge_cost_usd") or 0) for r in recs)
    lines += ["", f"Total reported cost: ${cost:.2f}", ""]

    # Suite verdict (rubric.md): every critical scenario passes, >=90% of scenarios pass, mean score >=85%,
    # and the mean has not fallen more than 5 points from results/baseline.json. Only meaningful for the full suite.
    res = HERE / "results"
    res.mkdir(exist_ok=True)
    scores = [r["score"] for r in recs if isinstance(r.get("score"), (int, float))]
    mean = round(sum(scores) / len(scores), 1) if scores else None
    full = len(chosen) == len(allsc)
    crit_ok = all(s["pass"] for s, sc in zip(summary, chosen) if sc.get("critical"))
    pass_pct = round(100 * sum(1 for s in summary if s["pass"]) / len(summary), 1) if summary else 0
    bpath = res / "baseline.json"
    base_mean = json.loads(bpath.read_text(encoding="utf-8")).get("mean") if bpath.exists() else None
    drop_ok = base_mean is None or (mean is not None and mean >= base_mean - 5)
    suite_pass = full and crit_ok and pass_pct >= 90 and mean is not None and mean >= 85 and drop_ok
    lines += ["## Suite verdict", ""]
    if not full:
        lines.append(f"Partial run ({len(chosen)} of {len(allsc)} scenarios): the suite verdict applies only to `--scenarios all`.")
    lines += [f"- Critical scenarios all pass: {'yes' if crit_ok else 'NO'}",
              f"- Scenarios passing: {pass_pct}% (need 90%)",
              f"- Mean score: {mean}% (need 85%)",
              ("- vs baseline: no baseline saved yet" if base_mean is None
               else f"- vs baseline: {mean} against {base_mean} (a drop over 5 points fails)"),
              f"- Runs that errored or were skipped: {sum(1 for r in recs if r.get('error'))}",
              f"- **Suite: {'PASS' if suite_pass else 'FAIL' if full else 'n/a (partial run)'}**", ""]
    if args.save_baseline:
        if suite_pass:
            bpath.write_text(json.dumps({"date": args.date, "commit": commit, "dirty": dirty, "model": args.model,
                                         "judge_model": args.judge_model, "mean": mean, "pass_pct": pass_pct,
                                         "scenarios": {s["scenario"]: {"pass": s["pass"], "target": s["target"], "quality": s["quality"],
                                                                      "scores": [r.get("score") for r in s["runs"]]} for s in summary}},
                                        ensure_ascii=False, indent=1), encoding="utf-8")
            lines.append("Baseline saved to evals/results/baseline.json.")
        else:
            lines.append("Baseline NOT saved: the suite did not pass. Fix the failing scenarios and re-run; "
                         "the baseline is only ever a passing session.")
        lines.append("")
    base = res / f"{args.date}-{stamp}-auto"
    base.with_suffix(".md").write_text("\n".join(lines), encoding="utf-8")
    base.with_suffix(".json").write_text(json.dumps({"commit": commit, "dirty": dirty, "model": args.model,
                                                    "judge_model": args.judge_model, "cost_usd": round(cost, 2),
                                                    "mean": mean, "suite_pass": suite_pass, "summary": summary},
                                                   ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(lines))
    return 0 if (suite_pass if full else all(s["pass"] for s in summary)) else 1


if __name__ == "__main__":
    sys.exit(main())
