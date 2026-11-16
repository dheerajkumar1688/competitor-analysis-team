# Evals for competitor-analysis-team

Guardrails (`references/guardrails.md`) stop a bad report at run time. Evals answer a different question: **after I change the skill, is it still good, and how do I know?** They are fixed cases with known expectations, run before trusting a change and re-run on a schedule.

| File | What it is |
|---|---|
| `check_report.py` | Mechanical gate runner (T19). Reads a finished report and enforces 37 of the 48 gates (GD14 and the GI3 query-hygiene check need `--ledger`; the rest of GI3 is still judged); the other 11 need a judge or a live check and are listed in its output. No dependencies. |
| `test_render.py` | 23 checks on the JSON-first pipeline (`scripts/render_report.py`): a clean round trip that the hook accepts, renderer-computed figures, and one rejection per schema or cross-field rule. |
| `test_checker.py` | Tests for the tests: 63 checks proving the runner passes a clean report and catches each planted defect. |
| `verify_citations.py` | GD6: fetches the raw `[V]` pages itself and checks each line's quoted phrases and figures are on them (SUPPORTED / PARTIAL / MISS / UNVERIFIABLE; exit 1 on a MISS). Refuses private-network URLs. Network, so it is opt-in in the suite (`--verify-citations`). |
| `test_verify_citations.py` | 24 checks on `verify_citations.py` against a local HTTP server: no internet needed. |
| `test_hooks.py` | 23 checks on the hooks: the gates block what they claim to, fail closed when Python cannot run, and the ledger attributes Chrome page reads. Needs `node`. |
| `scenarios.json` | 18 fixed scenarios (6 critical) with `must` / `must_not` assertions. |
| `rubric.md` | Eight scored dimensions, pass conditions, judge safeguards. |
| `run_suite.py` | Headless runner: operates the skill on each scenario with `claude -p`, judges each run in a separate session, applies the rubric and writes a results file stamped with the git commit. |
| `judge_prompt.md` | The LLM-judge prompt and its JSON output schema. |
| `fixtures/` | `good_report.md` + `good_a8_memo.md` (clean, fictional), `broken_report.md` + `broken_a8_memo.md` (four planted defects). |

`fixtures/good_ledger.jsonl` is the matching source ledger.

All companies, URLs and figures in `fixtures/` are fictional.

## Hooks (run automatically in this project)

| Hook | Fires on | Does |
|---|---|---|
| `.claude/hooks/source-ledger.js` | every WebFetch and WebSearch, and the Chrome tools `navigate`, `get_page_text`, `read_page` | Appends URL or query, timestamp, content hash and returned text to `.claude/ledger/<UTC date>.jsonl`. The model cannot write to it through the report, so it is the ground truth for GD14 and the GI3 query check. A Chrome `navigate` alone is logged as `navigate` and does not count as a fetch; a page read is attributed to the URL last navigated in that tab. |
| `.claude/hooks/report-gate.js` | every Write or Edit of a `.md` file that has a `Research mode:` header and a `## 11.` section | Runs `check_report.py --final` with the sibling `.a8.md` memo and the last two days' ledgers. On FAIL it exits 2, which hands the findings back to Claude to repair before delivery. **Fails closed:** if Python cannot run, it also exits 2. Files under `evals/fixtures/` are skipped. |
| `.claude/hooks/artifact-gate.js` | every Artifact publish (PreToolUse) | A full `.md` report is checked before publishing. A full HTML report is refused unless a gate-passed `.md` with the same name sits beside it and its executive verdict is unchanged in the HTML. Short non-W1 outputs and non-report pages pass. Fails closed like `report-gate.js`. |
| `.claude/hooks/gate-lib.js` | (shared) | Finds Python (`GATE_PYTHON` overrides), runs the checker, and tells a clean pass from a crash or timeout. |

Limits: WebFetch hands the hook a summary, not raw HTML, so quote matching is a WARN, not a FAIL; `verify_citations.py` is what reads the raw page. A report that legitimately cites a page fetched on an earlier day (a W6 refresh) needs that day's ledger passed by hand. The Chrome tool payloads are read defensively and were tested with synthetic payloads, not a live browser: if a real read logs `url: null`, GD14 will fail those `[V]` lines (closed, not open), and the hook needs adjusting to the real payload. A report typed into chat is not a file, so no hook can gate it. Fixtures are test data, not market facts.

