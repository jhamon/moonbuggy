# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1024-azure. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2026-12-20 | b67ad22 | speed |    1.28 | 96 |     74.8 |
| 2026-12-20 | b67ad22 | fixture |    8.99 | 29 |      3.2 |
