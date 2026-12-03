# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1020-azure. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2026-12-03 | 0ca5fe6 | speed |    0.95 | 96 |    100.8 |
| 2026-12-03 | 0ca5fe6 | fixture |    9.03 | 29 |      3.2 |