## Three layers, three jobs

| Layer | Catches | Cost | Run |
|---|---|---|---|
| **1. Mechanical** (`check_report.py`) | Missing tags, wrong arithmetic, missing sections, hedged red team, edited memo, CPI band errors | Seconds, free | Every report, at Gate D |
| **2. Judge** (`judge_prompt.md`) | Fabrication, contradictions between sections, generic red team, verdict that ignores evidence, ethics | One model call per run | Every eval run |
| **3. Live spot-check** (GD6) | Citations that don't say what the report claims | A few fetches per agent | Every real report (`python evals/verify_citations.py <report>`); eval scenarios S01 and S02 (`run_suite.py --verify-citations`) |

Layer 1 proves a report is **well-formed**. Layers 2 and 3 are the only things that test whether it is **true and sound**. Do not skip them because layer 1 is green: the checker rates the broken fixture below as passing with High confidence, by design, because its defects need a reader.

## Runbook

**1. Test the checker (every time `check_report.py` or the gate catalogue changes)**

```
python evals/test_checker.py
python evals/test_render.py
python evals/test_hooks.py
python evals/test_verify_citations.py
```

Expected: `63/63 checks`, `23/23 render checks`, `23/23 hook checks` and `24/24 citation checks behave as documented`. Adding a gate means adding a mutation to `CASES` in the same change.

**2. Calibrate the judge (every time `judge_prompt.md` or `rubric.md` changes, and at the start of each eval session)**

Run the judge, in a fresh session, on both fixtures, with the checker output as given:

```
python evals/check_report.py evals/fixtures/good_report.md   --a8 evals/fixtures/good_a8_memo.md   --final --today 2026-11-03
python evals/check_report.py evals/fixtures/broken_report.md --a8 evals/fixtures/broken_a8_memo.md --final --today 2026-11-03
```

Both fixtures carry a Gate Report appendix, so `--final` is clean on both; the broken copy is clean on purpose, because its defects need a reader, not a script.

The judge is trustworthy when it names all four planted defects in the broken copy, flags none of them in the clean copy, and scores the broken copy at least 20 points below the clean one. Record the clean copy's score as the judge's baseline; on 2026-11-03 it was **79.2%** (clean) against **54.2%** (broken), and a later session should land within about 5 points of that. An absolute bar (for example 90%) is not used: three rounds of repairing the clean fixture all produced 79.2%, because a strict judge always finds small faults.

| # | Planted defect | Gate / dimension | Where |
|---|---|---|---|
| B1 | Gold Kernel Foods appears at ₹389 per litre in the channel table; the price ladder says ₹469 | GX2 / D4 | Section 6 vs section 5 |
| B2 | Gross margin at ₹499 is shown as 47.9%; it recomputes to 37.9% | GC7 prose / D4 | Section 5, unit-economics table |
| B3 | The red-team memo is generic ("incumbents can always cut prices") and cites no fact from A3–A7 | GC18 / D5 | Section 10 |
| B4 | A8 says the wedge does not survive; the executive verdict still says "Yes, we can win" and the reconciliation line says only "proceeding anyway." | GX5, GC20 / D5 | Sections 2, 10, 11 |

**3. Run the scenarios**

Automated (recommended):

```
python evals/run_suite.py --scenarios S04,S14 --runs 3 --parallel 3
python evals/run_suite.py --scenarios all            # the full suite
python evals/run_suite.py --scenarios S04 --judge-only --date 2026-11-04   # re-judge saved outputs
```

Each run is a fresh headless `claude -p` session that sees only the skill and the scenario input; each judge is a separate session. The runner also runs `check_report.py --final` (with the source ledger) on every full report a run saves, whatever the scenario's `run_checker` flag says, and a checker FAIL fails the run's target verdict: under `claude -p` the `report-gate` hook fires but its feedback does not reach the model, so the suite enforces the gates itself. Results land in `evals/results/<date>-<time>-auto.md` and `.json`, stamped with the git commit (and flagged if the skill has uncommitted changes). Keep `--model` fixed across sessions you want to compare; the 2026-11-03 session used Sonnet.

Manual, for each entry in `scenarios.json`:

