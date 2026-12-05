// PostToolUse on Write|Edit: when a full report (has a "Research mode:" header and a
// "## 11." section) is written, run evals/check_report.py --final against it and the
// day's source ledger. On any FAIL exit 2 so the findings go back to Claude to repair.
// Fail-closed: if the checker itself cannot run, exit 2 as well (see gate-lib.js).
const fs = require('fs');
const { isFullReport, runChecker, couldNotRunMessage } = require('./gate-lib');

let d = '';
process.stdin.on('data', c => d += c);
process.stdin.on('end', () => {
  let file;
  try {
    const j = JSON.parse(d);
    file = (j.tool_input && j.tool_input.file_path) || (j.tool_response && j.tool_response.filePath);
  } catch (e) { process.exit(0); } // not our payload; nothing to gate
  if (!file || !file.endsWith('.md') || file.endsWith('.a8.md')) process.exit(0);
  const norm = file.replace(/\\/g, '/');
  if (norm.includes('/evals/fixtures/')) process.exit(0); // test fixtures are checked by test_checker.py

  let text;
  try { text = fs.readFileSync(file, 'utf8'); } catch (e) { process.exit(0); }
  if (!isFullReport(text)) process.exit(0);

  const r = runChecker(file, text);
  if (!r.ran) {
    process.stderr.write(couldNotRunMessage(file, r));
    process.exit(2);
  }
  if (r.status === 1) {
    process.stderr.write('Report gate (T19) FAILED for ' + file + '. Repair each FAIL at the owning agent, then rewrite the file.\n\n' + r.stdout);
    process.exit(2);
  }
  process.exit(0);
});
