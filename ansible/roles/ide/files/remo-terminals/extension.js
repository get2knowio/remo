'use strict';
// remo terminals: the editor's terminal panel is the project's remo session
// (spec 032 FR-040 to FR-047; contracts/editor-extension.md).
//
// One native terminal per live session terminal, each a viewer started with
// `remo-term attach N --bare` (status row off, FR-046). "+" and split create a
// session terminal with `remo-term new` (FR-042). The trash icon ends the
// session terminal everywhere, asking first when a program runs (FR-044).
// Every terminal is transient (FR-043), and the viewers this window started
// end when it goes away (FR-045). The only interface is remo-term; its output
// is parsed against the contract's patterns and never run.

const vscode = require('vscode');
const childProcess = require('child_process');
const sync = require('./sync');

const POLL_MS = 1000;
const RUN_TIMEOUT_MS = 10000;
const HOLD_MS = 5000;
const ENV_KEY = 'REMO_IDE_TERMINAL';

let argv = null;
let viewerScript = null;
let timer = null;
let polling = false;
let revealed = false;
const shown = new Map(); // number -> vscode.Terminal
const numberOf = new Map(); // vscode.Terminal -> number
const titles = new Map(); // number -> title shown
const pending = new Set(); // numbers "+" is creating
const heldUntil = new Map(); // number -> time before which it is not re-created
const ours = new Set(); // terminals this extension is closing itself
const closing = new Map(); // number -> the trash-icon decision in progress
let output = null;

function log(message) {
  if (output) output.appendLine(message);
}

function run(args) {
  return new Promise((resolve) => {
    childProcess.execFile(
      argv[0],
      argv.slice(1).concat(args),
      { timeout: RUN_TIMEOUT_MS, maxBuffer: 64 * 1024, env: process.env },
      (error, stdout) => {
        let code = 0;
        if (error) code = typeof error.code === 'number' ? error.code : -1;
        resolve({ code, stdout: String(stdout || '') });
      }
    );
  });
}

function options(entry, extra) {
  return Object.assign(
    {
      name: sync.title(entry),
      shellPath: 'sh',
      shellArgs: [viewerScript, String(process.pid)].concat(argv, ['attach', String(entry.n), '--bare']),
      env: { [ENV_KEY]: String(entry.n) },
      isTransient: true,
    },
    extra || {}
  );
}

function track(terminal, entry) {
  shown.set(entry.n, terminal);
  numberOf.set(terminal, entry.n);
  titles.set(entry.n, sync.title(entry));
}

function untrack(terminal) {
  const n = numberOf.get(terminal);
  numberOf.delete(terminal);
  if (n !== undefined && shown.get(n) === terminal) {
    shown.delete(n);
    titles.delete(n);
  }
  return n;
}

function closeOurs(terminal) {
  untrack(terminal);
  ours.add(terminal);
  terminal.dispose();
}

function show(entry, extra) {
  const terminal = vscode.window.createTerminal(options(entry, extra));
  track(terminal, entry);
  return terminal;
}

async function newSessionTerminal() {
  const r = await run(['new']);
  const n = Number(r.stdout.trim());
  if (r.code !== 0 || !Number.isInteger(n) || !sync.LIST_LINE.test(r.stdout.trim())) {
    const why = r.code === 5 ? 'the session already has 32 terminals' : `remo-term new failed (${r.code})`;
    vscode.window.showErrorMessage(`Could not create a terminal: ${why}.`);
    return null;
  }
  return n;
}

async function poll() {
  if (polling) return;
  polling = true;
  try {
    const r = await run(['list']);
    if (r.code !== 0) return;
    const live = sync.parseList(r.stdout);
    const now = Date.now();
    const held = new Set();
    for (const [n, until] of heldUntil) {
      if (until > now) held.add(n);
      else heldUntil.delete(n);
    }
    const step = sync.plan(live, titles, pending, held);
    for (const n of step.remove) {
      const terminal = shown.get(n);
      if (terminal) closeOurs(terminal);
    }
    for (const entry of step.retitle) {
      // A name changed elsewhere: show the same session terminal under its new
      // title (a viewer is cheap; the session terminal is untouched).
      const terminal = shown.get(entry.n);
      if (terminal) closeOurs(terminal);
      show(entry);
    }
    for (const entry of step.create) show(entry);
    if (!revealed) {
      // On open, show the panel with the lowest terminal (keeping focus where
      // it is), so a session with terminals opens with its terminals in view;
      // a session with none keeps the panel hidden (User Story 2, 1 and 12).
      revealed = true;
      if (live.length > 0 && shown.get(live[0].n)) shown.get(live[0].n).show(true);
    }
  } finally {
    polling = false;
  }
}

