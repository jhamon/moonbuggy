# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1024-azure. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2026-12-26 | 2bf7904 | speed |    0.69 | 96 |    138.8 |
| 2026-12-26 | 2bf7904 | fixture |    8.48 | 29 |      3.4 |
