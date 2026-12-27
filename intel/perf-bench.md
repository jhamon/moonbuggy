# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1024-azure. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2026-12-27 | cb70cd7 | speed |    1.01 | 96 |     95.3 |
| 2026-12-27 | cb70cd7 | fixture |    8.91 | 29 |      3.3 |
