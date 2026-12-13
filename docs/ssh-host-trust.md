# SSH host trust

Remo checks SSH host keys before Ansible configures an environment.
A first connection needs a verified key. A changed key stops the SSH connection.
Host registration in the Remo registry records the target and user.
OpenSSH records the separate host identity in its configured known-hosts file.

## First connection and aliases

1. Read the public host key or its SHA-256 fingerprint from the host console
   or another already authenticated management channel.
2. Use OpenSSH with the same target, port and proxy that Remo will use.
   Read the first-connection fingerprint and accept it only when it matches
   the verified fingerprint. An OpenSSH alias can provide the host name, port,
   jump host and identity file. A stored port other than 22 overrides the
   alias's port. The registry treats a stored 22 as the default and lets
   OpenSSH resolve the alias, including when 22 was passed explicitly.
3. Run `remo add NAME TARGET --verify` to check both host identity and login,
   or `remo configure NAME` for an existing registry entry.

For a literal custom-port endpoint, OpenSSH identifies the key as
`[hostname]:port`. For an alias, check the effective endpoint with
`ssh -G ALIAS`. If `HostKeyAlias` is set, OpenSSH uses that trust identity.

`--yes` authorizes the configure action. Host identity still has to pass
SSH verification. Noninteractive jobs require a pre-enrolled key.

## Provider provisioning

- Incus and Proxmox read the child container's public key through the already
  authenticated management connection and enroll it before child SSH. Trust the
  outer management host first when reaching it over SSH.
- A newly created Hetzner VM may stop at the first verified SSH connection.
  Read the host fingerprint from the Hetzner console, enroll it for the reported
  IP, then re-run create with the same name and options. The existing resources
  can be reused. Check resource status or tear the server down if abandoning
  the attempt.
- For EC2 over Session Manager, the SSH trust identity is the instance ID.
  Use the EC2 console or an independently authenticated Session Manager
  shell to verify the host fingerprint. OpenSSH can enroll the verified key
  through the same AWS-StartSSHSession proxy used by Remo. The CLI proxy plan
  keeps the selected region and profile. Re-run create with the same name and
  options after the key is enrolled. Check resource status or tear the instance
  down if abandoning the attempt.
- The legacy web console uses its own adopted identity and known-hosts store.
  Configure jobs inherit that store. For its boundary and setup, see
  [Web Session Interface](web-session-interface.md).

## Paid provider smoke checks

The EC2 and Hetzner smoke workflows currently create new hosts in one
unattended stage. Before these can qualify strictly checked provisioning,
give the runner a way to retrieve each new host's verified public key through
the provider's authenticated management plane and enroll it before retrying
configure. The first stage creates the named infrastructure and reports its
connection identity. The second stage resumes with the same name after
enrollment and tests the resulting connection. Keep the normal teardown
step active even when enrollment fails. A network scan cannot enroll a key
by itself.

## Key rotation

If a host is rebuilt or rotated, compare its new fingerprint through the
provider console or authenticated management channel first. Use
`ssh-keygen -F` to identify the stored entry and `ssh-keygen -R` to remove the
verified stale entry from the relevant known-hosts file. Re-enroll the new
key over OpenSSH before rerunning Remo. Keep the old entry when the cause of
the mismatch is unknown.
