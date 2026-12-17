# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1020-azure. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2026-12-17 | 62a5dcc | speed |    1.16 | 96 |     82.7 |
| 2026-12-17 | 62a5dcc | fixture |    9.07 | 29 |      3.2 |
