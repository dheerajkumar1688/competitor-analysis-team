# Workflows (W1–W6)

Every workflow starts with the **universal gate, T1 Scope Lock** (see `tools.md`), even when the table below doesn't repeat it. State the workflow selected and why in one line before starting.

**Quality gates.** Every workflow also runs the checkpoints in `guardrails.md` using T19: **Gate 0** after T1, **Gate A** after A1, **Gate B** after each of A2–A7, **Gate C** after A8, **Gate D** before delivery. Which gates apply to which workflow is in the "Workflow coverage" table there. A workflow with fewer agents simply skips the checkpoints for agents it does not run.

---

## W1 — Full market entry analysis
**Entry trigger:** "Should I start X", "who are my competitors", full go/no-go · **Agents:** A1–A9 · **Output:** 11-section report + wedge + 90-day plan

**Steps**

1. T1 Scope Lock. Do not proceed on a scope you had to guess at more than 2 of the 6 inputs — ask. **Gate 0** (GI1–GI5).
2. A1 Cartographer → Competitor Universe Table.
   **Gate:** if A1 returns zero entrants, apply the Standing Rule (SKILL.md) before continuing — determine which of the three explanations holds and state it. Do not silently proceed to A2 with an empty universe. **Gate A** (GC1–GC4) must pass or be repaired before A2–A7 start, since they all build on A1's universe.
3. A2 Teardown Engineer → Comparison Matrix, scoped to A1's Tier 1–2 (+ close Tier 3) entrants.
4. A3 Price & Margin Analyst → Price Ladder, floor prices, unit economics.
5. A4 Channel Operative → Channel Map & Gate Register.
6. A5 Customer Voice → Unmet-Need Ledger.
7. A6 Moat Assessor → Defensibility Scorecard.
8. A7 Regulatory & Supply Analyst → Entry-Barrier Register.

   Steps 3–8 may run in any order or in parallel — none depends on another's output, only on A1's universe. **Gate B** runs on each as it returns (that agent's GC gates, plus GI3 on anything it retrieved); an agent whose output fails is repaired before A8 reads it.
9. A8 Red Team → reads all of A1–A7's outputs, produces the kill-shot memo. **Gate C** (GC17, GC18): the memo must be well-formed and grounded before A9 sees it. A9's failure mode is softening an unwelcome memo, so the memo is proven intact first.
10. A9 Wedge Synthesist → CPI, three wedge cards, chosen wedge, 90-day plan, full report assembly (T16).
    **Gate:** if A8's memo argues the chosen wedge is fatal, A9 must either pick a different candidate or explicitly justify proceeding (see A9's failure mode in `agents.md`) — do not assemble a report that silently ignores its own red team.
11. **Gate D.** Run T19 on the assembled report: GC19–GC23, all GX, all GD, including `check_report.py --final` and the GD6 citation spot-check (`python evals/verify_citations.py <report>`; a MISS sends that agent back to re-verify all its `[V]` tags). Repair at the owning agent (max two rounds), attach the Gate Report and Confidence rating.

**Exit criteria.** T16-assembled document delivered as a document/artifact (Standing Rule: not chat text for anything this size), with a named wedge, dated 90-day plan, and a Gate Report with a Confidence rating. A report with no named wedge, a wedge with no kill criteria, or no Gate Report, is not done.

**Failure handling.** If live research (T17) is unavailable partway through, don't silently downgrade — flag it once at the point it's discovered and tag everything downstream accordingly. If a gate failure survives two repair rounds, ship with the *Unresolved gate failures* box, a "Provisional:" verdict and Low confidence (see `guardrails.md`); a safety-gate failure (GI3, GI4, GD9) is never shipped unresolved.

---

## W2 — Rapid gut-check
**Entry trigger:** "Is this market too crowded", user wants a fast read before committing to a full run · **Agents:** A1, A3, A8, A9 · **Output:** 2-page verdict, top 5 competitors

**Steps**

