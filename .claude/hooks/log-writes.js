let d = '';
process.stdin.on('data', c => d += c);
process.stdin.on('end', () => {
  try {
    const j = JSON.parse(d);
    const f = (j.tool_input && j.tool_input.file_path) || (j.tool_response && j.tool_response.filePath);
    if (f) {
      const fs = require('fs');
      fs.mkdirSync('.claude/logs', { recursive: true });
      fs.appendFileSync('.claude/logs/writes.log', new Date().toISOString() + ' ' + f + '\n');
    }
  } catch (e) {}
});
