// PostToolUse on WebFetch|WebSearch: append what was actually fetched or searched to a
// per-day ledger, so check_report.py --ledger can prove every [V] page was opened (GD14)
// and that no founder figures went into an external query (GI3).
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

let d = '';
process.stdin.on('data', c => d += c);
process.stdin.on('end', () => {
  try {
    const j = JSON.parse(d);
    const input = j.tool_input || {};
    const resp = j.tool_response;
    const content = typeof resp === 'string' ? resp : JSON.stringify(resp || '');
    const entry = {
      ts: new Date().toISOString(),
      session: j.session_id || null,
      type: j.tool_name === 'WebSearch' ? 'search' : 'fetch',
      url: input.url || null,
      query: input.query || null,
      sha256: crypto.createHash('sha256').update(content).digest('hex'),
      content: content.slice(0, 200000),
    };
    const root = path.resolve(__dirname, '..', '..'); // independent of cwd and of the shell
    const dir = path.join(root, '.claude', 'ledger');
    fs.mkdirSync(dir, { recursive: true });
    const day = entry.ts.slice(0, 10);
    fs.appendFileSync(path.join(dir, day + '.jsonl'), JSON.stringify(entry) + '\n');
  } catch (e) {}
});
