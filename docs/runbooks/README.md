# Runbooks

One page per alert family, linked from each alert's `runbook_url` annotation
([ADR-0011](../adr/0011-alerting-and-slos.md)). Each page says what the alert means, how to confirm it, how to fix it,
and what to write down afterwards.

All commands run on the VM (`ssh ubuntu@airspace-vm` over Tailscale) unless a step says otherwise. `kubectl` there is
k3s's own, namespace `airspace`.

| Runbook | Alerts |
|---|---|
| [disk.md](disk.md) | `DiskAbove85`, `DiskWillFillIn24h` |
| [memory.md](memory.md) | `NodeMemoryLow` |
| [pod-restarts.md](pod-restarts.md) | `PodCrashLooping`, `PodOOMKilled`, `DeploymentUnavailable` |
| [telemetry.md](telemetry.md) | `TargetDown`, `TelemetryMissing` |

Every critical alert that fires in production gets a short postmortem in `docs/postmortems/`.
