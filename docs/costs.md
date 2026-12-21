# Costs and idle hosts

remo itself costs nothing and needs no hosted account. A host can: a cloud
instance bills its provider account for as long as it, its disks or its
snapshots exist. This page says what keeps costing money and what remo does —
and does not do — about it.

## Which hosts cost money

| Host | Ongoing cost |
|---|---|
| This machine (`remo local`), an SSH host you own (`remo add`) | none from remo |
| Incus, Proxmox | none from remo: your own hardware |
| AWS EC2 (plugin) | compute while running; EBS volumes and snapshots while they exist |
| Hetzner (plugin) | the server for as long as it exists (powered off or not); its volume and snapshots |

`remo list` marks hosts whose provider bills (`billable` in the table, `"billable":
true` in `--json`). Paid providers print a short notice on stderr before
`create` provisions anything, and before `remo shell`, `remo ide` or
`remo resume` start a stopped host; it is a notice, not a question, so scripts
are unaffected.

## Stop versus destroy

- **Stop** (EC2: `remo ec2 stop --name NAME`) ends the compute charge. Disks and
  snapshots keep billing. `remo shell`, `remo ide` and `remo resume` start a
  stopped EC2 instance again when you connect: naming the host is the request,
  so they do not ask, but they print the provider's cost notice on stderr
  first — the same words `create` and Home show. [`remo home`](home.md) names
  no host for you, so it asks in the page first. Both take the decision and the
  cost notice from one shared check.

  The notice appears only when a start is about to happen: the provider bills,
  remo can start its instances, and the provider's read-only state query
  reports the host stopped. A running host prints nothing. When the state
  cannot be read (no credentials, a timeout), remo prints no notice and the
  provider's own start step decides, as before. That state query is one extra
  bounded call (one attempt, a few seconds at most; EC2: one
  `describe_instances`) on every `remo shell`, `remo ide` and `remo resume` to
  a host of a billable provider that remo can start; free providers and
  providers remo cannot start are never asked. Owner decision, 2026-12-21.
- **Destroy** (`remo <provider> destroy --name NAME`) deletes the instance and ends
  its charges. Some providers keep a separate home volume unless you ask
  (`--remove-storage` on EC2, `--remove-volume` on Hetzner), so your data
  survives a destroy — and keeps billing.
- **Snapshots** bill until deleted. `destroy` lists the instance's snapshots
  and asks whether to delete them; with `--yes` it keeps them and says so.
  List or delete them with `remo <provider> snapshot list|delete`.
- **Forgetting** a host (`remo remove NAME --forget`) only drops remo's record.
  The instance keeps running, and billing; `remo <provider> sync` adopts it
  again.

## What remo does on its own

remo never stops, destroys or downsizes a host by itself. There is no idle
timer.

What remo does stop is a project's **dev container**, and only under one rule:
when the last session of a project ends, remo stops the container if remo
started it and nothing else is using it — no open terminal, no running
detached job. The host itself keeps running. The full rule:
[when remo stops a project's devcontainer](../README.md#when-remo-stops-a-projects-devcontainer).

[`remo home`](home.md) refreshes without starting anything. Its "Start and open"
starts a stopped host only after you confirm in the page, which first shows the
provider's cost notice; a host it cannot start is never offered the action.

Automatic idle handling for billable hosts (a notice, or an opt-in stop after
a period of inactivity) is not offered; it is an open decision.

## Keeping the bill down

1. `remo list` — which billable hosts exist, and whether they answer.
2. `remo jobs list HOST` — is anything still running there?
3. Stop what you will come back to (`remo ec2 stop --name NAME`); destroy what
   you will not (`remo <provider> destroy --name NAME`), deciding about snapshots and
   kept volumes as you go.
4. Check the provider's console for anything remo no longer knows about
   (forgotten hosts, kept volumes, snapshots of destroyed instances).
