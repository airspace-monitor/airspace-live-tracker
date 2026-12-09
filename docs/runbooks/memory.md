# Memory: `NodeMemoryLow`

**Means:** under 10 % of the VM's 12 GB is available for 10 minutes. "Available" includes page cache the kernel can
reclaim, so this is real pressure: next come OOM kills, and Postgres loses the cache it depends on.

## Confirm
- Grafana *Airspace infrastructure*: "Memory", "Memory by pod", "Memory used of limit".
- `free -m` and `kubectl -n airspace top pods --sort-by=memory`

## Fix
1. Find the pod that grew ("Memory by pod" over the last few hours). The known heavy ones: `db-0` (limit 6 Gi),
   `dagster-code` during training runs, `mlflow`.
2. A Dagster job: let it finish or cancel the run in the Dagster UI. Training extracts are bounded per day
   ([ADR-0007](../adr/0007-ml-and-llm-stack.md#sustainability)); a run that isn't is a bug.
3. A service with a leak: `kubectl -n airspace rollout restart deploy/<name>` buys time; open an issue with the graph.
4. Several limits added together exceed the node: lower a limit in `infra/k8s/*.yaml` rather than letting the kernel
   choose what to kill.

## Afterwards
If a pod was OOM-killed, see [pod-restarts.md](pod-restarts.md).
