# ADR-0004 · Host the server on Oracle Cloud Always Free

**Status:** accepted · 2026-10-29 · revised 2026-10-31 · the Compose part is superseded by [ADR-0005](0005-single-node-k3s.md) (2026-11-22); the VM and its hosting stay

## Context
The first plan was a Hetzner CX33 (4 vCPU, 8 GB, 80 GB, €8.99/month). In October 2026 it is listed as currently not available; the closest orderable plan costs €35.99/month. Azure's $100 student credit covers only about 6 weeks of an 8 GB VM.

## Decision
Run the server on Oracle Cloud Infrastructure Always Free in `eu-frankfurt-1`: one `VM.Standard.A1.Flex` with 2 OCPU (ARM), 12 GB RAM and 200 GB block storage, Ubuntu 24.04. Upgrade the tenancy to Pay As You Go with a €1 budget alert. If no A1 capacity is obtained by the end of week 1, use a Contabo Cloud VPS 10 (~€5/month, amd64) instead.

## Consequences
- €0 hosting with more RAM and disk than the original plan.
- Every image is built for arm64 and amd64, so switching to the fallback changes nothing but the host.
- 2 cores are enough for a mostly idle workload with short bursts; heavy jobs (training at 03:00, backup at 04:00) are scheduled apart.
- SSH is only reachable over Tailscale. While the project is private no inbound ports are open ([D3](../11-tasks.md#decided-while-building)); before a public launch, ingress opens to Cloudflare's IP ranges only ([01](../01-architecture.md#networking-and-security)).
- Alternatives considered:
  - Hetzner CPX32 (€35.99): works but costs more than every other option.
  - Azure B2as_v2 (~$63/month after credit): over budget.
  - A home PC behind Cloudflare Tunnel: €0, but home uptime would decide everything, which is a weak story for a cloud course.

## Deployment strategy and sustainability
- **Serverless vs containers vs a VM.**
  - The workload never idles. The collector uploads every 90 s, the stream-worker keeps a `LISTEN` connection, the map holds SSE connections open, and Postgres must run all the time.
  - Serverless (Cloud Run, Lambda, Functions) would never scale to zero, would need a managed database (paid, and without TimescaleDB compression, [ADR-0003](0003-postgres-timescale-as-single-store.md)), and bills per request and per second for work that runs anyway.
  - Containers on one VM keep everything on one machine already running. Serverless would fit only a bursty, mostly idle part; we have none large enough to split out.
- **ARM.** Ampere A1 cores give more work per watt than comparable x86 VMs, and every image is built for arm64. We use spare free-tier capacity on hardware that runs anyway, so the marginal footprint is small.
- **Region.** `eu-frankfurt-1` is close to the data and the users (Vienna, Bratislava, Budapest), so latency is low and nothing crosses continents.
  - Its grid is carbon-intensive: Germany averaged roughly 350–400 gCO₂e/kWh in recent years, while Nordic regions such as `eu-stockholm-1` stay below about 50 (yearly averages, Electricity Maps).
  - Oracle's Always Free resources exist only in the home region chosen at sign-up, and A1 capacity was available in Frankfurt. Moving to a greener region would mean a new tenancy, or paying.
  - We compensate in operation instead: carbon-aware deferral and eco mode ([ADR-0006](0006-carbon-aware-operations.md)).
- **Measured footprint** (2026-12-01 to 12-02, a normal day):
  - All 1,339 job runs: 0.0034 kWh and about 1.1 gCO₂e (CodeCarbon, process CPU).
  - All pods: about 0.043 kWh and 13.5 gCO₂e, of which dagster-code is about 75% and Postgres about 16% (pod CPU × 3.125 W per core × the simulated signal).
  - These are marginal CPU estimates. The VM's idle baseline and the hardware's embodied carbon are not included.
- **Cost:** €0 a month for hosting, R2 under the 8 GB free tier, and about €1 for the domain once it is registered ([01](../01-architecture.md#cost-level-1-per-month-excl-vat)).
