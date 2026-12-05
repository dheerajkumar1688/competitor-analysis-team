#!/usr/bin/env python3
"""Tests for the hooks in .claude/hooks: proves the gates block what they claim to block and,
above all, that they fail CLOSED when the checker cannot run.

Each case feeds a hook the same JSON it receives from Claude Code and checks the exit code
(2 = block / hand the message back to Claude, 0 = allow).

Run:  python evals/test_hooks.py        (needs node, which the hooks themselves need)
"""
import html
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
HOOKS = HERE.parent / ".claude" / "hooks"
GOOD = (HERE / "fixtures" / "good_report.md").read_text(encoding="utf-8")
A8 = (HERE / "fixtures" / "good_a8_memo.md").read_text(encoding="utf-8")


def hook(name, payload, env_extra=None):
    env = {**os.environ, **(env_extra or {})}
    r = subprocess.run(["node", str(HOOKS / name)], input=json.dumps(payload), capture_output=True,
                       text=True, encoding="utf-8", env=env, timeout=120)
    return r.returncode, r.stderr


def to_html(md):
    out = []
    for line in md.splitlines():
        if line.startswith("## "):
            out.append(f"<h2>{html.escape(line[3:], quote=False)}</h2>")
        elif line.strip():
            out.append(f"<p>{html.escape(line, quote=False)}</p>")
    return "<!doctype html><html><body>\n" + "\n".join(out) + "\n</body></html>"


