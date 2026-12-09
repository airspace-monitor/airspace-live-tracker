# Pods: `PodCrashLooping`, `PodOOMKilled`, `DeploymentUnavailable`

**Means:** a container restarted 3 or more times in 15 minutes, was killed for exceeding its memory limit, or a
Deployment has been short of ready replicas for 15 minutes.

## Confirm
```bash
kubectl -n airspace get pods -o wide
kubectl -n airspace describe pod <pod> | sed -n '/Last State/,/Ready/p'   # exit code, reason (OOMKilled, Error)
kubectl -n airspace logs <pod> --previous --tail=100                       # the crashed container's last words
kubectl -n airspace get events --sort-by=.lastTimestamp | tail -20
```
Grafana *Airspace infrastructure*: "Restarts in range", "Memory used of limit".

## Fix by cause
| Cause | Sign | Fix |
|---|---|---|
| OOM kill | `Reason: OOMKilled`, memory near 100 % of limit | Raise the limit in `infra/k8s/<service>.yaml` if the node has room ([memory.md](memory.md)), or fix the query or job that loads too much |
| Database unreachable | logs: connection refused or timeouts to `db:5432` | Check `db-0` first; everything depends on it |
| Bad deploy | restarts began at a deploy, `ImagePullBackOff` or a startup traceback | Roll back: revert the merge on `main` (deploy follows), or `kubectl -n airspace rollout undo deploy/<name>` for a quick fix |
| Failing probe | `Liveness probe failed` in events | The process is alive but slow: check CPU throttling and the probe's endpoint |
| Pending pod | `DeploymentUnavailable`, pod `Pending`, event `Insufficient memory` | Requests don't fit the node: lower requests or remove something |

## Afterwards
A crash loop on the live path (ingest-api, stream-worker, public-api, db) gets a postmortem.
