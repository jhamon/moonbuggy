# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1020-azure. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2026-12-12 | 7f5c984 | speed |    0.77 | 96 |    123.9 |
| 2026-12-12 | 7f5c984 | fixture |    8.62 | 29 |      3.4 |