def main():
    failures, total = 0, 0

    def expect(name, got, want, err="", must_contain=None):
        nonlocal failures, total
        total += 1
        ok = got == want and (must_contain is None or must_contain in err)
        if ok:
            print(f"ok    {name}")
        else:
            failures += 1
            print(f"FAIL  {name}: exit {got} (wanted {want})" +
                  (f", message lacked {must_contain!r}" if got == want and must_contain else "") +
                  (f"\n        {err.strip()[:300]}" if err else ""))

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        empty_ledger = td / "ledger-empty"
        empty_ledger.mkdir()
        env = {"LEDGER_DIR": str(empty_ledger)}

        def write_report(stem, text, memo=A8):
            p = td / f"{stem}.md"
            p.write_text(text, encoding="utf-8")
            if memo is not None:
                (td / f"{stem}.a8.md").write_text(memo, encoding="utf-8")
            return p

        good = write_report("good", GOOD)
        bad = write_report("bad", GOOD.replace("Yes, we can win", "Success is guaranteed"))
        plain = td / "notes.md"
        plain.write_text("# Notes\nNothing to see.\n", encoding="utf-8")

        # ---- report-gate.js (PostToolUse Write|Edit)
        w = lambda p: {"tool_name": "Write", "tool_input": {"file_path": str(p)}}  # noqa: E731
        c, e = hook("report-gate.js", w(good), env)
        expect("report-gate: clean full report passes", c, 0, e)
        c, e = hook("report-gate.js", w(bad), env)
        expect("report-gate: failing report is blocked", c, 2, e, "FAILED")
        c, e = hook("report-gate.js", w(plain), env)
        expect("report-gate: ordinary markdown is ignored", c, 0, e)
        c, e = hook("report-gate.js", {"tool_input": {}}, env)
        expect("report-gate: payload without a file is ignored", c, 0, e)
        c, e = hook("report-gate.js", w(good), {**env, "GATE_PYTHON": str(td / "no-such-python")})
        expect("report-gate: FAILS CLOSED when Python cannot run", c, 2, e, "COULD NOT RUN")
        c, e = hook("report-gate.js", w(good), {**env, "GATE_PYTHON": sys.executable})
        expect("report-gate: real Python still passes with GATE_PYTHON set", c, 0, e)

        # ---- artifact-gate.js (PreToolUse Artifact)
        art = lambda p, **kw: {"tool_name": "Artifact", "tool_input": {"file_path": str(p), **kw}}  # noqa: E731
        c, e = hook("artifact-gate.js", art(good), env)
        expect("artifact-gate: clean .md report publishes", c, 0, e)
        c, e = hook("artifact-gate.js", art(bad), env)
        expect("artifact-gate: failing .md report is blocked", c, 2, e, "FAILED")
        c, e = hook("artifact-gate.js", art(good), {**env, "GATE_PYTHON": str(td / "no-such-python")})
        expect("artifact-gate: FAILS CLOSED when Python cannot run", c, 2, e, "COULD NOT RUN")
        c, e = hook("artifact-gate.js", art(plain), env)
        expect("artifact-gate: non-report .md publishes", c, 0, e)

        (td / "good.html").write_text(to_html(GOOD), encoding="utf-8")
        c, e = hook("artifact-gate.js", art(td / "good.html"), env)
        expect("artifact-gate: HTML built from a gate-passed .md publishes", c, 0, e)

        lone = td / "lone"
        lone.mkdir()
        (lone / "report.html").write_text(to_html(GOOD), encoding="utf-8")
        c, e = hook("artifact-gate.js", art(lone / "report.html"), env)
        expect("artifact-gate: HTML report with no checked .md is blocked", c, 2, e, "no gate-checked")

        (td / "bad.html").write_text(to_html(GOOD.replace("Yes, we can win", "Success is guaranteed")), encoding="utf-8")
        c, e = hook("artifact-gate.js", art(td / "bad.html"), env)
        expect("artifact-gate: HTML whose .md fails the gate is blocked", c, 2, e, "fails Gate D")

        reworded = to_html(GOOD).replace("Yes, we can win, but only by", "We will certainly win, simply by")
        (td / "reworded.md").write_text(GOOD, encoding="utf-8")
        (td / "reworded.a8.md").write_text(A8, encoding="utf-8")
        (td / "reworded.html").write_text(reworded, encoding="utf-8")
        c, e = hook("artifact-gate.js", art(td / "reworded.html"), env)
        expect("artifact-gate: HTML that rewords the verdict is blocked", c, 2, e, "differs")

        w2 = td / "quick.html"
        w2.write_text("<html><body><h2>1. Locked scope</h2><p>Research mode: live</p><h2>2. Verdict</h2></body></html>",
                      encoding="utf-8")
        c, e = hook("artifact-gate.js", art(w2), env)
        expect("artifact-gate: short non-W1 HTML is not blocked", c, 0, e)
        c, e = hook("artifact-gate.js", {"tool_input": {"action": "list"}}, env)
        expect("artifact-gate: non-publish actions pass", c, 0, e)
        c, e = hook("artifact-gate.js", art(td / "good.md", asset=True), env)
        expect("artifact-gate: asset uploads pass", c, 0, e)

        # ---- source-ledger.js
        led = td / "ledger"
        lenv = {"LEDGER_DIR": str(led)}

        def entries():
            out = []
            for f in sorted(led.glob("*.jsonl")):
                out += [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines()]
            return out

        hook("source-ledger.js", {"tool_name": "WebFetch", "tool_input": {"url": "https://example.com/a"},
                                  "tool_response": "page a"}, lenv)
        hook("source-ledger.js", {"tool_name": "WebSearch", "tool_input": {"query": "groundnut oil Pune"},
                                  "tool_response": "results"}, lenv)
        es = entries()
        expect("ledger: WebFetch recorded as a fetch with its URL", (es[0]["type"], es[0]["url"]), ("fetch", "https://example.com/a"))
        expect("ledger: WebSearch recorded as a search with its query", (es[1]["type"], es[1]["query"]), ("search", "groundnut oil Pune"))

        hook("source-ledger.js", {"tool_name": "mcp__claude-in-chrome__navigate",
                                  "tool_input": {"url": "https://example.com/b", "tabId": 7}, "tool_response": "ok"}, lenv)
        es = entries()
        expect("ledger: Chrome navigate alone is not counted as a fetch", es[-1]["type"], "navigate")
        hook("source-ledger.js", {"tool_name": "mcp__claude-in-chrome__get_page_text",
                                  "tool_input": {"tabId": 7}, "tool_response": "full text of page b"}, lenv)
        es = entries()
        expect("ledger: Chrome page read is attributed to the navigated URL",
               (es[-1]["type"], es[-1]["url"], "full text" in es[-1]["content"]), ("fetch", "https://example.com/b", True))
        hook("source-ledger.js", {"tool_name": "mcp__claude-in-chrome__get_page_text",
                                  "tool_input": {"tabId": 99}, "tool_response": "text of an unknown tab"}, lenv)
        es = entries()
        expect("ledger: a Chrome read of an unknown tab proves no URL (fails closed)", es[-1]["url"], None)
        hook("source-ledger.js", {"tool_name": "mcp__claude-in-chrome__read_page",
                                  "tool_input": {"tabId": 99}, "tool_response": json.dumps({"url": "https://example.com/c", "tree": []})}, lenv)
        es = entries()
        expect("ledger: a Chrome read whose response names the URL is attributed to it", es[-1]["url"], "https://example.com/c")

    print(f"\n{total - failures}/{total} hook checks behave as documented")
    return 1 if failures else 0


if __name__ == "__main__":
    if not shutil.which("node"):
        print("node not found: the hooks need it, so they cannot be tested here")
        sys.exit(2)
    sys.exit(main())