async function onUserClose(n) {
  // Until this is decided, polls must not bring the tab back: the question
  // can wait for the user, and a tab shown meanwhile would be doubled by
  // "keep it" or outlive "End terminal".
  const deciding = Symbol('deciding');
  heldUntil.set(n, Infinity);
  closing.set(n, deciding);
  const keep = () => {
    if (!shown.get(n)) show({ n, name: '' });
  };
  try {
    let r = await run(['busy', String(n), '--print']);
    if (r.code === 2) r = await run(['busy', String(n)]); // remo-term before --print
    if (r.code === 4) return; // already gone everywhere
    if (r.code === 0) {
      const answer = await vscode.window.showWarningMessage(
        sync.endQuestion(n, r.stdout),
        { modal: true },
        'End terminal'
      );
      if (answer !== 'End terminal') {
        keep();
        return;
      }
    } else if (r.code !== 1) {
      vscode.window.showErrorMessage(`Could not check terminal ${n}; it was left running.`);
      keep();
      return;
    }
    const end = await run(['end', String(n)]);
    if (end.code !== 0 && end.code !== 4) {
      vscode.window.showErrorMessage(`Could not end terminal ${n} (${end.code}).`);
    }
  } finally {
    if (closing.get(n) === deciding) {
      closing.delete(n);
      heldUntil.delete(n);
    }
  }
}

function onClose(terminal) {
  if (ours.delete(terminal)) return;
  const n = untrack(terminal);
  if (n === undefined) return;
  const reason = terminal.exitStatus ? terminal.exitStatus.reason : undefined;
  if (reason === vscode.TerminalExitReason.User) {
    onUserClose(n);
  } else if (reason === vscode.TerminalExitReason.Process) {
    // The viewer ended: the terminal ended elsewhere (the next poll drops it),
    // or the viewer failed. Do not re-create it at once, so a viewer that
    // cannot attach never turns into a loop of new tabs.
    heldUntil.set(n, Date.now() + HOLD_MS);
  }
}

async function onOpen(terminal) {
  if (numberOf.has(terminal) || ours.has(terminal)) return;
  const env = (terminal.creationOptions && terminal.creationOptions.env) || {};
  const n = Number(env[ENV_KEY]);
  if (!Number.isInteger(n)) return;
  if (pending.has(n)) {
    // "+": the profile provider made this session terminal for this tab.
    pending.delete(n);
    // A poll that listed n before `new` returned may have shown it already.
    const early = shown.get(n);
    if (early) closeOurs(early);
    track(terminal, { n, name: '' });
    return;
  }
  const original = shown.get(n);
  if (original) {
    // A split copies its parent's launch options, so it would be a second
    // viewer of the same terminal. Replace it by a new session terminal
    // beside the parent (FR-042).
    closeOurs(terminal);
    const m = await newSessionTerminal();
    if (m === null) return;
    pending.add(m);
    // A poll that listed m before `new` returned may have shown it already:
    // that tab gives way to the one placed beside the parent.
    const early = shown.get(m);
    if (early) closeOurs(early);
    try {
      show({ n: m, name: '' }, { location: { parentTerminal: original } });
    } finally {
      pending.delete(m);
    }
    return;
  }
  track(terminal, { n, name: '' });
}

function activate(context) {
  output = vscode.window.createOutputChannel('remo terminals');
  context.subscriptions.push(output);
  viewerScript = require('path').join(context.extensionPath, 'viewer.sh');
  argv = sync.termArgv(process.env.REMO_IDE_TERM);
  if (!argv) {
    log('REMO_IDE_TERM is not set: this editor was not started by remo; the panel is left alone.');
    return;
  }
  context.subscriptions.push(
    vscode.window.registerTerminalProfileProvider('remo.sessionTerminal', {
      async provideTerminalProfile() {
        const n = await newSessionTerminal();
        if (n === null) return undefined;
        pending.add(n);
        setTimeout(() => pending.delete(n), 10 * POLL_MS);
        return new vscode.TerminalProfile(options({ n, name: '' }));
      },
    }),
    vscode.window.onDidCloseTerminal(onClose),
    vscode.window.onDidOpenTerminal((t) => {
      onOpen(t);
    })
  );
  poll();
  timer = setInterval(poll, POLL_MS);
}

function deactivate() {
  if (timer) clearInterval(timer);
  timer = null;
  // End this window's viewers, never the terminals (FR-045).
  for (const terminal of Array.from(numberOf.keys())) closeOurs(terminal);
}

module.exports = { activate, deactivate };
