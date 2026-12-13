# Tasks: Release Readiness Baseline

## Scope and evidence

- [x] T001 [US2] Pin source and inventory versions, releases, assets, CI,
  existing specs, and open issue evidence in `baseline.md` and `research.md`.
- [x] T002 [US2] Reconcile the current and planned scope in `README.md`.

## Installer qualification

- [x] T003 [US1] Verify live stable default, exact version, RC and helper
  filtering, legacy migration, and update checks in an isolated Linux
  environment. Record failures or missing evidence in `baseline.md`.
- [x] T004 [US1] Correct missing-manifest diagnostics in `install.sh`
  and `docs/install.md`. Extend `tests/unit/test_install_script.py` for the
  case where available stable releases predate the installer.
- [x] T005 [US1] Run the existing deterministic installer, version,
  self-update, manifest, and release classification checks.

## Promotion decision and verification

- [x] T006 [US2] Record stable blockers, qualification requirements, and
  platform coverage in `baseline.md`.
- [x] T007 [US2] Populate the workspace launch qualification record.
- [x] T008 [US1] Record core, plugin, lint, type, and wheel checks.
