#!/bin/bash
# Checks that metrics flow end to end (docs/14-observability.md, step O2): Alloy scrapes every
# expected job into Prometheus, and the label shapes that alerts and dashboards match on are
# there. Used by CI's k8s job after a deploy, and on the VM after a deploy by hand. Retries for up
# to 5 minutes while the first scrapes arrive.
# Usage: infra/check-telemetry.sh
set -euo pipefail

NS=airspace
EXPECTED=(alloy prometheus node-exporter kube-state-metrics cadvisor)

# URL-encoded PromQL. Shapes: the root filesystem from node-exporter (disk alerts), and
# kube-state-metrics' own pod labels, not renamed to exported_pod by the scrape (pod alerts).
UP_BY_JOB='count%20by%20(job)%20(up%20%3D%3D%201)'  # count by (job) (up == 1)
SHAPES=(
  'node_filesystem_size_bytes%7Bmountpoint%3D%22%2F%22%7D'
  'kube_pod_container_resource_limits%7Bnamespace%3D%22airspace%22%2Ccontainer%3D%22prometheus%22%7D'
)

# wget is in the Prometheus image (busybox); no jq needed on the host.
query() {
  kubectl -n "$NS" exec deploy/prometheus -- wget -qO- "http://localhost:9090/api/v1/query?query=$1"
}

for attempt in $(seq 1 30); do
  up=$(query "$UP_BY_JOB" | grep -o '"job":"[^"]*"' | cut -d'"' -f4 | sort || true)
  missing=()
  for job in "${EXPECTED[@]}"; do
    grep -qx "$job" <<<"$up" || missing+=("job $job")
  done
  for shape in "${SHAPES[@]}"; do
    query "$shape" | grep -q '"result":\[{' || missing+=("series $shape")
  done
  if [ ${#missing[@]} -eq 0 ]; then
    echo "metrics flowing for: $(tr '\n' ' ' <<<"$up")"
    exit 0
  fi
  echo "attempt $attempt: waiting for ${missing[*]}"
  sleep 10
done

echo "telemetry check failed; jobs up: ${up:-none}" >&2
kubectl -n "$NS" logs deploy/alloy --tail=50 >&2 || true
exit 1
