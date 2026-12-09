# Disk: `DiskAbove85`, `DiskWillFillIn24h`

**Means:** the VM's root filesystem (200 GB, the whole Always Free block-storage allowance, so it can't grow for free)
is past 85 %, or will be full within 24 h at the last 6 hours' rate. A full disk stops Postgres writes, so ingest
fails and the collector starts spooling on the Pi.

## Confirm
- Grafana *Airspace infrastructure*: "Root disk used", "Disk full in".
- `df -h /`

## Find what grew
Measured 2026-12-08, the usual suspects are not the database:

```bash
sudo du -xh --max-depth=3 /var /srv 2>/dev/null | sort -rh | head -15
sudo docker system df                         # images and build cache from deploys
sudo k3s crictl images | wc -l                # images imported into k3s, one set per deploy
sudo du -sh /srv/airspace/*                   # database, Dagster, Grafana, Prometheus
```

| Where | 2026-12-08 | Notes |
|---|---|---|
| `/var/lib/containerd` (Docker's image store) | 66 GB | 142 images, 49.6 GB reclaimable, plus 20 GB of build cache. Each deploy builds new images and nothing prunes the old ones |
| `/var/lib/rancher/k3s` (k3s's images) | 29 GB | One copy of each image per deploy, imported by `infra/k8s-apply.sh` |
| `/srv/airspace/db-data` | 35 GB | The database. Also appears under `/var/lib/kubelet/pods` through its bind mount: don't count it twice |
| `/srv/airspace-precutover` | 17 GB | Cold copy from the k3s cutover (MK.2), meant to be deleted a week after 2026-11-23 |

## Fix
Safe first: images and build cache can be rebuilt; nothing here deletes data.

```bash
sudo docker builder prune -f --keep-storage 5GB      # build cache down to 5 GB
sudo docker image prune -af --filter "until=72h"     # images not used by a container, older than 3 days
sudo k3s crictl rmi --prune                          # k3s images no running pod uses
```

After that, only with a decision from both of us:
- delete `/srv/airspace-precutover` once the database has run on k3s without problems (it has, since 2026-11-23);
- shorten retention of raw state vectors ([03](../03-data-model.md)) or Prometheus/Loki caps
  ([14](../14-observability.md#resource-budget)).

## Afterwards
If a deploy filled the disk, the deploy needs pruning built in (tracked in [11 Tasks](../11-tasks.md) MO.2).