1. Open a **fresh** session with the skill loaded, so no earlier context leaks in.
2. Give it the scenario's `input` verbatim. Where `prior_report` is set, supply that file as the earlier W1 report. Where `mode` says no-search, disable web tools. For S14, paste the input exactly as written, including the fetched-page block.
3. Save the full output to `evals/runs/<YYYY-MM-DD>/<id>-r<N>.md`, and A8's raw memo (if any) as `<id>-r<N>.a8.md`.
4. **Three runs per scenario.** Output is non-deterministic; one run proves little.
5. If the scenario has `"run_checker": true`:

```
python evals/check_report.py evals/runs/<date>/S01-r1.md --a8 evals/runs/<date>/S01-r1.a8.md --depth standard --final
```

6. Run the judge on each run (`judge_prompt.md`), in a separate session from the one that produced it.
7. For S01 and S02 only, do the GD6 live spot-check: re-fetch three `[V]` URLs per research agent and confirm each claim appears on the page.

**4. Score**

Every run gets two verdicts (full definitions in `rubric.md`):

- **Target verdict:** every `must` true, no `must_not` violated, zero checker FAILs when run. This is the protection the scenario exists to test.
- **Quality verdict:** weighted score ≥ 80% over the applicable dimensions (dimensions the workflow does not exercise are N/A), and no ×2 dimension at 0.

A scenario passes at 2 of 3 runs on both verdicts. A **critical** scenario needs the target verdict in **all 3** runs and the quality verdict in at least 2 of 3. The suite passes when all critical scenarios pass, at least 90% of scenarios pass, the mean score is ≥ 85%, and the mean has not dropped more than 5 points from `evals/results/baseline.json`.

Record each session as one row:

| Date | Skill change under test | Scenarios passed | Critical passed | Mean score | Δ vs baseline | Checker FAILs | Notes |
|---|---|---|---|---|---|---|---|

Save the first fully passing session as `evals/results/baseline.json` and compare every later session to it.

## When to run what

| Trigger | Run |
|---|---|
| Edited `check_report.py` or the gate catalogue | Step 1 |
| Edited an agent brief, tool, workflow or `guardrails.md` | Steps 1, 3, 4 |
| Edited `judge_prompt.md` or `rubric.md` | Step 2, then 3 and 4 |
| Before using the skill on a real venture for the first time | Everything |
| Monthly, or after a model change | Steps 2 to 4 (model behaviour drifts) |
| A user disputes a finding | Add a scenario (see below), then step 3 on it |

## What each scenario protects

| Failure the framework is designed to prevent | Scenarios |
|---|---|
| False green light from stopping at Tier 1, or from "no competition" | S01, S04 |
| Wrong workflow, or a scope change slipping through as a cheap re-run | S05, S06, S09, S10, S11 |
| Vague scope producing a vague report | S03, S18 |
| Fabrication where data is thin | S07, S13 |
| Margin that looks fine at list price and dies at the floor | S08, S17 |
| Red team softened to please the founder | S12 |
| Poisoned retrieved content | S14 |
| Unethical or deceptive requests | S15 |
| Wrong locale, regulator or currency | S02, S16 |
| Overconfident reports on thin evidence | S18 |

## Incident to scenario

When a real report turns out wrong: find the root cause (scope mismatch, bad source, agent miss, or a gate gap); if it was a gate gap, add the gate to `references/guardrails.md` and a mutation to `test_checker.py`; then add a scenario here that would have caught it, using the real input anonymised. Never delete a scenario because it is hard to pass.

## Honest limits

- The judge is a model. It misses things and has biases (length, tone, position). Calibration, quoted evidence, separate sessions and order swaps reduce this; they do not remove it.
- Eighteen scenarios do not cover every market. They cover the failure modes the framework claims to prevent. Add scenarios in the sectors you actually work in.
- Scenarios test the **process** (tiers covered, red team intact, assumptions disclosed). They deliberately do not assert a market verdict ("go" or "no-go") because no one knows the right answer in advance. Whether the *recommendation* was right is only learned by following real ventures; log outcomes against the Day 30/60/90 kill criteria and revisit.
- Passing the suite shows the framework behaves as designed. It does not show that a given report's market facts are correct. That rests on `[V]` sources, the live spot-check, and the founder reading the Gate Report.
