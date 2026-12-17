# Contract: `docs/support-matrix.md`

Enforced by `tests/unit/test_docs_support_matrix.py`.

1. **Area headings** (level 2, in order): `Workstation`, `Hosts`,
   `Container engine and devcontainer runtime`, `Providers`, `Transports`,
   `Python`, `Optional components`, then `Versions and compatibility`.
2. Each area section has exactly one table whose header is
   `| Combination | Status | Evidence | Notes |`.
3. **Status** cell, with `*` stripped, is one of the six statuses (R2).
4. **Evidence** cell tokens:
   - `[text](relative/path#anchor)` — the path resolves from `docs/`; for a
     `.md` target with an anchor, a heading with that GitHub slug exists.
   - `` `lane:<stem>#<job>` `` — `.github/workflows/<stem>.yml` has job id
     `<job>`.
   - `#NNN` — an issue number (format only; not resolved offline).
   At least one token per row.
5. Supported ⇒ ≥1 `lane:` token or a link to `specs/*/evidence.md`,
   `specs/*/qualification.md` or `specs/*/baseline.md`.
6. Unverified ⇒ contains `NOT RUN` and ≥1 `#NNN`.
7. Workstation table has distinct rows whose Combination starts with
   `Windows (native)` (Unsupported) and `Windows (WSL2)`.
8. Any row whose Combination mentions `IDE` is Planned or Unsupported while
   the Click tree has no `ide` command.
9. `Versions and compatibility` contains the phrase
   ``host protocol version `N` `` when `SUPPORTED_PROTOCOL_RANGE` is `(N, N)`,
   or ``host protocol versions `MIN` to `MAX` `` otherwise, and links each
   migration guide:
   `install.md#switching-from-a-pypi-install`, `upgrading-to-tmux.md`,
   `web-session-interface.md`, `ec2.md` (rename section), `providers.md`
   or README registry note for v1 → v2.
