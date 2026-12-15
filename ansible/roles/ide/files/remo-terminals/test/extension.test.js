'use strict';
// node --test for extension.js against a stub editor API and a fake
// remo-term (spec 033 contract), so activation, the panel sync, the trash
// icon's question and deactivation run without an editor. The real editor is
// qualified in a browser (quickstart Part A).
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const Module = require('node:module');

const ExitReason = { Unknown: 0, Shutdown: 1, Process: 2, User: 3, Extension: 4 };

function makeEditor() {
  const ed = {
    terminals: [],
    opened: [],
    closeListeners: [],
    openListeners: [],
    profiles: new Map(),
    warnings: [],
    errors: [],
    answer: undefined,
    shownWith: [],
  };
  ed.api = {
    TerminalExitReason: ExitReason,
    TerminalProfile: class {
      constructor(options) {
        this.options = options;
      }
    },
    window: {
      createOutputChannel: () => ({ appendLine() {}, dispose() {} }),
      registerTerminalProfileProvider: (id, provider) => {
        ed.profiles.set(id, provider);
        return { dispose() {} };
      },
      onDidCloseTerminal: (fn) => {
        ed.closeListeners.push(fn);
        return { dispose() {} };
      },
      onDidOpenTerminal: (fn) => {
        ed.openListeners.push(fn);
        return { dispose() {} };
      },
      createTerminal: (options) => {
        const t = {
          name: options.name,
          creationOptions: options,
          exitStatus: undefined,
          disposed: false,
          show(preserveFocus) {
            ed.shownWith.push([options.name, preserveFocus]);
          },
          dispose() {
            if (t.disposed) return;
            t.disposed = true;
            ed.terminals = ed.terminals.filter((x) => x !== t);
            for (const fn of ed.closeListeners) fn(t);
          },
        };
        ed.terminals.push(t);
        setImmediate(() => {
          for (const fn of ed.openListeners) fn(t);
        });
        return t;
      },
      showWarningMessage: async (message) => {
        ed.warnings.push(message);
        return ed.answer;
      },
      showErrorMessage: (message) => {
        ed.errors.push(message);
      },
    },
  };
  // The user closes a tab: the editor ends the viewer and reports why.
  ed.userClose = (t) => {
    t.exitStatus = { reason: ExitReason.User };
    t.disposed = true;
    ed.terminals = ed.terminals.filter((x) => x !== t);
    for (const fn of ed.closeListeners) fn(t);
  };
  return ed;
}

function loadExtension(editor) {
  const file = path.join(__dirname, '..', 'extension.js');
  delete require.cache[require.resolve(file)];
  const original = Module._load;
  Module._load = function (request, parent, isMain) {
    if (request === 'vscode') return editor.api;
    return original.call(this, request, parent, isMain);
  };
  try {
    return require(file);
  } finally {
    Module._load = original;
  }
}

// A fake remo-term: `list` prints the file "list", `busy` answers from
// "busy" (status, then output), everything is logged to "calls".
function fakeTerm() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'remo-ext-'));
  const script = path.join(dir, 'remo-term');
  fs.writeFileSync(
    script,
    [
      '#!/bin/sh',
      `d='${dir}'`,
      'echo "$*" >> "$d/calls"',
      '[ "$1" = --project ] && shift 2',
      'case $1 in',
      '  list) cat "$d/list" ;;',
      '  new) echo 9 ;;',
      '  busy) status=$(head -n1 "$d/busy"); tail -n +2 "$d/busy"; exit "$status" ;;',
      '  end) exit 0 ;;',
      'esac',
      '',
    ].join('\n')
  );
  fs.writeFileSync(path.join(dir, 'list'), '');
  fs.writeFileSync(path.join(dir, 'busy'), '1\n');
  return {
    dir,
    argv: ['sh', script, '--project', 'a b'],
    setList: (text) => fs.writeFileSync(path.join(dir, 'list'), text),
    setBusy: (status, out) => fs.writeFileSync(path.join(dir, 'busy'), `${status}\n${out || ''}`),
    calls: () => {
      try {
        return fs.readFileSync(path.join(dir, 'calls'), 'utf8').trim().split('\n').filter(Boolean);
      } catch (e) {
        return [];
      }
    },
  };
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function until(check, what) {
  const deadline = Date.now() + 8000;
  while (Date.now() < deadline) {
    if (check()) return;
    await sleep(25);
  }
  assert.fail(`timed out waiting for ${what}`);
}

test('without REMO_IDE_TERM the extension leaves the panel alone', async () => {
  delete process.env.REMO_IDE_TERM;
  const editor = makeEditor();
  const ext = loadExtension(editor);
  const context = { subscriptions: [], extensionPath: '/ext' };
  ext.activate(context);
  await sleep(50);
  assert.equal(editor.terminals.length, 0);
  assert.equal(editor.profiles.size, 0);
  ext.deactivate();
});

