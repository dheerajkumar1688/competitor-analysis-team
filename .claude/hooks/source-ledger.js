// PostToolUse on WebFetch|WebSearch and the Chrome page-reading tools: append what was actually
// fetched or searched to a per-day ledger, so check_report.py --ledger can prove every [V] page
// was opened (GD14) and that no founder figure went into an external query (GI3).
//
// Chrome: `navigate` only says a tab went to a URL. The page is "read" when get_page_text or
// read_page returns its text, so navigate is remembered per tab in .tabs.json and attributed to
// the next page read in that tab. A navigate on its own is logged as type "navigate", which GD14
// does not count as a fetch. The Chrome payload shape is read defensively; a read whose URL cannot
// be resolved is logged with url null and proves nothing (it fails closed, as GD14 would).
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const READ_TOOLS = new Set(['mcp__claude-in-chrome__get_page_text', 'mcp__claude-in-chrome__read_page']);
const NAV_TOOL = 'mcp__claude-in-chrome__navigate';

function urlFromResponse(resp) {
  try {
    const o = typeof resp === 'string' ? JSON.parse(resp) : resp;
    if (o && typeof o === 'object') {
      if (typeof o.url === 'string') return o.url;
      const hit = JSON.stringify(o).match(/"url"\s*:\s*"(https?:[^"]+)"/);
      if (hit) return hit[1];
    }
  } catch (e) {}
  const m = typeof resp === 'string' ? resp.match(/^\s*(?:URL|url)\s*:\s*(https?:\/\/\S+)/m) : null;
  return m ? m[1] : null;
}

let d = '';
process.stdin.on('data', c => d += c);
process.stdin.on('end', () => {
  try {
    const j = JSON.parse(d);
    const tool = j.tool_name || '';
    const input = j.tool_input || {};
    const resp = j.tool_response;
    const content = typeof resp === 'string' ? resp : JSON.stringify(resp || '');

    const root = path.resolve(__dirname, '..', '..'); // independent of cwd and of the shell
    const dir = process.env.LEDGER_DIR || path.join(root, '.claude', 'ledger');
    fs.mkdirSync(dir, { recursive: true });
    const statePath = path.join(dir, '.tabs.json');
    let tabs = {};
    try { tabs = JSON.parse(fs.readFileSync(statePath, 'utf8')); } catch (e) {}

    let type = tool === 'WebSearch' ? 'search' : 'fetch';
    let url = input.url || null;
    const tab = input.tabId !== undefined ? String(input.tabId) : null;

    if (tool === NAV_TOOL) {
      type = 'navigate';
      if (tab && url) { tabs[tab] = url; fs.writeFileSync(statePath, JSON.stringify(tabs)); }
    } else if (READ_TOOLS.has(tool)) {
      url = url || urlFromResponse(resp) || (tab && tabs[tab]) || null;
    }

    const entry = {
      ts: new Date().toISOString(),
      session: j.session_id || null,
      tool,
      type,
      url,
      query: input.query || null,
      sha256: crypto.createHash('sha256').update(content).digest('hex'),
      content: type === 'navigate' ? '' : content.slice(0, 200000),
    };
    fs.appendFileSync(path.join(dir, entry.ts.slice(0, 10) + '.jsonl'), JSON.stringify(entry) + '\n');
  } catch (e) {}
});
