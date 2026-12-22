# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1024-azure. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2026-12-22 | f1c8745 | speed |    1.30 | 96 |     73.9 |
| 2026-12-22 | f1c8745 | fixture |    9.11 | 29 |      3.2 |
