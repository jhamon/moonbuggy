# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1020-azure. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2026-11-29 | 6392ae6 | speed |    1.02 | 96 |     93.8 |
| 2026-11-29 | 6392ae6 | fixture |    9.29 | 29 |      3.1 |
