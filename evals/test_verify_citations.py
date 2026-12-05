#!/usr/bin/env python3
"""Tests for verify_citations.py (GD6) against a local HTTP server: no internet, no real sites.

Run:  python evals/test_verify_citations.py        (exit 0 = behaves as documented)
"""
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import verify_citations as vc  # noqa: E402

PAD = " The page continues with ordinary text about oils, bottles, delivery areas and company history. " * 8


def page(body):
    return f"<html><head><script>var secret='Rs. 999';</script></head><body><p>{body}</p><p>{PAD}</p></body></html>"


ROUTES = {
    "/ok": ("text/html", page("Gold Kernel 1 L bottle now Rs. 469.00 per litre. We are the cheapest branded groundnut oil in Pune. "
                              "Annual revenue Rs 300 crore.")),
    "/wrong": ("text/html", page("Gold Kernel 1 L bottle now Rs. 999 per litre.")),
    "/partial": ("text/html", page("Gold Kernel 1 L bottle now Rs. 469 per litre.")),
    "/thin": ("text/html", "<html><body><div id=app></div><script>render()</script></body></html>"),
    "/pdf": ("application/pdf", "%PDF-1.4 binary"),
}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/ok")
            self.end_headers()
            return
        if self.path not in ROUTES:
            self.send_response(404)
            self.end_headers()
            return
        ctype, body = ROUTES[self.path]
        data = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def report(base, rows, wedge_extra=""):
    """Minimal report: only the headings and [V] lines the selector reads."""
    price = "\n".join(f"| {n} | ₹{p} | per litre | {path_} | 2026-10-12 | [V] {base}{path_} |"
                      for n, p, path_ in rows)
    return f"""# Test report
Research mode: live (retrieved 2026-11-02)

## 1. Locked scope
- Venture: test.

## 2. Executive verdict
Yes. [E]

## 3. Competitor universe
| Name | Tier | Evidence |
|---|---|---|
| Gold | 1 | [V] {base}/ok 2026-10-12 |

## 5. Price and unit economics
| Competitor | Price | Unit | x | As-of | Evidence |
|---|---|---|---|---|---|
{price}

## 11. Wedge and plan
Chosen wedge relies on {base}/pdf {wedge_extra}
"""


