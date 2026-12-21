# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1024-azure. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2026-12-21 | 4efe23c | speed |    1.29 | 96 |     74.7 |
| 2026-12-21 | 4efe23c | fixture |    9.15 | 29 |      3.2 |
