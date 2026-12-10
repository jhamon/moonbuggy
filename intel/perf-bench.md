# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1020-azure. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2026-12-10 | 45134c7 | speed |    1.14 | 96 |     83.9 |
| 2026-12-10 | 45134c7 | fixture |    8.97 | 29 |      3.2 |
