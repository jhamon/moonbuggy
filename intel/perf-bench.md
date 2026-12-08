# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1018-aws. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2026-12-08 | f4939b1 | speed |    0.82 | 96 |    117.1 |
| 2026-12-08 | f4939b1 | fixture |    9.42 | 29 |      3.1 |
