# ML

Offline ML data/feature/evaluation code. Nothing here is a serving path yet.

| Directory | Milestone | What it contains |
|---|---|---|
| `eta/` | M4.6 | ETA training-row SQL, shared feature functions, B0/B1 baselines and a CSV runner |
| `destination/` | M4.10 | destination accuracy evaluation, nearest-airport baseline and the route-lookup model card |

The pure feature functions are shared between training and the future serving path; do not
reimplement them in the stream-worker.

## Tests

```bash
uv run pytest ml
uv run ruff check ml
```