test('the panel follows the session, and the trash icon asks before ending a busy terminal', async () => {
  const term = fakeTerm();
  term.setList('1\n2 build\nnot a line\n');
  process.env.REMO_IDE_TERM = JSON.stringify(term.argv);
  const editor = makeEditor();
  const ext = loadExtension(editor);
  ext.activate({ subscriptions: [], extensionPath: '/ext' });
  try {
    await until(() => editor.terminals.length === 2, 'two tabs');
    const [one, two] = editor.terminals;
    assert.equal(one.name, '1');
    assert.equal(two.name, '2 build');
    assert.deepEqual(two.creationOptions.shellArgs, [
      path.join('/ext', 'viewer.sh'),
      String(process.pid),
      ...term.argv,
      'attach',
      '2',
      '--bare',
    ]);
    assert.equal(two.creationOptions.shellPath, 'sh');
    assert.equal(two.creationOptions.isTransient, true);
    assert.deepEqual(two.creationOptions.env, { REMO_IDE_TERMINAL: '2' });
    assert.deepEqual(editor.shownWith, [['1', true]]);
    assert.ok(editor.profiles.has('remo.sessionTerminal'));

    // Ended elsewhere, created elsewhere, renamed elsewhere.
    term.setList('2 test\n3\n');
    await until(
      () => editor.terminals.map((t) => t.name).join(',') === '2 test,3',
      'the panel to follow the session'
    );

    // "+": the profile runs `new` and the tab is that terminal.
    const profile = await editor.profiles.get('remo.sessionTerminal').provideTerminalProfile();
    assert.equal(profile.options.name, '9');
    assert.ok(term.calls().includes('--project a b new'));

    // Trash icon on a busy terminal: asked, cancelled, shown again, not ended.
    term.setBusy(0, 'sleep\n');
    editor.answer = undefined;
    const three = editor.terminals.find((t) => t.name === '3');
    editor.userClose(three);
    await until(() => editor.warnings.length === 1, 'the question');
    assert.equal(editor.warnings[0], 'End terminal 3 (sleep) everywhere?');
    await until(() => editor.terminals.some((t) => t.name === '3'), 'the tab to come back');
    assert.ok(!term.calls().some((c) => c.endsWith(' end 3')));

    // Confirmed: ended everywhere.
    editor.answer = 'End terminal';
    editor.userClose(editor.terminals.find((t) => t.name === '3'));
    await until(() => term.calls().some((c) => c.endsWith(' end 3')), 'end 3');

    // Idle: ended without a question.
    term.setBusy(1, '');
    editor.userClose(editor.terminals.find((t) => t.name === '2 test'));
    await until(() => term.calls().some((c) => c.endsWith(' end 2')), 'end 2');
    assert.equal(editor.warnings.length, 2);
    assert.ok(term.calls().includes('--project a b busy 2 --print'));
  } finally {
    ext.deactivate();
    delete process.env.REMO_IDE_TERM;
  }
  // Deactivation closes this window's viewers only; it never ends a terminal.
  assert.equal(editor.terminals.length, 0);
  assert.ok(!term.calls().some((c) => / end [0-9]+$/.test(c) && !/ end [23]$/.test(c)));
  fs.rmSync(term.dir, { recursive: true, force: true });
});

test('a split shows its new terminal once, beside its parent, even when a poll saw it first', async () => {
  // `new` is slow here and the session lists the new terminal before `new`
  // answers, so a poll runs in between and shows it. The split must not then
  // add a second viewer of the same terminal.
  const term = fakeTerm();
  fs.writeFileSync(
    path.join(term.dir, 'remo-term'),
    [
      '#!/bin/sh',
      `d='${term.dir}'`,
      'echo "$*" >> "$d/calls"',
      '[ "$1" = --project ] && shift 2',
      'case $1 in',
      '  list) cat "$d/list" ;;',
      '  new) echo 9 >> "$d/list"; sleep 2.5; echo 9 ;;',
      'esac',
      '',
    ].join('\n')
  );
  term.setList('1\n');
  process.env.REMO_IDE_TERM = JSON.stringify(term.argv);
  const editor = makeEditor();
  const ext = loadExtension(editor);
  ext.activate({ subscriptions: [], extensionPath: '/ext' });
  try {
    await until(() => editor.terminals.length === 1, 'tab 1');
    const parent = editor.terminals[0];
    // The editor's split copies its parent's launch options.
    editor.api.window.createTerminal(Object.assign({}, parent.creationOptions));
    await until(
      () => editor.terminals.some((t) => t.creationOptions.location),
      'the split tab'
    );
    await sleep(2500); // more than two polls
    const nines = editor.terminals.filter((t) => t.name === '9');
    assert.equal(nines.length, 1, editor.terminals.map((t) => t.name).join(','));
    assert.equal(nines[0].creationOptions.location.parentTerminal, parent);
    assert.equal(editor.terminals.filter((t) => t.name === '1').length, 1);
  } finally {
    ext.deactivate();
    delete process.env.REMO_IDE_TERM;
    fs.rmSync(term.dir, { recursive: true, force: true });
  }
});

test('a tab closed by the user is not shown twice while the question waits', async () => {
  // The question is modal and waits for the user; polls go on meanwhile.
  // Neither they nor the "keep it" answer may leave two tabs of terminal 3.
  const term = fakeTerm();
  term.setList('3\n');
  term.setBusy(0, 'vim\n');
  process.env.REMO_IDE_TERM = JSON.stringify(term.argv);
  const editor = makeEditor();
  let release;
  editor.api.window.showWarningMessage = (message) => {
    editor.warnings.push(message);
    return new Promise((resolve) => {
      release = resolve;
    });
  };
  const ext = loadExtension(editor);
  ext.activate({ subscriptions: [], extensionPath: '/ext' });
  try {
    await until(() => editor.terminals.length === 1, 'tab 3');
    editor.userClose(editor.terminals[0]);
    await until(() => editor.warnings.length === 1, 'the question');
    await sleep(2500); // more than two polls while the user reads it
    assert.equal(editor.terminals.length, 0, 'no tab comes back before the answer');
    release(undefined); // keep it
    await until(() => editor.terminals.length === 1, 'the tab to come back');
    await sleep(2500);
    assert.deepEqual(
      editor.terminals.map((t) => t.name),
      ['3']
    );
    assert.ok(!term.calls().some((c) => c.endsWith(' end 3')));
  } finally {
    ext.deactivate();
    delete process.env.REMO_IDE_TERM;
    fs.rmSync(term.dir, { recursive: true, force: true });
  }
});