def main():
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    failures, total = 0, 0

    def expect(name, got, want):
        nonlocal failures, total
        total += 1
        if got == want:
            print(f"ok    {name}")
        else:
            failures += 1
            print(f"FAIL  {name}: got {got!r}, wanted {want!r}")

    def status_of(rows, **kw):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r.md"
            p.write_text(report(base, rows), encoding="utf-8")
            res = vc.run(p, kw.get("per_section", 10), kw.get("take_all", False), 5.0, kw.get("allow_local", True))
        return {r["url"].replace(base, ""): r["status"] for r in res if r["section"] == "price"}

    got = status_of([("Gold", 469, "/ok"), ("Bad", 469, "/wrong"), ("Half", 469, "/partial"),
                     ("Thin", 469, "/thin"), ("Gone", 469, "/missing"), ("Pdf", 469, "/pdf"),
                     ("Redir", 469, "/redirect")])
    expect("figures on the page -> SUPPORTED", got["/ok"], "SUPPORTED")
    expect("figure only inside a <script> is not on the page -> MISS", got["/wrong"], "MISS")
    expect("a line with one figure, found -> SUPPORTED", got["/partial"], "SUPPORTED")
    expect("JavaScript-rendered shell -> UNVERIFIABLE", got["/thin"], "UNVERIFIABLE")
    expect("404 -> UNVERIFIABLE, never a pass", got["/missing"], "UNVERIFIABLE")
    expect("non-text content type -> UNVERIFIABLE", got["/pdf"], "UNVERIFIABLE")
    expect("redirect is followed", got["/redirect"], "SUPPORTED")

    # quotes and partial figures need richer lines than the price-table helper builds
    line_quote = 'Kolhapur | ₹469 | "cheapest branded groundnut oil in Pune" | [V] x 2026-10-12'
    line_missing_quote = 'Kolhapur | ₹469 | "the cheapest oil anywhere on earth today" | [V] x 2026-10-12'
    line_partial = "Gold | ₹469 | ₹420 floor | [V] x 2026-10-12"
    ok_page = ROUTES["/ok"][1]
    expect("quoted phrase present -> SUPPORTED", vc.judge(line_quote, ok_page)[0], "SUPPORTED")
    expect("quoted phrase absent -> MISS", vc.judge(line_missing_quote, ok_page)[0], "MISS")
    expect("one of two figures found -> PARTIAL (a human should look, not a miss)", vc.judge(line_partial, ROUTES["/partial"][1])[0], "PARTIAL")
    expect("line with no figure or quote -> UNVERIFIABLE", vc.judge("Gold | Tier 1 | [V] x 2026-10-12", ok_page)[0], "UNVERIFIABLE")
    expect("date and URL digits are not treated as figures",
           vc.claims("| ₹469 | 2026-10-12 | [V] https://e.com/p/5551234 2026-10-12")[1], ["469"])
    expect("thousands separators are ignored", vc.has_figure("price Rs. 1,469 only", "1469"), True)
    expect("trailing zeros do not matter (59.90 vs 59.9)", vc.has_figure("now 59.9 only", "59.90"), True)
    expect("100.00 matches 100", vc.has_figure("costs 100 rupees", "100.00"), True)
    expect("a longer number does not match a shorter one", vc.has_figure("order 14690 units", "469"), False)

    # attribution: a row citing several sources holds each URL only to its own cell and clause
    row = ("| Channel | 80-85% via own D2C website [V] https://a.example/x (2026-11-16); 2,500+ outlets, same source | "
           "Omnichannel retail [V] https://b.example/y (2026-11-16) | Listing fee plus 25-35% margin [E] | "
           "2,500+ outlets [V] https://a.example/x (2026-11-16); ITC backing, Rs 200 crore [V] https://b.example/y (2026-11-16) |")
    a, b = vc.claims(vc.claim_text(row, "https://a.example/x")), vc.claims(vc.claim_text(row, "https://b.example/y"))
    expect("multi-URL row: URL a is held to its own clause only (range '80-85%' yields 85)", sorted(a[1]), ["85"])
    expect("multi-URL row: URL b is not held to a's figures or to the [E] one", sorted(b[1]), ["200"])
    single = "| Gold | ₹469 | per litre | Margin 25-35% [E] | [V] https://a.example/x 2026-10-12 |"
    expect("single-URL line: [E] figures are skipped, the [V] figure is kept", vc.claims(vc.claim_text(single, "https://a.example/x"))[1], ["469"])

    # selection: per-section cap, and the URL the wedge section leans on goes first
    rows = [(f"C{i}", 469, f"/ok?n={i}") for i in range(5)] + [("Lean", 469, "/pdf")]
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "r.md"
        p.write_text(report(base, rows), encoding="utf-8")
        res = vc.run(p, 3, False, 5.0, True)
    price = [r for r in res if r["section"] == "price"]
    expect("at most --per-section citations per section", len(price), 3)
    expect("a URL the wedge leans on is checked first", price[0]["url"].endswith("/pdf"), True)
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "r.md"
        p.write_text(report(base, rows), encoding="utf-8")
        again = vc.run(p, 3, False, 5.0, True)
    expect("selection is deterministic", [r["url"] for r in again], [r["url"] for r in res])

    # SSRF guard: a report may carry a URL aimed at the reader's own machine/network
    got = status_of([("Local", 469, "/ok")], allow_local=False)
    expect("loopback host is refused without --allow-local", got["/ok"], "UNVERIFIABLE")
    expect("file:// URLs are never fetched",
           _raises(vc.Blocked, lambda: vc.fetch_text("file:///etc/passwd", 2, True)), True)

    # CLI contract
    with tempfile.TemporaryDirectory() as d:
        good, bad = Path(d) / "good.md", Path(d) / "bad.md"
        good.write_text(report(base, [("Gold", 469, "/ok")]), encoding="utf-8")
        bad.write_text(report(base, [("Bad", 469, "/wrong")]), encoding="utf-8")
        run = lambda p, *a: subprocess.run([sys.executable, str(HERE / "verify_citations.py"), str(p), "--allow-local", *a],  # noqa: E731
                                           capture_output=True, text=True, encoding="utf-8")
        expect("CLI exits 0 when no citation is a miss", run(good).returncode, 0)
        r = run(bad)
        expect("CLI exits 1 on a MISS and names the agent to re-verify", (r.returncode, "A3" in r.stdout), (1, True))
        unv = Path(d) / "unv.md"
        unv.write_text(report(base, [("Pdf", 469, "/pdf")]), encoding="utf-8")
        expect("UNVERIFIABLE passes by default", run(unv).returncode, 0)
        expect("UNVERIFIABLE fails under --strict", run(unv, "--strict").returncode, 1)
        expect("missing report -> exit 2", run(Path(d) / "nope.md").returncode, 2)

    srv.shutdown()
    print(f"\n{total - failures}/{total} citation checks behave as documented")
    return 1 if failures else 0


def _raises(exc, fn):
    try:
        fn()
    except exc:
        return True
    except Exception:
        return False
    return False


if __name__ == "__main__":
    sys.exit(main())
