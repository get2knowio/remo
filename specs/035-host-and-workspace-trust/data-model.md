# Trust state

| Record | Owner | Scope |
| --- | --- | --- |
| SSH host key | OpenSSH known_hosts | Effective host key alias or host and port |
| Host registry entry | Remo registry | Target, provider, identity and transport metadata |
| Workspace decision | The host user and selected runtime | Canonical workspace directory |
| Executable digest | Provisioning role | Pinned version, platform and architecture |
| Verification result | Release maintainer | Source revision and tested environment |

No registry schema migration is needed. Keep private keys and credentials out
of evidence records.
