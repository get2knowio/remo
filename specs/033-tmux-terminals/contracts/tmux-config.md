# Contract: remo's tmux configuration

`ansible/roles/tmux/templates/tmux.conf.j2` → `container-tools/<release>/tmux.conf`.
Used by every remo tmux server with `-f`. Requires tmux ≥ 3.4 (FR-062).

## Keys (FR-010 to FR-012)

- `unbind -a -T prefix`, `unbind -a -T root`, `unbind -a -T copy-mode`
  except tmux's copy-mode defaults re-bound for `q`/`Esc` exit; `set -g
  prefix C-]`; `set -g prefix2 None`.
- Prefix table, and nothing else: `d` detach-client; `c` run `remo-term new`
  then select it; `n`/`p` next/previous window; `1`-`9` select-window; `x`
  end with confirmation when busy (`confirm-before -p "End terminal #I
  (#{pane_current_command}) everywhere? (y/n)"`), immediately when idle;
  `,` command-prompt to rename (then filtered by `remo-term name`); `[`
  copy-mode; `?` a display-popup or display-message listing these keys,
  dismissed by any key; `C-]` send-prefix.
- Any other key after the prefix: bound to nothing, so tmux drops it
  (validation item 4 confirms it does not reach the program).
- `escape-time 10` (FR-014).

*Amendment (2026-12-06, slice 1 review; the code is right):*
- `copy-mode` and `copy-mode-vi` keep tmux's defaults (arrows, PageUp,
  search, `q`/`Esc` to leave): FR-012 governs only the keys after `Ctrl ]`, and
  a copy mode reduced to `q`/`Esc` could not scroll.
- The root table is not cleared: tmux's pane mouse defaults stay (select,
  wheel into copy mode, middle-click paste); the right-button menus, the
  border drag and the status-line wheel are unbound, and `MouseDown1Status` is
  remo's.
- Names are filtered by an `after-rename-window` hook whatever sets them (the
  hook's `rename-window` takes no `-t`: tmux does not expand a format in a
  target).
- A `session-window-changed` hook records the terminal a viewer last showed in
  `@remo_last` (viewer sessions only), which `view` shows next (FR-070).

## Terminal features (FR-015)

`default-terminal tmux-256color`; `terminal-features` adds `RGB`,
`extkeys`, `focus`, `clipboard`; `extended-keys on`; `focus-events on`;
`set-clipboard on`; `allow-passthrough off`; bracketed paste is tmux's
default behaviour. `TERMINFO_DIRS` for the server includes
`<tools>/terminfo` so images without terminfo work (FR-031).

## Windows and sizes

`base-index 1`; `renumber-windows off`; `window-size latest`;
`aggressive-resize off`; `automatic-rename off` (tabs show number and
optional name only); `remain-on-exit off`; `history-limit 50000`.

## Status row (FR-013, FR-017, FR-018, FR-120 to FR-122)

- `status on`, `status-position bottom`, `status-interval 1` (tabs appear
  within 2 seconds, FR-017), one line only (`status-format[0]`).
- Left: when `#{session_windows} > 1`, a window list with
  `#[range=window|#{window_index}]#{window_index}#{?window_name, #{window_name},}#[norange]`,
  the current one marked; nothing with one terminal.
- Right: `#[range=user|detach]detach: Ctrl-] d#[norange]`, shortened to
  `C-] d` when `#{client_width}` is below the full row's width, then tab
  names dropped, then tabs truncated around the current one with `<`/`>`
  markers; the key stays visible down to 20 columns (FR-121).
- *(Amended 2026-12-06:* the narrowing is by fixed widths, in FR-121's order:
  with two or more terminals the hint shortens below 60 columns, then the tab
  names go below 44; with one terminal the hint shortens below 44.)
- `pane-border-status off`; no borders (one pane per window).
- `--bare` viewers set `status off` on their own session (spec 032).
- *(Added 2026-12-23, T070(c), issue #312:)* the project status segment,
  between the tabs and the hint, at the right:
  `#{?#{&&:#{@remo_status},#{e|>=:#{client_width},#{?#{e|>:#{session_windows},1},100,60}}},#(#{@remo_term_cmd} status-line) ,}`.
  Only viewers started with `--status on` have `@remo_status`; tmux expands
  only the chosen branch of a conditional, so for everyone else the command
  never runs. It shows at 60 columns or more with one terminal and 100 or more
  with tabs, so it is the first thing to go as the row narrows, before the hint
  shortens or a tab is touched. It is outside the hint's `user|detach` range.
  Its text (at most about 35 columns) is inert: see `status-line` in
  remo-term.md.

## Mouse (FR-122, FR-123)

- `mouse on` globally; a viewer started with `--mouse off` sets `mouse off`
  on its own session.
- `bind -n MouseDown1Status if -F '#{==:#{mouse_status_range},detach}'
  'detach-client' 'select-window -t ='` (exact form *gated* on validation
  item 9); every other root mouse binding is tmux's default for panes
  (selection, wheel into copy mode).
