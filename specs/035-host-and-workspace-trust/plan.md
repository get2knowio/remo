# Implementation Plan: Host and Workspace Trust

**Branch** `035-host-and-workspace-trust`

**Spec** [spec.md](spec.md)

Use OpenSSH's identity checking, Remo's existing CLI consent and provider
boundaries, and published release digests. Preserve typed exit handling and
plugin independence. Keep future tmux and IDE work with Specs 033 and 032.

## Constitution Check

- Layers and provider contracts stay in their existing direction. Registry
  mutation stays behind the existing registry accessor.
- Ansible registered values retain defensive defaults. Executables are
  verified before replacing installed files.
- Tests exercise refusal and skip behavior as well as successful paths.
- Documentation, test evidence and open qualification limits ship together.
- Any wheel builds stay local to validation and GitHub CI.

## Verification

Run the relevant core and provider regressions, Bash checks, Python lint and
types, and syntax checks for changed playbooks. Exercise real OpenSSH where
a disposable local socket is available. Record provider or transport checks
that need additional approved infrastructure.
