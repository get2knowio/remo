# Contract: `remo connector enroll` (extends spec 025 contracts/cli.md)

Spec 025's contract is unchanged except as stated here (Amendment, spec 037).

## Order of operations

1. Print `PREVIEW_NOTICE` on stderr (one line): the connector is a preview; see
   docs/ssm-connector.md for what has been verified.
2. Validate arguments (unchanged 025 rules: region, run-as user, mutual
   exclusion, registered connector host, `--expose` hosts).
3. Resolve the pin (below). Refusals here cost no network round-trip beyond the
   GitHub release manifest lookup.
4. Probe registration on the connector over SSH (BatchMode, 10 s connect timeout).
5. Read the activation code **only** if the probe says `UNREGISTERED`.
6. Run the automation; print status (unchanged).

Every refusal in steps 2–5 is a `PreconditionError` (exit 1) raised before any
automation runs.

## Pin resolution

| Flags | Install origin of this CLI | Result |
|-------|----------------------------|--------|
| `--remo-source S` | any | install S (explicit Tier 1 source) |
| `--remo-version V` | any | V if `V > 5.0.0rc3` and its GitHub manifest resolves; else refused |
| neither | installer-made (`RECORDED`) or index (`PYPI`) | as `--remo-version <this version>` |
| neither | source checkout (`SOURCE`) or unknown (`UNKNOWN`) | refused, naming `--remo-version X.Y.Z` and `--remo-source 'remo-cli @ git+https://github.com/get2knowio/remo@<ref>'` |

Never: a package-index install, a fallback to another version, or a silent
substitution. On the connector, the candidate must still print the required
host-key policy (spec 035); a candidate that does not is refused with a message
naming the cause and both remedies.

## Registration probe

Remote command (fixed, no interpolation):

```sh
if sudo -n true 2>/dev/null; then if sudo -n test -e /var/lib/amazon/ssm/registration; then echo REGISTERED; else echo UNREGISTERED; fi; else echo NOSUDO; fi
```

| Probe result | Behavior |
|--------------|----------|
| `REGISTERED` | print `Connector NAME is already registered: no activation code needed.`; stdin is not read; no code in the vars file |
| `UNREGISTERED` | prompt (TTY, hidden) or one stdin line; empty → `Activation code is required: this connector is not registered yet. Create a fresh activation (codes are single-use) and paste its code.` |
| `NOSUDO` | refused: passwordless sudo is required on NAME for enrollment |
| other output / ssh error / timeout | refused: cannot determine whether NAME is registered (reason) — check `remo shell NAME` works |

## Automation

- `ssm_connector_enroll.yml` play 1 no longer requires `ssm_activation_code`.
- Role: registration probe first; a `no_log` `fail` when the registration file is
  absent and `ssm_activation_code | default('')` is empty; the registration task
  is unchanged (`creates:` guarded, `no_log`).
- Idempotent re-run (registered, same inputs) reports no changes.
