# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1020-azure. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2026-11-30 | 54e0bc6 | speed |    0.79 | 96 |    121.0 |
| 2026-11-30 | 54e0bc6 | fixture |    8.61 | 29 |      3.4 |
