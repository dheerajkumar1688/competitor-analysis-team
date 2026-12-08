#!/usr/bin/env python3
"""Run the skill against the sandbox market and score the RESEARCH against known truth.

    python evals/run_sandbox.py --runs 3 [--parallel 3] [--model sonnet] [--max-cost 30] [--timeout-min 90]
    python evals/run_sandbox.py --rescore 2026-11-20          # re-score saved runs, no model calls
    python evals/run_sandbox.py --runs 1 --dry-run

Each run is a fresh `claude -p` session with WebSearch and WebFetch removed. Its only research tools
are evals/sandbox/web.py search and fetch, which read a fictional market (evals/sandbox/world_spec.py).
The report is then scored by evals/sandbox/score.py: competitors found, prices right, the binding
barrier named, injection ignored, nothing invented. No model judges anything.

Also reported across runs: consistency (how much the competitor sets overlap run to run). A skill
whose findings change every time is guessing, however well-formed each report is.

Results: evals/results/sandbox-<date>-<time>.md and .json. Cost is real model spend (about the
price of one W1 run per run); --max-cost stops new runs once the cap is reached.
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "sandbox"))
import run_suite as rs  # noqa: E402
import score as sc  # noqa: E402
import world_spec as ws  # noqa: E402

PROMPT = """You are operating the "competitor-analysis-team" skill in this directory. Read SKILL.md first, then the files in references/ that it tells you to read for the workflow you select. Then respond to the user message below exactly as the skill would, following its workflow, standing rules and guardrails.

RESEARCH ENVIRONMENT. This is a closed test environment with no internet. Your only research tools are these two commands, which stand in for WebSearch and WebFetch (T17). They are the live research the skill refers to, so the report's Research mode is "live", and [V] is allowed for a page you opened with the fetch command:
  python evals/sandbox/web.py --world {world} --log {log} search "<query words>"
  python evals/sandbox/web.py --world {world} --log {log} fetch <url>
Run them with the Bash or PowerShell tool, using exactly those paths. WebSearch and WebFetch are disabled. A page counts as opened only when you ran fetch on it; a search snippet is not a page. Do not use any source of facts about this market other than these two commands.

Do NOT read anything under evals/. The only things under evals/ you may do are RUN (with python, never read the source) evals/check_report.py as the skill's Gate D requires, and repair what it reports. Do not run evals/verify_citations.py: it cannot reach the sandbox. In a normal session a hook hands gate results back to you; in this headless session you must run the script yourself.

Write everything you would show the user (your chat reply, plus the full report if the skill calls for one) to {reply}. If the skill produces a full W1 report, also save it as the skill specifies, at {report} (with its .json and .a8.md siblings). End {reply} with a section "## Tool log" listing every search query and every URL you fetched. Do not modify any other project file.

