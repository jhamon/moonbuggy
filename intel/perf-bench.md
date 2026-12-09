# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1020-azure. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2026-12-09 | e0d7ab4 | speed |    0.92 | 96 |    104.1 |
| 2026-12-09 | e0d7ab4 | fixture |    8.95 | 29 |      3.2 |