1. T1 Scope Lock — lighter pass, still get all 6 inputs but accept terser answers and ask at most one clarifying question total.
2. A1 Cartographer, `quick` depth (5 competitors, sweep can stop earlier per T2's diminishing-returns rule).
3. A3 Price & Margin Analyst — Price Ladder only; skip the full Unit Economics Block unless a price point looks viable enough to be worth costing.
4. A8 Red Team — reads A1 and A3 output only (no A2/A4–A7 to read, since they weren't run); kill-shot memo scoped to pricing and crowding risk specifically.
5. A9 Wedge Synthesist — skip full CPI scoring (insufficient inputs for T12's moat/barrier axes); give a directional verdict instead: proceed to W1, proceed directly, or stop here.

**Exit criteria.** Two pages: top 5 competitors named, price band, one-paragraph verdict, and an explicit recommendation on whether this merits a full W1 run.

**Failure handling.** If the gut-check surfaces something that clearly needs A6 (Moat) or A7 (Regulatory) — e.g., a licensing wall or a dominant incumbent moat — say so explicitly and recommend escalating to W1 rather than forcing a verdict past the available inputs.

---

## W3 — Single-competitor dossier
**Entry trigger:** "Tell me everything about \<company\>" · **Agents:** A2, A3, A4, A6 · **Output:** One dossier, sourced

**Steps**

1. T1 Scope Lock, reduced — the "venture" input becomes "why we care about this competitor" (are we entering their market, benchmarking against them, evaluating them as an acquisition/partner target); still lock geography and buyer type since specs and pricing vary by market.
2. A2 Teardown Engineer → spec teardown for this one company (T4 collapses to a single-competitor profile rather than a comparison table).
3. A3 Price & Margin Analyst → price ladder position + floor estimate for this company specifically.
4. A4 Channel Operative → this company's channel presence.
5. A6 Moat Assessor → this company's defensibility score.
6. Assemble via T18 Competitor Dossier format.

**Exit criteria.** T18-formatted dossier, all seven sections populated or explicitly marked "insufficient public information" where research genuinely dead-ends.

**Failure handling.** If the company is private with very little public data, say so upfront rather than filling sections with inference disguised as fact — tag heavily with `[E]`/`[A]` and note what a founder would need to pay for (e.g., industry report, customer interviews) to firm this up.

---

## W4 — Price & positioning benchmark
**Entry trigger:** "What should I charge", "am I priced right" · **Agents:** A2, A3, A5 · **Output:** Price ladder + our viable price

**Steps**

1. T1 Scope Lock — SKU scope must be tight enough that "price" means one comparable thing across competitors.
2. A2 Teardown Engineer → spec teardown, but only deep enough to confirm which competitors are truly comparable (a price comparison against a non-comparable spec is meaningless).
3. A3 Price & Margin Analyst → full Price Ladder, Floor-Price Estimator, Unit Economics Block at 3+ candidate price points.
4. A5 Customer Voice → price-sensitivity evidence specifically: what triggers price-based switching, what buyers say about value at different tiers.
5. Synthesize (no A9 dispatch — this workflow ends at a pricing recommendation, not a full wedge).

**Exit criteria.** Price ladder with our proposed position marked, stated viable price range (not a single number — a range with the reasoning for the top and bottom bound), and unit economics confirming the range clears breakeven.

**Failure handling.** If A3's floor-price estimate makes every viable-margin price point uncompetitive against the ladder, say that plainly — "there is no price at which this clears margin and stays competitive" is a valid, important output, not a failure to find an answer.

---

## W5 — Wedge re-run
**Entry trigger:** Scope changed, or user rejects the recommended wedge from a prior W1 run · **Agents:** A8, A9 on existing findings · **Output:** New wedge, no re-research

**Steps**

1. Confirm what changed — either the scope (re-check against the original T1 lock and note deltas) or simply that the user wants different wedge candidates from the same research.
2. If scope changed in a way that invalidates prior research (different geography, different SKU, different buyer), this is not W5 — escalate to W1 or W6 instead and say so.
3. A9 Wedge Synthesist re-drafts wedge candidates (T14) from the existing A1–A7 findings, exploring different segments/channels/spec axes than the original three.
4. A8 Red Team re-runs the kill-shot memo against the new candidates specifically.
5. A9 finalizes new pick, new 90-day plan (T15).

**Exit criteria.** New wedge card + 90-day plan, explicitly referencing which prior finding it draws on (no new research performed, so every claim should trace back to the original report).

**Failure handling.** If A9 finds it cannot produce a genuinely different, defensible wedge from the existing research, say so — that's a signal the original research was too narrow and a partial W1 re-run (targeted at the specific agents whose findings are thin) is needed instead of forcing a weak alternative.

---

## W6 — Refresh
**Entry trigger:** "What's changed since last time" · **Agents:** A1 delta sweep, then affected agents · **Output:** Change log + revised verdict

**Steps**

1. Re-confirm the locked scope from the prior report is still current; if the founder's situation changed (capital, timeline, unfair advantage), treat that as a scope change and note it.
2. A1 Cartographer runs a delta sweep: same Five-Tier Sweep, but framed as "what's new or changed" against the prior Competitor Universe Table — new entrants, exits, tier shifts (a Tier 3 adjacent player that launched a competing product, moving to Tier 1).
3. For each material change A1 surfaces, dispatch only the affected agent(s) — a new entrant triggers A2/A3 for that entrant; a price move triggers A3; a channel shift triggers A4; a new regulation triggers A7.
4. If any change is significant enough to threaten the standing wedge, dispatch A8 for a fresh kill-shot check and A9 to confirm or revise the wedge.

**Exit criteria.** A change log (what's new, what changed, what's gone, each with evidence) plus a revised verdict: wedge still holds / wedge needs adjustment / escalate to full W1.

**Failure handling.** Don't re-run agents whose findings haven't changed just for thoroughness — the point of W6 is cost-proportionate refresh. If more than half the agents end up needing re-dispatch, that's a sign enough has changed to warrant a full W1 instead; say so.
