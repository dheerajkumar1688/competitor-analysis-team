// Shared by report-gate.js and artifact-gate.js: decide whether text is a full competitor
// report, and run evals/check_report.py --final against it.
//
// Fail-closed contract: if the checker cannot be run at all (no Python, crash, timeout) the
// result is { ran: false }, and callers must block delivery rather than let an unchecked
// report through. Set GATE_PYTHON to a path (or to "none" in tests) to override discovery.
const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');

const ROOT = path.resolve(__dirname, '..', '..'); // independent of cwd and of the shell

function isFullReport(text) {
  return /research mode\s*:/i.test(text) && /^##\s*11\./m.test(text);
}

// Looser test used for artifact publishing: anything that reads like a finished report.
function looksLikeReport(text) {
  return /research mode\s*:/i.test(text) && /(executive verdict|gate report|locked scope|sources opened)/i.test(text);
}

function pythonCandidates() {
  if (process.env.GATE_PYTHON) return [process.env.GATE_PYTHON];
  return process.platform === 'win32' ? ['python', 'py', 'python3'] : ['python3', 'python'];
}

function ledgerArgs() {
  const args = [];
  // Today's and yesterday's ledgers, so a run that crosses midnight UTC is not falsely failed.
  const dir = process.env.LEDGER_DIR || path.join(ROOT, '.claude', 'ledger');
  for (const offset of [0, 1]) {
    const day = new Date(Date.now() - offset * 86400000).toISOString().slice(0, 10);
    const ledger = path.join(dir, day + '.jsonl');
    if (fs.existsSync(ledger)) args.push('--ledger', ledger);
  }
  return args;
}

// Returns { ran, status, stdout, stderr, why }.
function runChecker(file, text) {
  const args = [path.join(ROOT, 'evals', 'check_report.py'), file, '--final'];
  const depth = (text.match(/depth\s*:\s*(quick|standard|deep)/i) || [])[1];
  if (depth) args.push('--depth', depth.toLowerCase());
  const a8 = file.replace(/\.[^.\\/]+$/, '.a8.md');
  if (fs.existsSync(a8)) args.push('--a8', a8);
  args.push(...ledgerArgs());

  let last = 'no Python interpreter found (tried ' + pythonCandidates().join(', ') + ')';
  for (const py of pythonCandidates()) {
    const r = spawnSync(py, args, { encoding: 'utf8', timeout: 50000, env: { ...process.env, PYTHONIOENCODING: 'utf-8' } });
    if (r.error) { last = `${py}: ${r.error.code || r.error.message}`; continue; }
    // check_report.py exits 0 (clean) or 1 (FAIL). Anything else is a crash or a timeout.
    if (r.status === 0 || r.status === 1) return { ran: true, status: r.status, stdout: r.stdout, stderr: r.stderr };
    return { ran: false, why: `${py} exited with ${r.status === null ? 'a signal/timeout' : r.status}`, stdout: r.stdout, stderr: r.stderr };
  }
  return { ran: false, why: last };
}

function couldNotRunMessage(file, r) {
  return 'Report gate (T19) COULD NOT RUN for ' + file + ' (' + r.why + ').\n' +
    'An unchecked report must not be delivered as gated. Do one of: fix the Python install and rewrite the file; ' +
    'or deliver it with "Gate D not run" in the header, Confidence forced to Low, and the verdict prefixed "Provisional:".\n' +
    (r.stderr ? '\n' + String(r.stderr).slice(0, 1500) : '');
}

module.exports = { ROOT, isFullReport, looksLikeReport, runChecker, couldNotRunMessage };
