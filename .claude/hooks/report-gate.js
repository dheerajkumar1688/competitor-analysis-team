// PostToolUse on Write|Edit: when a full report (has a "Research mode:" header and a
// "## 11." section) is written, run evals/check_report.py --final against it and the
// day's source ledger. On any FAIL, exit 2 so the findings go back to Claude to repair.
const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');

let d = '';
process.stdin.on('data', c => d += c);
process.stdin.on('end', () => {
  let file;
  try {
    const j = JSON.parse(d);
    file = (j.tool_input && j.tool_input.file_path) || (j.tool_response && j.tool_response.filePath);
  } catch (e) { process.exit(0); }
  if (!file || !file.endsWith('.md') || file.endsWith('.a8.md')) process.exit(0);
  const norm = file.replace(/\\/g, '/');
  if (norm.includes('/evals/fixtures/')) process.exit(0); // test fixtures are checked by test_checker.py

  let text;
  try { text = fs.readFileSync(file, 'utf8'); } catch (e) { process.exit(0); }
  if (!/research mode\s*:/i.test(text) || !/^##\s*11\./m.test(text)) process.exit(0);

  const root = path.resolve(__dirname, '..', '..'); // independent of cwd and of the shell (PowerShell does not expand $CLAUDE_PROJECT_DIR)
  const args = [path.join(root, 'evals', 'check_report.py'), file, '--final'];
  const depth = (text.match(/depth\s*:\s*(quick|standard|deep)/i) || [])[1];
  if (depth) args.push('--depth', depth.toLowerCase());
  const a8 = file.replace(/\.md$/, '.a8.md');
  if (fs.existsSync(a8)) args.push('--a8', a8);
  // Today's and yesterday's ledgers, so a run that crosses midnight UTC is not falsely failed.
  for (const offset of [0, 1]) {
    const day = new Date(Date.now() - offset * 86400000).toISOString().slice(0, 10);
    const ledger = path.join(root, '.claude', 'ledger', day + '.jsonl');
    if (fs.existsSync(ledger)) args.push('--ledger', ledger);
  }

  const r = spawnSync('python', args, { encoding: 'utf8', env: { ...process.env, PYTHONIOENCODING: 'utf-8' } });
  if (r.error) process.exit(0); // no Python available: do not block, the agent applies gates by hand (T19)
  if (r.status === 1) {
    process.stderr.write('Report gate (T19) FAILED for ' + file + '. Repair each FAIL at the owning agent, then rewrite the file.\n\n' + r.stdout);
    process.exit(2);
  }
  process.exit(0);
});
