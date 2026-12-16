# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1020-azure. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2026-12-16 | 14ff66a | speed |    1.29 | 96 |     74.2 |
| 2026-12-16 | 14ff66a | fixture |    8.89 | 29 |      3.3 |
