// PreToolUse on Artifact: SKILL.md says to deliver a report as a document or artifact, and an
// HTML artifact never passes through report-gate.js (which only sees Write|Edit of .md).
// This hook closes that route. Exit 2 blocks the publish and hands the reason to Claude.
//
//   .md   full report (Research mode + "## 11.")      -> run check_report.py --final now
//   .html full report (Research mode + a "11." head)  -> require a sibling <stem>.md that is a
//                                                        full report AND passes the gate, and whose
//                                                        executive verdict appears in the HTML
//   anything else (W2-W4 outputs, non-report pages, asset uploads, listings) -> allowed
//
// Residual risk, stated plainly: a report typed straight into chat is not a file, so no hook sees it.
const fs = require('fs');
const path = require('path');
const { isFullReport, runChecker, couldNotRunMessage } = require('./gate-lib');

const ENTITIES = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ' };

function htmlToText(html) {
  return html
    .replace(/<(script|style)[\s\S]*?<\/\1>/gi, ' ')
    .replace(/<\/(p|div|h[1-6]|li|tr|section|article|br)\s*>/gi, '\n')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&#x([0-9a-f]+);/gi, (_, h) => String.fromCodePoint(parseInt(h, 16)))
    .replace(/&#(\d+);/g, (_, n) => String.fromCodePoint(parseInt(n, 10)))
    .replace(/&([a-z]+);/gi, (m, n) => ENTITIES[n.toLowerCase()] || m);
}

function squash(s) { return s.replace(/[*_`>#|]/g, ' ').replace(/\s+/g, ' ').trim().toLowerCase(); }

function verdictOf(md) {
  const m = md.match(/^##\s*2\.[^\n]*\n([\s\S]*?)(?=^##\s)/m);
  if (!m) return '';
  const para = m[1].split(/\n\s*\n/).map(p => p.trim()).find(p => p && !p.startsWith('>'));
  return para ? squash(para).slice(0, 100) : '';
}

function block(msg) { process.stderr.write(msg + '\n'); process.exit(2); }

let d = '';
process.stdin.on('data', c => d += c);
process.stdin.on('end', () => {
  let input;
  try { input = (JSON.parse(d).tool_input) || {}; } catch (e) { process.exit(0); }
  const action = input.action || 'publish';
  if (action !== 'publish' || input.asset || input.type_url || !input.file_path) process.exit(0);

  const file = input.file_path;
  const ext = path.extname(file).toLowerCase();
  let text;
  try { text = fs.readFileSync(file, 'utf8'); } catch (e) { process.exit(0); }

  if (ext === '.md') {
    if (!isFullReport(text) || file.endsWith('.a8.md')) process.exit(0);
    const r = runChecker(file, text);
    if (!r.ran) block(couldNotRunMessage(file, r));
    if (r.status === 1) block('Report gate (T19) FAILED for ' + file + ' at publish. Repair, then publish again.\n\n' + r.stdout);
    process.exit(0);
  }

  if (ext === '.html' || ext === '.htm') {
    const plain = htmlToText(text);
    const full = /research mode\s*:/i.test(plain) && /(^|\n)\s*(?:##\s*)?11\.\s+\S/.test(plain);
    if (!full) process.exit(0);

    const md = file.replace(/\.[^.\\/]+$/, '.md');
    let mdText;
    try { mdText = fs.readFileSync(md, 'utf8'); } catch (e) { mdText = null; }
    if (mdText === null || !isFullReport(mdText)) {
      block('Publish blocked: ' + file + ' is a full competitor report in HTML, but there is no gate-checked ' +
        'Markdown report next to it (' + md + '). Render the report with scripts/render_report.py, write the .md ' +
        'so Gate D (T19) runs on it, then build the HTML from that file and publish again.');
    }
    const r = runChecker(md, mdText);
    if (!r.ran) block(couldNotRunMessage(md, r));
    if (r.status === 1) block('Publish blocked: the Markdown report ' + md + ' fails Gate D. Repair it first.\n\n' + r.stdout);
    const v = verdictOf(mdText);
    if (v && !squash(plain).includes(v)) {
      block('Publish blocked: the executive verdict in ' + file + ' differs from the gate-checked verdict in ' + md +
        '. The HTML may not re-word the verdict; rebuild it from the Markdown.');
    }
  }
  process.exit(0);
});
