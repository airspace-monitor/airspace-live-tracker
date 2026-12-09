# Telemetry: `TargetDown`, `TelemetryMissing`

**Means:** `TargetDown`: one scrape target hasn't answered for 5 minutes. `TelemetryMissing`: no samples at all
from Alloy or node-exporter for 5 minutes: either the collector is down, or Prometheus is not receiving, and every
other alert is blind until this is fixed. That is why it is critical.

## Confirm
```bash
kubectl -n airspace get pods -l 'app in (alloy,prometheus,node-exporter,kube-state-metrics)'
bash infra/check-telemetry.sh                                  # from the repo checkout on the VM
kubectl -n airspace logs deploy/alloy --tail=100 | grep -i '"level":"\(error\|warn\)'
kubectl -n airspace port-forward deploy/alloy 12345           # Alloy UI: targets and pipeline health
```

## Fix by cause
| Cause | Sign | Fix |
|---|---|---|
| Alloy down or crash looping | pod not Ready | Logs usually name the config line; `alloy validate` runs in CI, so check for a config that only fails at runtime (RBAC, DNS) |
| Prometheus not accepting writes | Alloy logs `remote_write` errors (5xx, connection refused) | `kubectl -n airspace logs deploy/prometheus`; a full or corrupt TSDB volume shows there ([disk.md](disk.md)) |
| One target down | `TargetDown` for one `job` | That pod is not Ready, or its `metrics` port changed name |
| cAdvisor down | `job="cadvisor"` down | Alloy's ClusterRole needs `nodes/proxy`; the API server must be reachable as `kubernetes.default.svc` |
| Labels renamed | dashboards empty, `exported_pod` labels in Prometheus | `honor_labels = true` was removed from the pod scrape in `infra/observability/alloy/vm.alloy` |

## Afterwards
If metrics were missing for long, say so on anything that depends on that window (SLO reports, the final report's
figures).
