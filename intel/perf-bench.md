# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1024-azure. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2026-12-19 | ffdec5e | speed |    1.30 | 96 |     74.0 |
| 2026-12-19 | ffdec5e | fixture |    9.21 | 29 |      3.1 |
