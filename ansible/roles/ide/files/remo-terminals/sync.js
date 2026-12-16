'use strict';
// Pure helpers of the remo terminals extension (spec 032, contracts/editor-extension.md).
// No editor API here, so `node --test` covers them without an editor.

// A `remo-term list` line (spec 033 contract): a number, then an optional name.
const LIST_LINE = /^([0-9]{1,3})(?: ([A-Za-z0-9._-]{0,32}))?$/;
// `remo-term busy N --print` writes at most one filtered program name.
const PROGRAM = /^[A-Za-z0-9._-]{1,32}$/;

// Parse `remo-term list` output. Anything that is not a contract line is
// ignored: the container is untrusted, and its output is only ever data.
function parseList(stdout) {
  const seen = new Set();
  const out = [];
  for (const line of String(stdout).split('\n')) {
    const m = LIST_LINE.exec(line);
    if (!m) continue;
    const n = Number(m[1]);
    if (seen.has(n)) continue;
    seen.add(n);
    out.push({ n, name: m[2] || '' });
  }
  out.sort((a, b) => a.n - b.n);
  return out;
}

// The tab title: the number, then the name when one is set.
function title(entry) {
  return entry.name ? `${entry.n} ${entry.name}` : String(entry.n);
}

// What to change so the panel shows exactly the live terminals (FR-041).
//   live:     parseList() result
//   shown:    Map<number, title> of terminals this window shows
//   pending:  Set<number> being created right now ("+" in flight)
//   held:     Set<number> not to re-create yet (a viewer that just failed)
function plan(live, shown, pending, held) {
  const create = [];
  const remove = [];
  const retitle = [];
  const liveNumbers = new Set(live.map((e) => e.n));
  for (const entry of live) {
    if (pending.has(entry.n) || held.has(entry.n)) continue;
    if (!shown.has(entry.n)) create.push(entry);
    else if (shown.get(entry.n) !== title(entry)) retitle.push(entry);
  }
  for (const n of shown.keys()) {
    if (!liveNumbers.has(n)) remove.push(n);
  }
  remove.sort((a, b) => a - b);
  return { create, remove, retitle };
}

// The question asked before the trash icon ends a busy terminal (FR-044).
function endQuestion(n, programOutput) {
  const program = String(programOutput || '').split('\n')[0];
  const named = PROGRAM.test(program) ? ` (${program})` : '';
  return `End terminal ${n}${named} everywhere?`;
}

// The argv prefix that reaches remo-term, from the launcher (REMO_IDE_TERM).
function termArgv(raw) {
  let value;
  try {
    value = JSON.parse(String(raw || ''));
  } catch (e) {
    return null;
  }
  if (!Array.isArray(value) || value.length === 0) return null;
  if (!value.every((v) => typeof v === 'string' && v.length > 0 && !v.includes('\0'))) return null;
  return value;
}

module.exports = { parseList, title, plan, endQuestion, termArgv, LIST_LINE };
