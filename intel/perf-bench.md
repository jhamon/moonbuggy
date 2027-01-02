# Perf bench
Auto-written by scripts/bench_ci.py. Machine rows: intel/perf-bench.jsonl.

Bench gate: **PASS**. Gate host: Linux 7.0.0-1024-azure. The gate compares runs on the same host only; a host change re-primes the baseline.

| date | commit | suite | wall_s | mut | mut/sec |
|------|--------|------|------:|----:|--------:|
| 2027-01-02 | 4602e68 | speed |    1.32 | 96 |     72.9 |
| 2027-01-02 | 4602e68 | fixture |    8.98 | 29 |      3.2 |
