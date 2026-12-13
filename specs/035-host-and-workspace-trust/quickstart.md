# Verify host and workspace trust

From a checkout with the development dependencies installed:

```bash
uv run --no-sync pytest -q tests/unit/core/test_output.py tests/unit/cli/test_shell.py
uv run --no-sync pytest -q tests/unit/core/test_remo_host_client.py tests/unit/web/test_log_redaction.py
uv run --no-sync pytest -q tests/ansible/test_ssh_configure_connection.py tests/ansible/test_provisioned_tool_integrity.py
```

Use a disposable SSH host and a scratch known-hosts file to check an
untrusted target, a verified key, an SSH alias with a non-default port, and a
changed server key. Confirm that configuration can run only for the verified
identity. Provider-managed and SSM paths require their own qualification.

Record dependencies and the exact result in [evidence.md](evidence.md).
