# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1020-azure. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2026-12-07 | bfa5f38 | speed |    1.05 | 96 |     91.4 |
| 2026-12-07 | bfa5f38 | fixture |    9.12 | 29 |      3.2 |
