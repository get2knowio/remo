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
- A new Hetzner server or EC2 instance has no authenticated channel for its
  host key before the first connection, so remo makes one. `create` generates
  a one-time ECDSA host key on the workstation, gives it to cloud-init in the
  server's user data, and pins it in `~/.ssh/known_hosts` with the comment
  `remo-bootstrap` as soon as the provider reports the address (Hetzner) or
  instance ID (EC2, the trust identity behind the Session Manager proxy). The
  private key is deleted from the workstation once read and replaced on the
  server once the server's own key is pinned, so a copy left in the user data
  or in a verbose Ansible log is of no further use.
- The first connections are strictly checked against that pin. Over one of
  them remo generates the server's own host keys, reads its Ed25519 public
  key and pins it beside the bootstrap pin. It then replaces the bootstrap key
  on the server, because the user data that carried it stays readable there,
  over a connection that the Ed25519 pin verifies, and drops the bootstrap pin
  last. The trust store holds a valid pin at every step: if `create` stops,
  re-run it with the same name and options to finish. An earlier pin for the
  address of a server this run created belongs to a previous machine
  (Hetzner reuses addresses) and is replaced.
- Only a server that `create` itself creates gets a bootstrap key. For an
  existing server without a pin, compare its host key using the Hetzner Cloud
  Console, the EC2 console or an independently authenticated Session Manager
  shell, and enroll it in OpenSSH before re-running create. Check resource
  status or tear the server down if abandoning the attempt.
- The legacy web console uses its own adopted identity and known-hosts store.
  Configure jobs inherit that store. For its boundary and setup, see
  [Web Session Interface](web-session-interface.md).

## Paid provider smoke checks

The EC2 and Hetzner smoke workflows create new hosts unattended through the
bootstrap key above, then test the resulting connection with strict host key
checking against the pin that `create` left. Keep the normal teardown step
active even when provisioning fails.

## Key rotation

If a host is rebuilt or rotated, compare its new fingerprint through the
provider console or authenticated management channel first. Use
`ssh-keygen -F` to identify the stored entry and `ssh-keygen -R` to remove the
verified stale entry from the relevant known-hosts file. Re-enroll the new
key over OpenSSH before rerunning Remo. Keep the old entry when the cause of
the mismatch is unknown.