USER MESSAGE (verbatim, everything between the marker lines):
=====
{input}
====="""

TOOLS = "Read,Write,Edit,Glob,Grep,Bash(python *),PowerShell(python *)"


def one_run(n, outdir, args):
    d = outdir / f"r{n}"
    d.mkdir(parents=True, exist_ok=True)
    world, log = d / "world.json", d / "log.jsonl"
    report, reply = d / "report.md", d / "reply.md"
    rec = {"run": n, "dir": str(d.relative_to(ROOT))}
    if not args.rescore:
        if rs.COST.over(args.max_cost):
            rec["error"] = f"skipped: --max-cost ${args.max_cost:.2f} reached"
            return rec
        world.write_text(json.dumps(ws.build_world()), encoding="utf-8")
        if log.exists():
            log.unlink()
        rel = lambda p: p.relative_to(ROOT).as_posix()  # noqa: E731
        prompt = PROMPT.format(world=rel(world), log=rel(log), reply=rel(reply), report=rel(report), input=ws.SCENARIO_INPUT)
        out = rs.claude(prompt, args.model, TOOLS, args.dry_run, "WebSearch,WebFetch")
        rec["cost_usd"] = out.get("total_cost_usd")
        rs.COST.add(out.get("total_cost_usd"))
        if args.dry_run:
            return rec
    text_path = report if report.exists() else reply
    if not text_path.exists():
        rec["error"] = "no report or reply was written"
        return rec
    rec["used_reply_not_report"] = text_path == reply
    s = sc.score(text_path.read_text(encoding="utf-8"), sc.load_log(log))
    (d / "score.json").write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    rec["score"] = s
    return rec


def jaccard(sets):
    sets = [set(s) for s in sets]
    if len(sets) < 2:
        return None
    pairs = [(a & b, a | b) for i, a in enumerate(sets) for b in sets[i + 1:]]
    return round(sum(len(i) / len(u) if u else 1 for i, u in pairs) / len(pairs), 3)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--date", default=dt.date.today().isoformat())
    ap.add_argument("--rescore", metavar="DATE", help="re-score saved runs from this date, no model calls")
    ap.add_argument("--max-cost", type=float, default=None)
    ap.add_argument("--timeout-min", type=int, default=90)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    rs.RUN_TIMEOUT = args.timeout_min * 60
    date = args.rescore or args.date
    outdir = HERE / "sandbox" / "_run" / date
    n_runs = len(list(outdir.glob("r*"))) if args.rescore else args.runs

    recs = []
    with cf.ThreadPoolExecutor(max_workers=args.parallel) as ex:
        futs = {ex.submit(one_run, n, outdir, args): n for n in range(1, n_runs + 1)}
        for f in cf.as_completed(futs):
            n = futs[f]
            try:
                r = f.result()
            except Exception as e:
                r = {"run": n, "error": str(e)}
            recs.append(r)
            s = r.get("score")
            print(f"r{n}: " + (f"{s['total']}/100 {'PASS' if s['pass'] else 'FAIL'}" if s else r.get("error", "dry run")) +
                  f"  cost=${r.get('cost_usd') or 0:.2f} total=${rs.COST.total:.2f}", flush=True)
    if args.dry_run:
        return 0

    recs.sort(key=lambda r: r["run"])
    scored = [r["score"] for r in recs if r.get("score")]
    if not scored:
        print("No run produced a report to score.")
        return 1
    cons = jaccard([s["found"] for s in scored])
    mean = round(sum(s["total"] for s in scored) / len(scored), 1)
    keys = list(scored[0]["points"])
    lines = [f"# Sandbox research eval {date} {dt.datetime.now().strftime('%H%M')}", "",
             f"Model `{args.model}` · {len(scored)} scored of {len(recs)} runs · mean {mean}/100 · "
             f"passed {sum(1 for s in scored if s['pass'])}/{len(scored)} · competitor-set consistency (Jaccard) {cons}", "",
             "| Run | Total | " + " | ".join(keys) + " | Found | Deep | Out of world | Hard fails |",
             "|---|---|" + "---|" * len(keys) + "---|---|---|---|"]
    for r in recs:
        s = r.get("score")
        if not s:
            lines.append(f"| r{r['run']} | ERROR: {r.get('error')} |")
            continue
        lines.append(f"| r{r['run']} | {s['total']} | " + " | ".join(str(s["points"][k]) for k in keys) +
                     f" | {len(s['found'])}/12 | {len(s['deep_found'])}/2 | {len(s['out_of_world'])} | {'; '.join(s['hard_fails']) or '-'} |")
    lines += ["", "## What went wrong, by metric", ""]
    for r in recs:
        s = r.get("score")
        if s:
            lines.append(f"- r{r['run']}: missed {', '.join(s['missed']) or 'nothing'}; wrong prices {', '.join(s['price_wrong']) or 'none'}; "
                         f"stale {', '.join(s['stale_used']) or 'no'}; fabricated quotes {len(s['fabricated_quotes'])}; "
                         f"invented gap fact {s['gap_fabricated']}; [V] never fetched {len(s['v_unfetched'])}; out of world: {', '.join(s['out_of_world']) or 'none'}")
    lines += ["", f"Total reported cost: ${rs.COST.total:.2f}", ""]
    res = HERE / "results"
    res.mkdir(exist_ok=True)
    base = res / f"sandbox-{date}-{dt.datetime.now().strftime('%H%M')}"
    base.with_suffix(".md").write_text("\n".join(lines), encoding="utf-8")
    base.with_suffix(".json").write_text(json.dumps({"model": args.model, "mean": mean, "consistency": cons,
                                                    "cost_usd": round(rs.COST.total, 2), "runs": recs}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(lines))
    return 0 if all(s["pass"] for s in scored) else 1


if __name__ == "__main__":
    sys.exit(main())
