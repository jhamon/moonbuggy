# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1024-azure. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2027-01-01 | 7ab7d45 | speed |    0.80 | 96 |    119.9 |
| 2027-01-01 | 7ab7d45 | fixture |    8.86 | 29 |      3.3 |
