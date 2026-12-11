# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1020-azure. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2026-12-11 | 0da5d4c | speed |    0.91 | 96 |    105.8 |
| 2026-12-11 | 0da5d4c | fixture |    8.98 | 29 |      3.2 |
