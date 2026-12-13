# Implementation Plan: Release Readiness Baseline

**Branch** `034-release-readiness-baseline`

**Spec** [spec.md](spec.md)

## Summary

Use the existing installer and release workflows. Correct missing-manifest
guidance, verify public artifacts and isolated install behavior, and record
the promotion blocker. Scope the public record to technical repository
evidence. Keep the full launch checklist in the project workspace.

## Technical Context

Bash 3.2-compatible installer, Python 3.11+ application, uv, pytest, and
GitHub Actions. Spec 031 owns the manifest, installation record, and update
routing. No additional dependency, CLI flag, or storage schema is required.

## Constitution Check

- I–IV and VII. Retain existing layering, provider discovery, error
  boundaries, generated assets, and registry ownership.
- V. Ansible is outside this change.
- VI. Test missing-manifest and cross-channel refusal paths.
- VIII. Update README and installer docs with actual behavior.
- IX. Qualify GitHub release wheels off-index and use release-please for
  stable promotion after the owner approves it.

## Design and verification

1. Confirm version, release assets, CI, Specs 031–033, and #52 against the
   pinned baseline. Record [research](research.md).
2. Reuse the installer diagnostics and deterministic test fixture. Keep the
   behavior described by the [contract](contracts/release-readiness.md).
3. Run [quickstart checks](quickstart.md) and record outcomes in
   [baseline.md](baseline.md), using the [evidence fields](data-model.md).
4. Record the remainder of release qualification with explicit `NOT RUN`
   outcomes where evidence is unavailable.
