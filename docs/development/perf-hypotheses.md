# Performance hypotheses (milestone M2.2)

**Rule:** every entry states its predicted saving *before* the change is
attempted, and records the actual saving afterwards — including for attempts
that were abandoned. Wrong predictions stay in this document. The record of
what did *not* work is the part that compounds; deleting it leaves a document
that says every idea was good, which is both useless and false.

**Why the rule exists.** [benchmark-results.md](../benchmark-results.md) records
two Phase 1 changes implemented on a hunch and measured as noise, with a note
that the profile which would have prevented it was cheap. So: profile first
(`make profile`), predict in writing, then measure with `make ab`, which
declines to call a winner when the confidence intervals overlap.

**CI speed-moat defense (criterion C2)**. `make bench-ci` (wired into `.github/workflows/bench.yml`, daily) runs the
comparative bench and gates moonbuggy's own speed. The wall gate: the speed
workload's wall-clock must not regress past `WALL_SLACK` (1.8x, calibrated in
H36 to the observed cross-night min-of-3 spread) times the last committed
`intel/perf-baseline.json` (primed on the first green run) — and (H35) a
crossing fails the gate only when it repeats on the immediately preceding
same-host night; a lone crossing passes with a loud WARNING naming the next
nightly run as the decision point. The ratchet-down is symmetric: the baseline
lowers only after two consecutive nights below the `IMPROVE` (0.95) bar, so a
single lucky min can never arm a trap wall. (H38) The H36 contamination check
against the naive control is also sustained-two-night: a control shift >10%
off its prime flags the draw CONTAMINATED only when the previous same-host
night's control also shifted >10%; a lone-night shift is a watch-note, and a
contaminated (but not a lone-shifted) draw withholds the ratchet — a fast
draw on shifted ground is not evidence the code got faster. A G1-G4 verdict
failure (no longer faster than mutmut) fails the workflow directly. Evidence
travels along the D2 numbers pipe to `intel/perf-bench.jsonl` (`intel/perf-bench.md`
is the legible projection). This is the amplification of the measurement rule, and
the moat defense: a regressed speed bench is caught by CI, not assumed away.
The gate compares wall-clocks only within one host: `verdict()` checks the
`host` field and re-primes the baseline when it changes, so a Darwin-primed
baseline handed to an ubuntu CI runner re-arms instead of false-failing (the
committed baseline is a priming artifact; CI's first run on its own host
overwrites it before the gate has any teeth).


**Where the numbers live.** Every number quoted in this document or in
`benchmark-results.md` must come from a conforming harness-output row — the
versioned contract in `scripts/schemas/harness-output.v1.schema.json`, built
and validated by `scripts/harness_output.py`. That is the single source of
truth for perf numbers (the "D2 numbers pipe"): the suite, wall-clock,
mutants/sec, memory delta, and a hypothesis tag travel together as one row, so
a number is never untethered from the suite it was measured on or the
hypothesis it answers. A change that adds or re-types a field raises the
schema version rather than shifting the shape under a reader.

The synthetic benchmark (`scripts/bench_mutation.py`, `make bench`) is the
development signal and the G1–G4 gate. There is also a second, public-facing
comparison — `scripts/bench_real.py`, `make bench-real` — which runs the same
three tools against a real, widely-used open-source project (more-itertools
v11.1.0) pinned to a fixed commit, so the benchmark page cannot be accused of
measuring only code we wrote. Its moonbuggy measurement emits the same
harness-output row (suite `real-more-itertools-v11.1.0`, reserved `baseline`
tag). It is deliberately much slower than `make bench` — the naive baseline
re-runs the selected tests once per mutant on real code — and that slowness is
the credibility point, not a defect: it is the honest cost selection exists to
avoid.

---

## The profile these are ranked against

`make profile`, commit `d04a777`, five runs per shape, median. Shares of total
wall clock including interpreter startup.

| phase | fast-tests | slow-tests | many-files |
|---|---:|---:|---:|
| in-child test execution | 34.9% | 38.1% | 43.8% |
| per-mutant fork | (see note) | 21.5% | 24.6% |
| coverage pass | 44.2% | 24.8% | 17.1% |
| flaky probe | — | 5.2% | 3.6% |
| interpreter startup | 8.7% | 4.8% | 3.1% |
| parent warm-up | 6.6% | 3.7% | 2.4% |
| planning | 3.8% | 2.1% | 2.5% |
| generation | 0.5% | 0.3% | 1.1% |
| reporting, discovery, cache I/O | <0.5% | <0.5% | <0.5% |
| **unattributed** | **0.5%** | **-0.7%** | **1.4%** |

Absolute medians: fast-tests 0.51s / 84 mutants, slow-tests 0.94s / 84 mutants,
many-files 1.47s / 560 mutants.

Two things the table is being honest about:

- The slow-tests column sums to slightly over 100%. Each phase is the median
  across five runs taken independently, so the columns are medians of medians
  rather than a decomposition of any single run. The error is well under 1% and
  it is left visible rather than normalised away.
- The fast-tests fork/execution split was measured before the split itself was
  fixed (it was collapsing everything into execution), so that one cell is not
  quoted. The other two columns are from the corrected profiler.

**What the profile says, in one line:** the money is in per-mutant work — fork
plus in-child execution is 60–68% of the run — and the coverage pass is the
second-largest single phase. Everything else is small enough that a *perfect*
fix would be invisible.

---

## Register, ranked by predicted saving

Predicted saving is of total wall clock on the shape named, before anything was
tried. Rank order is the order work proceeds in (M2.2.2); a departure is
recorded in the entry.

### H1 — Batch several mutants per grandchild fork

- **Phase:** per-mutant fork (21.5–24.6%)
- **Measured cost of that phase:** 0.20s of 0.94s (slow-tests), 0.36s of 1.47s
  (many-files)
- **Predicted saving:** 12–15% on many-files, 8% on slow-tests
- **Correctness risk:** **high**. Requires restoring a mutated module between
  mutants inside one process. A restore that is subtly incomplete leaves the
  previous mutation in place, and the next mutant is then evaluated against the
  wrong source — reported as a confident status, indistinguishable from a real
  one. This is the exact failure mode the whole design is organised around.
- **Status:** deferred, by documented override of rank order (M2.2.2). The
  predicted saving is the largest on the board and the risk is the only one in
  the register that can produce a wrong status rather than a slow run. Revisit
  only with a mechanism that can *prove* a restore was complete.
- **Actual saving:** not attempted.

### H2 — Faster coverage core (`COVERAGE_CORE=sysmon`)

- **Phase:** coverage pass (17.1–44.2%)
- **Measured cost of that phase:** 0.23s of 0.51s (fast-tests), 0.23s of 0.94s
  (slow-tests)
- **Predicted saving:** 8–12% on fast-tests, 5–8% on slow-tests
- **Correctness risk:** medium. `sys.monitoring` is a different measurement
  backend; if its per-test contexts differ at all from the trace backend's, the
  line→test map changes and selection changes with it. Gated by
  `make check-oracle`, which compares every fixture mutant against hand-written
  labels.
- **Attempted:** yes. **Rejected before measuring**, on the backend's own
  warning:

  > `CoverageWarning: Dynamic contexts aren't supported with core=sysmon;
  > context data may be incomplete (no-sysmon-context)`

  Per-test contexts *are* the line→test map, and the map is the input to
  selection. "Context data may be incomplete" means a covering test can go
  missing, which means running too few tests, which means a false SURVIVED —
  indistinguishable from a real finding. No wall-clock number could justify
  that, so none was collected.
- **Actual saving:** none; not adopted. The prediction of 8–12% was probably
  right about the speed and entirely beside the point.

### H3 — Drop the parent's `import pytest` on the warm-session path

- **Phase:** parent warm-up (2.4–6.6%)
- **Measured cost of that phase:** 0.034s, near-constant across all shapes
- **Predicted saving:** 5–6% on fast-tests, 3% on slow-tests, 2% on many-files
- **Rationale:** `forkserver.warm_up()` imports pytest in the parent so that
  forked children inherit it. On the warm-session path the host imports pytest
  itself anyway, and the parent never runs a test — so the parent's import may
  be paid for nothing. If so it is a free 34ms.
- **Correctness risk:** low. The cold fallback path still needs it, so the
  question is only whether it can be moved rather than removed.
- **Attempted:** yes, adopted (commit `00ac3e0`).
- **Actual saving:** **1.5% on slow-tests, nothing on the other two.**

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.521s [0.514, 0.526] | 0.518s [0.513, 0.534] | indistinguishable |
  | slow-tests | 0.960s [0.957, 0.969] | 0.946s [0.936, 0.954] | **faster 1.02x** |
  | many-files | 1.471s [1.457, 1.498] | 1.485s [1.467, 1.499] | indistinguishable |

  **The prediction was wrong about the mechanism.** The import is *moved into
  the host*, not removed: the host pays it the instant the parent stops. So the
  5–6% predicted on fast-tests — where parent warm-up was 6.6% of the run —
  never had anywhere to come from. The residual win on one shape is most likely
  a smaller parent image to fork, which this did not measure and does not claim
  to have shown. Adopted because it is a real win on one shape and a regression
  on none.

### H4 — Probe only the tests some mutant actually selects

- **Phase:** flaky probe (3.6–5.2%)
- **Measured cost of that phase:** 0.049s of 0.94s (slow-tests)
- **Predicted saving:** 2–3% on slow-tests, 1% elsewhere
- **Rationale:** the probe re-runs the whole suite to find flaky tests, but a
  flaky test only matters if some mutant selects it. On a project where
  selection is narrow, most of the probe is measuring tests whose stability
  nothing will depend on.
- **Correctness risk:** low, but it narrows the M1.4.3 guarantee: a test that
  becomes selected on a *later* run would not have been probed on this one.
  Since the cache is keyed on test file contents, that case comes with a cache
  miss anyway.
- **Attempted:** yes. **Refuted by measurement before implementing.** The union
  of tests selected by *some* mutant was measured on all three shapes:

  | shape | tests | selected by some mutant |
  |---|---:|---:|
  | fast-tests | 90 | 90 (100%) |
  | slow-tests | 90 | 90 (100%) |
  | many-files | 120 | 120 (100%) |

  **The prediction confused two different things.** Selection is narrow *per
  mutant* — that is the whole speed lever — but the union across all mutants is
  the entire suite, because every test covers some mutable line. There is
  nothing for a narrowed probe to skip. This one is worth keeping in the
  register precisely because the reasoning felt obviously right and was not.
- **Actual saving:** none available; not implemented. The restructure it would
  have needed — a second round trip in the warm-session protocol — was never
  paid for.

### H5 — Stop re-reading the module source once per mutant

- **Phase:** per-mutant fork
- **Measured cost of that phase:** part of the 0.20–0.36s fork bucket; the read
  itself is not separately measured, which is itself a reason to expect little
- **Predicted saving:** 1–2% on many-files, under 1% elsewhere
- **Rationale:** `inmemory.mutated_source` reads the file from disk for every
  mutant. 560 mutants over 40 files is 560 reads of 40 distinct files. The page
  cache makes each one cheap, which is why the prediction is small.
- **Correctness risk:** low; a cache keyed on path, mtime and size.
- **Attempted:** yes, adopted (commit `2e1a5c5`). Implementing it turned up the
  reason the obvious version would have done nothing: a process-local cache
  cannot help when every mutant runs in its own forked process and reads
  exactly once. It pays only because the warm host fills it *before* forking.
- **Actual saving:** **indistinguishable on all three shapes.** Predicted 1–2%
  on many-files; the measurement cannot resolve a difference that small from
  seven runs, which is the honest answer rather than a disappointing one.
  Kept: it is strictly less work, it costs one dictionary, and the A/B shows no
  regression on any shape.

### H6 — Avoid the quadratic deep-copy in operator application

- **Phase:** generation (0.3–1.1%)
- **Measured cost of that phase:** 0.016s of 1.47s (many-files)
- **Predicted saving:** under 1% on all three shapes
- **Rationale:** every operator deep-copies the node it is mutating, so a
  single expression with *n* nested operators costs O(n²) node copies. Found
  while writing the M1.4.8 tests: a 6000-term expression took over a minute to
  generate. Real code is not shaped like that, which is why the predicted
  saving on these workloads is under 1% — but the pathological case is real and
  the fix is bounded.
- **Correctness risk:** medium. Operators must not mutate the node they are
  given; a shallower copy that shares structure would let one operator's
  mutation leak into another's.
- **Attempted:** yes, adopted (commit `d661118`). `replace_operator()` in the
  operator registry makes the shallow copy the path of least resistance, so the
  risk is managed by making the correct thing the easy thing rather than by a
  rule nobody rereads.
- **Actual saving:** **indistinguishable on all three shapes** — exactly as
  predicted, which is the one prediction in this register that was right.

  Kept anyway, and the reason is not wall clock on these workloads:

  | case | before | after |
  |---|---:|---:|
  | 1000-term chained expression | 3.0s | 1.0s |
  | moonbuggy's own fast test suite | 5.0s | 2.1s |

  **The quadratic is not gone.** `ast.unparse` of a deeply nested node is still
  O(subtree), and it now dominates: 6000 terms still takes 37s. Splicing only
  the changed token instead of unparsing the whole node would remove it, at the
  cost of changing the operator seam's contract. Recorded as the next lever
  rather than done, because nothing has yet shown it matters on real code.

---

## Results

Six registered, five attempted (M2.2.4 asks for six and four).

| # | hypothesis | predicted | actual | outcome |
|---|---|---|---|---|
| H1 | batch mutants per fork | 12–15% | — | deferred: only entry whose failure mode is a wrong status |
| H2 | `COVERAGE_CORE=sysmon` | 8–12% | — | rejected: incomplete per-test contexts would cause false SURVIVED |
| H3 | drop parent `import pytest` | 3–6% | 1.5% on one shape | adopted |
| H4 | probe only selected tests | 2–3% | 0% available | refuted by measurement |
| H5 | cache module source reads | 1–2% | indistinguishable | adopted |
| H6 | shallow copy in operators | <1% | indistinguishable | adopted |

**Scoreboard for the predictions themselves: one right (H6), one wrong about
the mechanism (H3), one wrong about the premise (H4), one right about the speed
and wrong about whether speed was the question (H2).** That is the point of
writing them down first.

## M2.4 — outcome

**M2.4.1.** Cumulative effect of everything adopted, `3937ded` → `2e1a5c5`:
one shape improved by a statistically significant 1.5%, two unchanged. That is
a real result and a small one, so the second half of M2.4.1 is the honest
reading:

> **The remaining cost is irreducible without a named architectural change.**

The profile says where it lives. In-child test execution plus per-mutant fork
is 60–68% of every run, and both are floors rather than overheads:

- **In-child test execution** is the user's own tests. Making it smaller means
  running fewer of them, and selection already runs the minimum that can kill
  a given mutant. There is nothing left to cut that is not correctness.
- **Per-mutant fork** is one `fork()` plus one `pytest.main()` per mutant. The
  named architectural change that would remove it is H1 — running several
  mutants in one process — and H1 is deferred because an incomplete restore
  between mutants produces a confident wrong status. That is the trade, stated
  plainly: roughly 20% of wall clock is being paid for the guarantee that every
  mutant is evaluated in a process that has seen no other mutation.
- **The coverage pass** (17–25%) is already shared with the warm-up; it was two
  full suite runs in Phase 1 and is now one.
- **The flaky probe** (3.6–5.2%) is the price of M1.4.3, and is a flag away
  from zero for anyone who does not want the guarantee.

**M2.4.2.** No accepted change regressed any shape at all, let alone by 10%.
Every A/B above ran all three shapes for exactly this reason.

**M2.4.3.** `make check-oracle` and `make check-all` pass on `2e1a5c5`.

---

# Second round: H7–H12

The M2.4 conclusion above — "the remaining cost is irreducible without a named
architectural change" — was wrong, and this round is the record of how. It was
right that in-child test execution and per-mutant fork dominated the profile.
It was wrong to read "per-mutant fork" as meaning `fork()`. Most of that bucket
was not the fork at all: it was **work repeated identically inside every
grandchild that the warm host could have done once, before forking.** Three of
the four wins here are the same move applied to three different pieces of that
work.

The first profile ranked phases. What it could not show is that a phase is
made of per-mutant constants, because the profiler measures the host and the
parent, not what happens inside a grandchild. Profiling one warm
`pytest.main` — the thing a grandchild actually does — is what found H10 and
H12, and it took one `cProfile` run:

| in one warm `pytest.main` | share |
|---|---:|
| `_prepareconfig` (config, plugin registration, entry points) | 57% |
| — of which `_mark_plugins_for_rewrite` (walks every installed dist's files) | 26% |
| `gc_collect_harder` (two `gc.collect()` from the unraisable plugin) | 20% |
| collection of the selected node ids | 12% |
| the mutant's own tests | small |

**Lesson for the next round: profile the process that repeats, not only the
process that runs.**

## Register

### H7 — Build the module-to-swap index once, not per mutant

- **Phase:** per-mutant fork
- **Premise, measured first:** `_apply_in_place` found the module to mutate by
  scanning `sys.modules` and calling `Path.resolve()` on every entry. Measured
  at **4.7ms in a process with 250 modules loaded** — more than a fast mutant's
  tests take, paid once per grandchild, scaling with mutant count.
- **Predicted saving:** 10–20% on many-files, 3–6% on the other two
- **Correctness risk:** low. `module_at()` keeps the scan as a fallback, so a
  module imported after the index was built is still found — a miss there
  would be a mutation that silently does not apply, which is a false SURVIVED.
  First entry wins, matching the scan it replaces, because `sys.modules` keeps
  insertion order.
- **Attempted:** yes, adopted (commit `19beea8`).
- **Actual saving:** **faster on all three shapes.**

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.547s [0.535, 0.555] | 0.505s [0.501, 0.516] | **faster 1.08x** |
  | slow-tests | 0.992s [0.979, 1.012] | 0.881s [0.881, 0.897] | **faster 1.13x** |
  | many-files | 1.583s [1.579, 1.590] | 1.364s [1.346, 1.379] | **faster 1.16x** |

  The prediction was right, and right for the stated reason. It is the same
  move as H5 (prewarm in the host, inherit across the fork) applied to a much
  more expensive constant — which is the argument for having kept H5's
  near-zero result on the record.

### H8 — Stop losing 2ms per grandchild to the poll loop

- **Phase:** per-mutant fork
- **Premise:** `_fork_grandchildren` slept 2ms between reap scans, so each
  mutant sat up to 2ms between writing its result and its concurrency slot
  being refilled — and spent a core polling while it did.
- **Predicted saving:** 5–9% on many-files, 2–4% elsewhere
- **Correctness risk:** low but not nil. Replaces the reap condition with
  "the result pipe is readable", and moves timeout enforcement onto the
  `select` timeout. Gated by `make check-robustness`, which is where the
  timeout, self-exiting-test and crash-recovery cases live; all 21 passed.
- **Attempted:** yes, implemented in full and measured. **Discarded.**
- **Actual saving:** **indistinguishable on all three shapes.**

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.506s [0.504, 0.508] | 0.501s [0.500, 0.507] | indistinguishable |
  | slow-tests | 0.898s [0.895, 0.900] | 0.895s [0.886, 0.898] | indistinguishable |
  | many-files | 1.382s [1.375, 1.393] | 1.376s [1.372, 1.377] | indistinguishable |

  **The prediction confused latency with throughput.** The 2ms is real, and it
  is almost entirely hidden: while one grandchild's slot sits idle, the other
  eight are still running, so the delay only costs wall clock in the final
  wave. Multiplying 2ms by the mutant count assumed the mutants were serial.
  They are the one thing in this system that is not.

  Discarded rather than kept-because-tidy. Unlike H5, this one is not
  "strictly less work" — it is *different* work, with the timeout guarantee
  resting on new machinery. A rewrite of the reaping loop that buys nothing
  measurable is not worth the surface area.

### H9 — Dispatch the most expensive mutants first

- **Phase:** per-mutant fork
- **Premise:** grandchildren are dispatched in mutant order; longest-first
  (LPT) scheduling would shorten the tail of the final wave.
- **Predicted saving:** 2–4% on slow-tests
- **Attempted:** no. **Refuted by measurement before implementing**, the same
  way H4 was. The distribution of tests selected per mutant:

  | shape | mutants | selected-test counts |
  |---|---:|---|
  | slow-tests | 84 | 7 (×42), 8 (×42) |
  | many-files | 560 | 0 (×400), 1 (×80), 2 (×80) |

  **There is no cost spread to reorder.** On slow-tests every mutant selects 7
  or 8 tests. On many-files 400 of 560 select nothing at all, and those are
  settled during planning without ever being dispatched, so they are not in
  the schedule LPT would reorder. LPT beats FIFO in proportion to the variance
  in job cost, and the variance here is about 14% on one shape and absent on
  the other.
- **Actual saving:** none available; not implemented.

### H10 — Freeze the warm host's heap before forking

- **Phase:** in-child test execution (which is where a grandchild's
  `pytest.main` overhead lands, not only the tests)
- **Premise, measured first:** `pytest.main` calls `gc.collect()` twice on its
  way out, from the unraisable-exception plugin's unconfigure hook. In a warm
  host holding pytest, coverage and the whole suite that walks ~25000 tracked
  objects. `cProfile` put the pair at **20% of one warm `pytest.main`**, and
  every grandchild paid it — for objects it inherited and cannot have changed.
- **Predicted saving:** 10–20%, largest on the mutant-heavy shapes
- **Correctness risk:** low, and bounded rather than absent. `gc.freeze()`
  moves the current heap into a permanent generation collection skips.
  Garbage the mutant's own tests create is still tracked and still collected,
  so the unraisable plugin still sees the only garbage that can say anything
  about this mutant. A reference cycle created *before* the freeze will never
  be collected in a grandchild, so a `__del__` on one of those will not run —
  those are the host's own infrastructure objects, none of which the mutation
  has touched. Deliberately not `-p no:unraisableexception`, which would have
  been faster still and would have been rejected on H2's grounds: a mutant
  that manifests only as an unraisable exception would be reported SURVIVED.
- **Attempted:** yes, adopted (commit `9dea0c4`).
- **Actual saving:** **the largest single win in either round.**

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.534s [0.524, 0.537] | 0.465s [0.461, 0.469] | **faster 1.15x** |
  | slow-tests | 0.919s [0.906, 0.926] | 0.698s [0.690, 0.705] | **faster 1.32x** |
  | many-files | 1.376s [1.374, 1.392] | 0.933s [0.918, 0.952] | **faster 1.47x** |

  Larger than predicted, and the micro-benchmark says why the prediction was
  low. One warm `pytest.main` went 18.2ms to 13.2ms in isolation — 27%. But
  `gc.collect()` costs more when the machine is busy and the pages are shared
  across nine concurrent grandchildren, and copy-on-write traffic from the
  collector writing to inherited object headers is a cost the isolated
  measurement never sees at all.

### H11 — Import coverage once, in the parent, before forking

- **Phase:** coverage pass (32.7–38.3% after H7/H10/H12 — the largest phase in
  the re-taken profile)
- **Premise, measured first:** the warm-session path imported `coverage`
  **twice, serially, both on the critical path**: the host imports it when
  pytest-cov starts the instrumented run, and the parent imports it again in
  `read_coverage_data` once the host has handed back its evidence. `import
  coverage` measured at ~36ms.
- **Predicted saving:** 8% on fast-tests, 4–6% on the other two
- **Correctness risk:** low. Importing coverage starts no measurement and
  builds no `Coverage` object, so the host still builds its own from scratch;
  and coverage is not the project under mutation, so the rule the parent
  actually has to obey — never import the code being mutated — is untouched.
- **Attempted:** yes, adopted (commit `4275384`).
- **Actual saving:** **faster on all three, and smaller than predicted.**

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.431s [0.430, 0.431] | 0.416s [0.414, 0.417] | **faster 1.04x** |
  | slow-tests | 0.624s [0.623, 0.624] | 0.610s [0.605, 0.613] | **faster 1.02x** |
  | many-files | 0.814s [0.812, 0.816] | 0.801s [0.795, 0.801] | **faster 1.02x** |

  About 14ms, not the 36ms predicted: `coverage`'s submodules are imported
  lazily, so the two imports were never duplicating the whole cost — only the
  part both paths reach.

  **This is the exact inverse of H3, and the two do not contradict each
  other.** H3 removed a parent import of work *the host was going to do
  anyway*, and the import simply moved. H11 adds a parent import of work *the
  parent was going to do anyway*, and one of the two copies genuinely
  disappears. The test is not "should the parent import less" but "how many
  times does this import happen on the critical path".

### H12 — Stop recomputing the assert-rewrite plugin list per mutant

- **Phase:** in-child test execution
- **Premise, measured first:** to decide which installed plugins to mark for
  assertion rewriting, pytest walks the file list of every installed
  distribution. `cProfile` put `_consider_importhook` at **26% of one warm
  `pytest.main`**. The answer is identical for every mutant in the run.
- **Tried once before, and reverted.**
  [benchmark-results.md](../benchmark-results.md) records `--assert=plain` as
  one of two Phase 1 changes that "measured as noise" — the same flag, giving
  the opposite verdict. Both readings are correct, for two reasons that
  compound:

  - **It was measured against a different architecture.** Phase 1 had no warm
    session; each mutant was a cold fork that imported the test modules
    itself, so the flag's saving was buried under ~139ms per mutant of import
    work that the warm session has since removed. What was noise beside 139ms
    is 26% of a 18.2ms warm `pytest.main`.
  - **It was measured with an instrument that could not resolve it.** Phase 1
    predates `make ab`, and `ab_compare.py`'s own docstring names those single
    runs as the reason it exists. "Measured as noise" then meant "one run did
    not obviously move", not "seven interleaved runs put the intervals on top
    of each other".

  Worth stating rather than quietly re-adopting: a change rejected once is not
  rejected forever, but the entry that rejected it should say what changed.
  What changed here is the architecture it sits in and the instrument it is
  measured with — not the argument for it.
- **Predicted saving:** 8–15%
- **Correctness risk:** low, on two independent grounds, and only the warm
  grandchild passes `--assert=plain`. The host imported and rewrote every test
  module during the coverage pass, so the mutant run re-imports none of them;
  and the host's rewrite hook is still in the grandchild's `sys.meta_path`
  across the fork, so a module that did import late would be rewritten by it
  regardless. The cold path keeps rewriting — there the child really does
  import test modules fresh, and it is the fallback rather than the hot path.
  Gated by `make check-oracle`, `make check-robustness` and
  `make check-properties` (500 examples per invariant); all passed.
- **Attempted:** yes, adopted (commit `5c240ac`).
- **Actual saving:** **faster on all three shapes**, at the low end of the
  prediction because H10 had already landed and the two overlap.

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.459s [0.456, 0.461] | 0.445s [0.444, 0.450] | **faster 1.03x** |
  | slow-tests | 0.688s [0.684, 0.690] | 0.638s [0.635, 0.641] | **faster 1.08x** |
  | many-files | 0.927s [0.915, 0.930] | 0.841s [0.835, 0.844] | **faster 1.10x** |

  In isolation the flag took one warm `pytest.main` from 18.2ms to 14.1ms, and
  both together took it to 8.4ms — less than half. Order matters for the
  attribution: measured before H10, H12 would have scored higher and H10
  lower. Each is credited with what it was worth *given what had already
  landed*, which is what the A/Bs above actually measured.

## Results

| # | hypothesis | predicted | actual | outcome |
|---|---|---|---|---|
| H7 | index the module to swap once | 10–20% | 1.08–1.16x | adopted |
| H8 | reap on the pipe, not a 2ms poll | 5–9% | indistinguishable | **discarded** |
| H9 | longest-mutant-first dispatch | 2–4% | 0% available | refuted by measurement |
| H10 | `gc.freeze()` the warm host | 10–20% | 1.15–1.47x | adopted |
| H11 | import coverage once, in the parent | 4–8% | 1.02–1.04x | adopted |
| H12 | `--assert=plain` in the grandchild | 8–15% | 1.03–1.10x | adopted |

**Scoreboard for the predictions: two right (H7, H12), one right about the
direction and low about the size (H10), one right about the direction and high
about the size (H11), one wrong because it multiplied a per-mutant latency by
the mutant count when the mutants run nine at a time (H8), one wrong about its
premise (H9).**

Both of the failures were failures of the same kind the first round had:
reasoning about a cost without measuring whether the thing it multiplies is
actually there. Both were caught before they cost anything — H9 by measuring
the premise for the price of one script, H8 by the A/B refusing to call a 5ms
difference a win.

## Outcome

**Cumulative effect of everything adopted, `569a53a` → `d3270f6`**, measured by
one interleaved `make ab` rather than by multiplying the four individual
results together:

| shape | before | after | verdict |
|---|---|---|---|
| fast-tests | 0.554s [0.550, 0.562] | 0.430s [0.427, 0.435] | **faster 1.29x** |
| slow-tests | 0.989s [0.978, 1.002] | 0.623s [0.618, 0.625] | **faster 1.59x** |
| many-files | 1.534s [1.523, 1.556] | 0.810s [0.808, 0.815] | **faster 1.89x** |

No adopted change regressed any shape, which is why all three ran on every
A/B (M2.4.2).

### What the re-taken profile says now

`make profile` on `d3270f6`, five runs per shape, median:

| phase | fast-tests | slow-tests | many-files |
|---|---:|---:|---:|
| coverage pass | 44.5% | 38.3% | 32.7% |
| in-child test execution | 15.6% | 28.8% | 34.5% |
| flaky probe | 9.4% | 8.3% | 6.8% |
| per-mutant fork | 4.1% | 6.7% | 8.8% |
| interpreter startup | 8.0% | 5.6% | 4.2% |
| planning | 1.0% | 3.2% | 4.7% |
| generation, reporting, discovery, cache I/O | <0.5% | <0.5% | ~2% |
| **unattributed** | **16.6%** | **8.4%** | **6.2%** |

Absolute medians: fast-tests 0.421s / 84 mutants, slow-tests 0.645s / 84
mutants, many-files 0.833s / 560 mutants. The fast-tests column is from a
later run than the other two — the shapes are profiled independently, so this
is three medians rather than one decomposition, the same caveat the first
profile carried.

**Per-mutant fork has gone from 21.5–24.6% to 6.7–8.8%, and the coverage pass
is now the largest phase on every shape.** That reverses the M2.4 ranking, and
it also removes most of what made H1 attractive: batching several mutants per
fork was predicted at 12–15% when the fork bucket was a quarter of the run. It
is now under 9%, and H1's risk — an incomplete restore between mutants
producing a confident wrong status — has not changed at all. **H1 should stay
deferred, and by a wider margin than before.**

### A gate this round does not fix

`make profile` now **fails M2.1.2** ("phases cover ≥ 95% of wall clock") on all
three shapes. That is worth stating precisely, because the obvious reading is
wrong.

The unattributed remainder in **absolute** terms, same machine, same harness:

| shape | `569a53a` | `d3270f6` |
|---|---:|---:|
| fast-tests | 0.0542s | 0.0582s, 0.0699s |
| slow-tests | 0.0576s | 0.0544s |
| many-files | 0.0581s | 0.0513s |

**No time moved into the unattributed bucket.** It sits between 51ms and 70ms
on both sides — two independent profile runs of `d3270f6` are quoted for
fast-tests to show how much of that range is just run-to-run spread. It is
process startup and teardown that the profiler has no span for, chiefly
moonbuggy's own import chain, of which `import pytest` alone is 48ms. The gate
fails because the denominator shrank by 29–47%, not because anything became
less well understood. On this machine `569a53a` already failed it on two of the
three shapes.

The fix is a span covering the import chain and interpreter teardown, so the
phase table accounts for a cost that is now a tenth of a fast run. Recorded as
the next piece of work rather than done, because it is a change to the
measuring instrument and this round's changes should be re-measured with the
instrument they were taken with.

---

# Third round: H13–H20

The second round's lesson was "profile the process that repeats, not only the
process that runs." This round applies it twice more and then runs out of
places to apply it. Two of the four wins are the same move as H5/H7/H10 —
hoist a per-mutant constant into the warm host — and the other two are the
same move applied to *time* rather than work: something that was serial was
made concurrent with something already happening.

The profile this round is ranked against is the one at the end of the second
round (`d3270f6`), re-taken on this machine at `c40862f`:

| phase | fast-tests | slow-tests | many-files |
|---|---:|---:|---:|
| coverage pass | 44.5% | 36.2% | 30.0% |
| in-child test execution | 15.6% | 30.4% | 35.6% |
| flaky probe | 9.4% | 8.6% | 7.0% |
| per-mutant fork | 4.1% | 6.8% | 9.3% |
| interpreter startup | 8.0% | 5.4% | 4.0% |
| **unattributed** | **16.2%** | **11.3%** | **9.1%** |

Absolute medians: fast-tests 0.403s / 84 mutants, slow-tests 0.617s / 84
mutants, many-files 0.866s / 560 mutants.

## Register

### H13 — Run the flaky probe alongside the coverage pass, not after it

- **Phase:** flaky probe (7.0–9.4%)
- **Premise:** the probe is an unmutated suite run whose only purpose is to
  disagree with the coverage run (M1.4.3). It reads nothing the coverage run
  produces and needs no instrumentation. It ran afterwards, in the same warm
  host, purely because both wanted the same process — putting a whole extra
  suite execution on the critical path.
- **Predicted saving:** 5–8% on all three shapes
- **Correctness risk:** low, and arguably negative. The probe compares
  outcomes across separate *runs*; separate *processes* is a strictly weaker
  assumption about shared state. The failure that would matter is the probe
  silently producing nothing, which would drop the M1.4.3 guarantee without
  saying so, so a lost or unforkable child falls back to running the probes
  inline.
- **Attempted:** yes, adopted (commit `3cb5221`).
- **Actual saving:** **faster on all three shapes**, at the top of the
  prediction.

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.409s [0.407, 0.412] | 0.380s [0.375, 0.383] | **faster 1.08x** |
  | slow-tests | 0.608s [0.607, 0.612] | 0.569s [0.565, 0.578] | **faster 1.07x** |
  | many-files | 0.813s [0.807, 0.816] | 0.774s [0.772, 0.780] | **faster 1.05x** |

  The flaky-probe row of the profile is now **0.0%** on every shape: not
  removed, hidden. It is the first entry in this register whose saving came
  from moving work in time rather than deleting it.

### H14 — Build the mutant pytest config once in the host, not per mutant

- **Phase:** in-child test execution (15.6–35.6%)
- **Premise, measured first:** `pytest.main` is `_prepareconfig` — argument
  parsing, plugin registration, entry-point scanning, initial conftest
  loading — followed by a session. `_prepareconfig` measured **4.4ms of an
  11ms warm grandchild**, and its answer is identical for every mutant,
  because the only thing that differs between mutants is which node ids to
  run.
- **Predicted saving:** 8–12%, largest where mutant count is largest
- **Correctness risk:** medium, and specifically **not H1's risk.** Sharing a
  config between mutants *in one process* is the deferred hypothesis, whose
  failure mode is state from one mutant surviving into the next. Nothing is
  shared here: each grandchild gets its own copy-on-write copy of a config
  built before any mutation existed, uses it once, and exits. Two mutants can
  no more see each other's config than they can see each other's
  `sys.modules`. `_prepareconfig` is private pytest API, so a failure to
  build it falls back to a plain `pytest.main`.
- **Checked by** running all three shapes on both refs and diffing every
  mutant's status and tests-run count — **728 mutants, no disagreement** —
  plus `make check-oracle`, `make check-robustness` and
  `make check-properties`. The status-and-tests-run diff is ad hoc, run once
  per hypothesis against two worktrees; it is not a committed script, so its
  evidence lives here in the register rather than in a rerunnable artifact —
  and it shows the two refs agree, not that either ref is correct. Correctness
  is the oracle gates' job (`check-oracle`, `check-fast-path`).
- **Attempted:** yes, adopted (commit `48d4e42`).
- **Actual saving:** **faster on all three shapes.**

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.385s [0.383, 0.388] | 0.376s [0.372, 0.377] | **faster 1.02x** |
  | slow-tests | 0.571s [0.566, 0.573] | 0.519s [0.517, 0.521] | **faster 1.10x** |
  | many-files | 0.767s [0.767, 0.774] | 0.668s [0.659, 0.671] | **faster 1.15x** |

  In isolation one warm run went 10.75ms to 7.78ms. The gradient across the
  shapes is the mutant count, as predicted: fast-tests spends the smallest
  share of its wall clock inside grandchildren and gains the least.

### H15 — Collect only the files the selected node ids name

- **Phase:** in-child test execution
- **Premise, measured first:** with H14 landed, `cProfile` put collection at
  **55% of what was left** of a warm grandchild. `Dir.collect` scans its whole
  directory and asks `pytest_collect_file` about every entry, so a mutant
  selecting two tests in one file still built a `Module` node for all forty
  files in the suite — and `Session.collect` then discarded the thirty-nine it
  had not been asked for.
- **Predicted saving:** 8–12% on many-files, near zero on the other two, which
  have three test files and nothing to prune
- **Correctness risk:** low. `pytest_ignore_collect` is the supported hook,
  and the set it skips is exactly the set `Session.collect` was going to throw
  away. A path is skipped only when it positively cannot hold a selected test;
  every directory on the way to a selected file, and anything unresolvable,
  collects as before. Real paths on both sides of the comparison, so a project
  under a symlink (`/tmp` on macOS) compares equal rather than skipping
  everything.
- **Checked by** the same 728-mutant status-and-tests-run diff as H14, plus
  `make check-oracle` and `make check-robustness`.
- **Attempted:** yes, adopted (commit `0d20b65`).
- **Actual saving:** **faster on many-files, indistinguishable elsewhere.**

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.366s [0.362, 0.368] | 0.368s [0.367, 0.372] | indistinguishable |
  | slow-tests | 0.512s [0.508, 0.519] | 0.513s [0.511, 0.526] | indistinguishable |
  | many-files | 0.660s [0.651, 0.666] | 0.631s [0.628, 0.634] | **faster 1.05x** |

  The prediction was right about which shape and roughly right about the size.
  Adopted on the same rule as H3: a real win on one shape and a regression on
  none.

### H16 — Freeze the inherited heap at host start, not only before forking

- **Phase:** coverage pass
- **Premise:** H10 froze the heap just before the grandchildren are forked. The
  same argument applies one step earlier — everything the host holds at
  startup came from the parent, none of it is garbage the coverage run can
  produce, and it was still being walked by every collection the coverage pass
  triggered.
- **Predicted saving:** 1–3%
- **Correctness risk:** low, and the same bounded consequence H10 documented:
  a reference cycle created before the freeze is never collected in this
  process, and those are the parent's own infrastructure objects.
- **Attempted:** yes, adopted (commit `8535999`).
- **Actual saving:** **1.02x on two shapes, indistinguishable on the third.**

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.370s [0.367, 0.373] | 0.363s [0.360, 0.365] | **faster 1.02x** |
  | slow-tests | 0.519s [0.513, 0.520] | 0.514s [0.507, 0.517] | indistinguishable |
  | many-files | 0.631s [0.629, 0.635] | 0.619s [0.619, 0.620] | **faster 1.02x** |

  Kept on H5's grounds rather than H8's: it is one line, it is strictly less
  work, and no shape is worse for it.

### H17 — Fork the host before the parent generates mutants

- **Phase:** generation (0.4–2.0%) and everything else the parent does before
  it forks
- **Premise:** the parent generates every mutant, then forks the host, then
  sleeps on a pipe for the whole coverage pass. Nothing the host does before
  it hands back evidence depends on the mutants existing — `build_jobs` is the
  first thing that needs them, and it runs after the host is done. So the
  generation could happen in the host's shadow.
- **Predicted saving, by arithmetic before implementing:** exactly the cost of
  generation and no more. Everything else the parent does before forking is
  either needed by the host (the `import pytest` the host inherits) or simply
  moves into the host if deferred (`import coverage`, which is H11 read
  backwards). That put the ceiling at 2.3ms on fast- and slow-tests and 12.2ms
  on many-files — **0.6% to 2.0%**, with 2% the only figure the A/B could hope
  to resolve.
- **Correctness risk:** low for the result, moderate for the code: it turns
  `run_session`'s `mutants` argument into a callable, adds an `after_fork`
  hook to the warm session, and moves the CLI's "nothing to mutate" exit into
  an exception path that now runs with the results file already open.
- **Attempted:** yes, implemented in full and measured. **Discarded.**
- **Actual saving:** **indistinguishable on all three shapes.**

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.364s [0.361, 0.364] | 0.359s [0.358, 0.363] | indistinguishable |
  | slow-tests | 0.510s [0.507, 0.516] | 0.508s [0.502, 0.508] | indistinguishable |
  | many-files | 0.619s [0.617, 0.622] | 0.607s [0.603, 0.617] | indistinguishable |

  The arithmetic was right and the change was not worth making. Discarded on
  H8's rule: this is not strictly less work but *differently shaped* work,
  with a new callback, a new exception and a new failure mode in the CLI, and
  a restructure that buys nothing measurable is not worth the surface area.
  The 728-mutant diff was clean, which is why the reason for discarding it is
  wall clock and not correctness.

### H18 — One grandchild per core, not one fewer

- **Phase:** in-child test execution / per-mutant fork
- **Premise, measured first:** concurrency defaulted to `cpu_count - 1`, the
  core held back being for the process doing the holding back. On the warm
  path there is no such process: while grandchildren run, the parent is
  blocked reading a pipe and the host is blocked in `waitpid`. A sweep from 8
  to 28 concurrent grandchildren on all three shapes showed the curve falling
  to one-per-core and flat past it — 20 and 28 bought nothing over 14.
- **Predicted saving:** 1–2% on many-files, nothing elsewhere
- **Correctness risk:** none; it is a scheduling parameter the `--jobs` flag
  already exposes.
- **Attempted:** yes, adopted (commit `b4d7008`).
- **Actual saving:** **1.02x on many-files, indistinguishable elsewhere** —
  which is what the sweep said before the A/B ran.

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.362s [0.359, 0.363] | 0.362s [0.361, 0.365] | indistinguishable |
  | slow-tests | 0.519s [0.513, 0.522] | 0.516s [0.512, 0.517] | indistinguishable |
  | many-files | 0.624s [0.617, 0.628] | 0.614s [0.609, 0.616] | **faster 1.02x** |

### H19 — Shard the coverage pass across cores

- **Phase:** coverage pass (30.0–44.5%, and the largest phase on every shape)
- **Premise:** the coverage pass is one process running the whole suite under
  instrumentation. Splitting the suite across forked children, each measuring
  its own slice into its own data file, would divide the test execution by the
  number of shards.
- **Predicted saving:** 15–25%
- **Correctness risk:** the one that mattered was thought to be **the map**. A
  line executed at import time is credited to whichever test first imported
  the module, and in a shard that is a different test. A covering test that
  went missing that way is a false SURVIVED — H2's failure mode.
- **Attempted:** no. **Refuted by measurement before implementing**, and not
  for the expected reason. Four parallel shards against one instrumented run,
  median of five, in a process warmed the way the host is:

  | shape | one instrumented run | 4 parallel shards |
  |---|---:|---:|
  | fast-tests | 87.6ms | 108.1ms |
  | slow-tests | 126.1ms | 146.8ms |
  | many-files | 130.5ms | 147.4ms |

  **Sharding is slower on every shape**, because coverage's cost is not mostly
  the tests. Measured on a warm process, the suite alone is 38ms and the same
  suite under coverage is 91ms; almost all of that 53ms is per-process
  start-up, tracer installation and save, and it does not divide. Four shards
  pay it four times, and the part that does divide is the part that was
  already small.

  The map worry, measured at the same time, turned out to be unfounded on
  these workloads: **the combined map was identical, line for line and test
  for test, on all three shapes.** Recorded because it is worth knowing that
  the correctness objection was not the one that killed this.

### H20 — Make the coverage pass's contexts cheaper

- **Phase:** coverage pass
- **Premise:** the coverage pass costs 53ms more than the same suite run
  without instrumentation, on a shape whose tests take 38ms. Three ways to
  attack that, and one to attack what happens after it. All four were
  measured, and all four were refuted before anything was implemented.

  1. **`COVERAGE_CORE=sysmon`, re-checked.** H2 rejected this on the
     backend's own warning about dynamic contexts. Re-checked on coverage
     7.15.4, because H12's lesson is that a rejected change deserves a
     re-check when something has changed. Nothing has: the warning is
     verbatim the same, per-test contexts are still unsupported, and the
     rejection stands for the same reason. It is worth 0.21s → 0.09s on the
     slow-tests suite, and it would buy that by making a covering test able to
     go missing.
  2. **Drive `coverage` directly instead of pytest-cov**, on the theory that
     the plugin's per-phase hooks were the cost. A `Coverage` object started
     by hand, with our own plugin switching context once per test: **92.7ms
     against pytest-cov's 85.9ms.** Slower. pytest-cov is not the overhead.
  3. **Switch context once per test rather than once per phase.** Contained in
     the measurement above — pytest-cov switches at setup, call and teardown,
     and moonbuggy unions the phases anyway, so one switch is the same map.
     One switch per test was not faster. The 18ms that per-test contexts add
     over no contexts at all is the data they record, not the switching.
  4. **Skip the data-file round trip**, having the host serialise the map out
     of its own in-memory data instead of writing SQLite for the parent to
     read back. Measured: `cov.save()` is 1.7ms (fast-tests) to 3.0ms
     (many-files) and `read_coverage_data` is 0.6ms to 4.2ms. A perfect fix
     is worth 7ms on the shape where it is largest — under the A/B's
     resolution, for a change that reaches into pytest-cov's internals.

- **Actual saving:** none available; nothing implemented. **The coverage
  pass's cost is coverage's trace core, and the only thing that removes it is
  the one thing that would break the map.**

## Results

| # | hypothesis | predicted | actual | outcome |
|---|---|---|---|---|
| H13 | probe alongside the coverage pass | 5–8% | 1.05–1.08x | adopted |
| H14 | build the mutant config once | 8–12% | 1.02–1.15x | adopted |
| H15 | collect only the selected files | 8–12% (many-files) | 1.05x | adopted |
| H16 | freeze the heap at host start | 1–3% | 1.02x on two shapes | adopted |
| H17 | fork before generating mutants | 0.6–2% | indistinguishable | **discarded** |
| H18 | one grandchild per core | 1–2% (many-files) | 1.02x | adopted |
| H19 | shard the coverage pass | 15–25% | slower | refuted by measurement |
| H20 | cheaper coverage contexts (4 ways) | — | none available | refuted by measurement |

**Scoreboard for the predictions: three right (H15, H17, H18), one right about
the direction and low about the size (H13 and H14 both landed at or past the
top of their range on the shapes that mattered), one right and unhelpfully so
(H16), and one badly wrong (H19).**

H19 is the instructive failure, and it is the same mistake as H8 in a new
costume. H8 multiplied a per-mutant latency by the mutant count without
checking whether the mutants were serial. H19 divided a phase by the shard
count without checking what fraction of the phase actually scaled with the
work being divided. Both were caught for the price of one measurement, before
any code existed — which is the only reason this round has one discarded
branch instead of three.

H17 is the other kind of entry worth keeping: the arithmetic said the ceiling
was 2% before a line was written, it was implemented anyway, and the A/B
agreed with the arithmetic. Recording it stops the next round rediscovering
that the parent's pre-fork work is not where the time is.

## Outcome

**Cumulative effect of everything adopted, `c40862f` → `274c1af`**, one
interleaved `make ab` rather than the four individual results multiplied
together:

| shape | before | after | verdict |
|---|---|---|---|
| fast-tests | 0.409s [0.408, 0.415] | 0.365s [0.361, 0.369] | **faster 1.12x** |
| slow-tests | 0.609s [0.607, 0.612] | 0.508s [0.504, 0.512] | **faster 1.20x** |
| many-files | 0.801s [0.794, 0.815] | 0.616s [0.609, 0.625] | **faster 1.30x** |

No adopted change regressed any shape, which is why all three ran on every
A/B (M2.4.2). `make test`, `make check-oracle`, `make check-robustness` and
`make check-properties` pass on `274c1af`.

### What the re-taken profile says now

`make profile` on `274c1af`, five runs per shape, median:

| phase | fast-tests | slow-tests | many-files |
|---|---:|---:|---:|
| coverage pass | 50.2% | 43.9% | 38.5% |
| in-child test execution | 14.6% | 25.5% | 25.8% |
| per-mutant fork | 5.7% | 9.1% | 12.4% |
| interpreter startup | 8.9% | 6.6% | 5.5% |
| planning | 1.2% | 0.9% | 3.6% |
| generation, reporting, discovery, cache I/O | ~1% | ~0.7% | ~3% |
| flaky probe | 0.0% | 0.0% | 0.0% |
| **unattributed** | **18.3%** | **13.3%** | **11.2%** |

Absolute medians: fast-tests 0.366s / 84 mutants, slow-tests 0.508s / 84
mutants, many-files 0.615s / 560 mutants.

**The coverage pass is now half of a fast run, and H19 and H20 between them
say it is not going anywhere.** What is left of it is coverage's trace core
measuring the user's suite, and every route around that either loses the
per-test contexts the map is made of or costs more than it saves. The next
honest sentence about this phase is that it is one instrumented run of the
user's tests, and moonbuggy already runs it once.

Two things that are now worth more than anything in this round's register:

- **The unattributed bucket has become the second-largest number on the
  fast-tests column at 18.3%, and it is still 67–69ms in absolute terms** —
  unchanged in absolute size across three rounds while the denominator halved.
  The second round already named the fix: a span covering moonbuggy's import
  chain and interpreter teardown. It is now large enough relative to a run
  that continuing to profile without it is measuring three quarters of the
  problem. **This should be the first piece of work in the next round**, and
  it is a change to the instrument, not to the tool.
- **H1 stays deferred, and the case for it keeps weakening.** Per-mutant fork
  is 5.7–12.4%, and in-child test execution — which H14 and H15 have already
  taken a third out of — is 14.6–25.8%. Batching mutants into one process
  would trade the guarantee that every mutant is evaluated in a process that
  has seen no other mutation, for a share of a bucket that two safe changes
  just shrank.

---

# Fourth round: H21–H30

The third round closed by naming its own next piece of work: *"the
unattributed bucket has become the second-largest number on the fast-tests
column at 18.3%… this should be the first piece of work in the next round, and
it is a change to the instrument, not to the tool."* That is where this round
starts, and the instrument fix answers a question three rounds of profiles had
left open.

## The instrument, first

`make profile` has failed M2.1.2 on every shape since the second round. The
missing 51–70ms was **moonbuggy's own import chain**, and it could not be
measured with a `profiler.span()` because it is over before any code that
could open one has been imported. `profiling` is the first module `cli`
imports, so the profiler's clock already started at the top of the chain;
`cli` now records where the chain ends and reports the difference as a phase
(commit `a731cdf`).

Two facts fell out of it immediately, both of which this round's register uses:

| | |
|---|---:|
| `import moonbuggy.cli`, total | 63ms |
| — of which `import pytest`, pulled in transitively through `baseline` | **49ms** |
| — of which every other moonbuggy module | 6ms |

> (2026-08-22 logging) The numbers above are pinned to the state at `a731cdf`.
> Since then `cli.py` was split into a `moonbuggy.cli` package (`cli/`), and the
> import chain was re-measured on this machine: the split version is ~68ms vs
> ~70–83ms for the pre-split module on the same interpreter — no regression. The
> structural fact stands unchanged: pytest is still the dominant (~49ms) cost of
> the chain, pulled in transitively through `baseline`.

**The parent imports pytest on the warm path, and H3 did not stop it.** H3
removed the explicit `forkserver.warm_up()` call and measured 1.5% on one
shape, concluding that the import had merely moved into the host. It had not
moved anywhere: `cli`'s own import chain still pulls pytest into the parent
before `main()` is entered, and always did. That is the real reason H3's
predicted 5–6% "never had anywhere to come from" — a better reason than the
one H3 recorded, and it took the instrument to see it.

M2.1.2 now passes on all three shapes for the first time since the second
round.

## The profile this round is ranked against

`make profile` at `acf9038`, five runs per shape, median:

| phase | fast-tests | slow-tests | many-files |
|---|---:|---:|---:|
| coverage pass | 50.0% | 43.0% | 38.4% |
| in-child test execution | 14.4% | 26.4% | 25.8% |
| import chain | 13.1% | 9.6% | 8.2% |
| interpreter start/teardown | 9.3% | 6.5% | 5.5% |
| per-mutant fork | 6.0% | 9.0% | 12.7% |
| planning | 1.3% | 0.8% | 3.6% |
| generation | 0.6% | 0.4% | 2.0% |
| reporting, discovery, cache I/O, flaky probe | <1% | <1% | ~1% |
| **unattributed** | **4.8%** | **3.8%** | **2.9%** |

Absolute medians: fast-tests 0.362s / 84 mutants, slow-tests 0.501s / 84
mutants, many-files 0.604s / 560 mutants.

### What the repeating processes say

The second round's lesson — profile the process that repeats, not only the
process that runs — is applied here to the two processes nobody had profiled
since: the **warm host's coverage run**, which is now half of a fast run, and
the **warm grandchild** as H14 and H15 left it.

One warm host coverage run, fast-tests, forked from a parent holding pytest
and coverage (median of five, unprofiled):

| | fast-tests | slow-tests | many-files |
|---|---:|---:|---:|
| suite alone, no instrumentation | 106ms | 117ms | 125ms |
| + coverage, no contexts | 167ms | 204ms | 208ms |
| + per-test contexts (what runs today) | 185ms | 221ms | 237ms |
| collect-only, under coverage | 122ms | — | 150ms |

The last row is the finding. **On fast-tests, collection and session setup are
122ms of a 185ms coverage pass, and the 90 tests themselves are the
remainder.** `cProfile` splits that 122ms three ways: `_prepareconfig` ~46ms,
third-party plugins importing themselves lazily at terminal-summary time
~60ms, and actual collection ~16ms.

One warm grandchild is **6.1–6.6ms** for a two-test mutant, against 11ms
before H14 and 18.2ms before H10. `cProfile` puts collection at ~4ms of the
6.3ms and everything else in pytest's session machinery, with nothing
dominant left in it. The per-mutant path is close to its floor; **the host is
not.**

## Register, ranked by predicted saving

### H21 — `--assert=plain` for the coverage pass and the probe

- **Phase:** coverage pass (38.4–50.0%)
- **Premise, measured first:** H12 established that the *grandchild* does not
  need assertion rewriting, because the host has already rewritten every test
  module. The host itself was never questioned. moonbuggy reads exit codes and
  per-test outcomes; it never shows a user an assertion message, so the
  rewritten bytecode's entire product is discarded. Measured on the coverage
  run: 170→146.5ms (fast-tests), 208→183.5ms (slow-tests), 220→191ms
  (many-files).
- **Predicted saving:** 4–6% on all three shapes
- **Correctness risk:** low, and it needs saying precisely, because
  `--assert=plain` sounds like it weakens assertions and does not. A plain
  `assert` still raises `AssertionError` and still fails the test; what is
  lost is only the introspected message, which nothing in moonbuggy reads.
  Coverage is measured over the source directory, not the tests, so a
  difference in the test files' own line numbering could not reach the map.
  The residual risk is H12's in reverse: with the host no longer installing a
  rewrite hook, a test module imported late in a grandchild is not rewritten
  either — same consequence, no message.
- **Checked by** the 728-mutant status-and-tests-run diff, plus `make test`,
  `check-oracle` and `check-robustness`.
- **Attempted:** yes, adopted (commit `f1ddf4a`).
- **Actual saving:** **faster on all three shapes**, at the top of the
  prediction.

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.353s [0.348, 0.356] | 0.328s [0.325, 0.329] | **faster 1.08x** |
  | slow-tests | 0.459s [0.454, 0.468] | 0.433s [0.431, 0.436] | **faster 1.06x** |
  | many-files | 0.542s [0.540, 0.545] | 0.511s [0.510, 0.515] | **faster 1.06x** |

  The one entry in this round whose prediction needed no correction: the
  micro-benchmark said 23–29ms, the phase is 38–50% of the run, and the A/B
  found 23–31ms. Worth noting *why* it was available at all — H12 asked this
  question of the grandchild and got the right answer, and nobody asked it of
  the host for two rounds.

### H22 — Index only the modules that can actually be mutated

- **Phase:** per-mutant fork / the host's serial prewarm
- **Premise, measured first:** `index_modules()` (H7) resolves `__file__` for
  every entry in `sys.modules` — **11.8–12.4ms in the warm host**, over ~700
  loaded modules — when at most the 3 to 40 modules under mutation can ever be
  asked for. `Path(x).resolve()` is 6.28ms over 341 modules; `os.path.realpath`
  is 4.11ms; `os.path.abspath` is 0.10ms and is wrong, because a project under
  a symlink (`/tmp` on macOS) is exactly the case H15 had to handle.
- **Predicted saving:** 2–3% on all three shapes
- **Correctness risk:** low, and bounded by an existing fallback. `module_at()`
  already rescans `sys.modules` on an index miss, so a narrower index can cost
  a scan but cannot produce a wrong answer.
- **Checked by** the 728-mutant diff, `make check-oracle`, `check-robustness`
  and `check-properties`.
- **Attempted:** yes, adopted (commit `0ce2382`).
- **Actual saving:** **1.03x on two shapes, indistinguishable on the third.**

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.333s [0.333, 0.335] | 0.322s [0.321, 0.323] | **faster 1.03x** |
  | slow-tests | 0.442s [0.439, 0.449] | 0.430s [0.428, 0.436] | **faster 1.03x** |
  | many-files | 0.525s [0.517, 0.537] | 0.513s [0.510, 0.520] | indistinguishable |

  Adopted on H3's rule. The shape it does *least* for is the one with the most
  modules to skip, which is the opposite of the obvious guess: many-files has
  the longest parent planning window, so host work removed there is partly work
  removed from slack. That is the H23 interaction arriving one entry early.

### H23 — Prewarm the host while the parent is still planning

- **Phase:** per-mutant fork / planning (0.8–3.6%)
- **Premise, measured first:** the host sends its evidence and then blocks on
  the jobs pipe while the parent reads the coverage data and plans — 4.1ms
  (slow-tests) to 21.6ms (many-files) in which the host does nothing. Only one
  of the three things it does when the jobs arrive actually needs them:
  `prewarm()` needs the module set (0.9ms), while `index_modules()` (11.8ms)
  and `prebuild_mutant_config()` (4.9ms) do not.
- **Predicted saving:** 1–3%, largest on many-files, and **conditional on
  H22**: if H22 lands first there is only ~5ms left to hide, and the honest
  prediction becomes under 1% on two of the three shapes.
- **Correctness risk:** low. Nothing moves between processes; two independent
  pieces of host-local work swap places with a blocking read.
- **Attempted:** yes, adopted (commit `676dce3`), with an ingredient the
  prediction did not anticipate. H22 had already made `index_modules` nearly
  free, so what is worth hiding is no longer the index but **H28's
  collection** — 5–12ms — alongside the config's 4.9ms. The node ids it
  collects from come from the host's own outcome recorder rather than the
  parent's map, which is what makes it possible before the jobs arrive at all:
  the recorder's ids are a superset of anything selection can ask for, because
  the map's tests are exactly those ids unioned with the coverage contexts.
- **Actual saving:** **1.04x on many-files, 1.01x on fast-tests,
  indistinguishable on slow-tests.**

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.308s [0.307, 0.311] | 0.304s [0.301, 0.306] | **faster 1.01x** |
  | slow-tests | 0.418s [0.416, 0.419] | 0.415s [0.410, 0.417] | indistinguishable |
  | many-files | 0.497s [0.496, 0.500] | 0.479s [0.475, 0.484] | **faster 1.04x** |

  The gradient is the planning window, as predicted: many-files plans for 21ms
  and gains most, slow-tests plans for 4ms and gains nothing measurable.

### H24 — Cache the line map's per-module path resolution

- **Phase:** planning (3.6% on many-files)
- **Premise, measured first:** `LineMap._normalise` builds a `Path` and calls
  `.resolve()` on every `select_for`, and `_plan` calls it once per mutant.
  560 mutants over 40 distinct modules is 560 resolves where 40 would do; at
  ~18µs each that is ~10ms of the 21.6ms planning phase.
- **Predicted saving:** 1–2% on many-files, under 0.5% elsewhere
- **Correctness risk:** low; a dict keyed on the module string, within one
  `LineMap` whose project root is fixed at construction.
- **Attempted:** yes, implemented and measured. **Kept, worth nothing.**
- **Actual saving:** **indistinguishable on all three shapes.**

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.307s [0.304, 0.316] | 0.309s [0.306, 0.313] | indistinguishable |
  | slow-tests | 0.417s [0.416, 0.420] | 0.416s [0.415, 0.417] | indistinguishable |
  | many-files | 0.477s [0.476, 0.482] | 0.480s [0.479, 0.484] | indistinguishable |

  **The prediction was right about the milliseconds and wrong about whose they
  were, because H23 had just landed.** H23 fills the parent's planning window
  with host work; planning on many-files is 21ms and the host now has ~15ms to
  do inside it. Shortening planning by 10ms therefore shortens nothing — it
  makes the host the bottleneck of that window instead. **H24 optimises slack,
  and it is slack because H23 put it there.** Measured before H23 it would have
  scored around 1.5% on many-files, and the order these were done in is the
  whole reason it scores zero.

  Kept on H5's and H16's rule rather than discarded on H8's: it is one dict and
  strictly less work, no shape is worse for it, and it is worth something again
  the moment planning returns to the critical path. Recorded as zero rather
  than quietly folded into the round's total.

### H25 — Take pytest out of the parent, and fork the host first

- **Phase:** import chain (8.2–13.1%)
- **Premise, measured first:** 49ms of the parent's 47.5–49.3ms import chain is
  `import pytest`, reached through `baseline`, and on the warm path the parent
  never runs a test. Deferring it **alone is a wash** — the host pays the same
  49ms the instant the parent stops, which is precisely what H3 half-discovered
  — so this only pays if the fork happens *first* and the parent's remaining
  work runs in the shadow of the host's import.
- **Predicted saving, by arithmetic before implementing:** the ceiling is the
  parent's own post-fork work — discovery, generation, and `import coverage` —
  at ~17ms (fast, slow) to ~27ms (many-files), or **2–3%**, and it cannot
  exceed the 49ms shadow it hides in.
- **Correctness risk:** low for the result, moderate for the code. This is H17
  (discarded, "the parent's pre-fork work is not where the time is") with a new
  ingredient: H17 had nothing to hide the parent's work behind, and a deferred
  pytest import creates a 49ms shadow. The parent must still never import the
  code under mutation, which this does not touch.
- **Attempted:** no. **Refuted by arithmetic before implementing, and the
  arithmetic was corrected by H30's measurement.**

  The prediction counted the parent's `import coverage` as work that could hide
  in the shadow. It cannot, and H30 is the proof: when H30 removed that import
  from the parent, **the host stopped inheriting it and paid 16ms for it
  itself** — the coverage-pass phase went 146ms to 162ms. An import the host
  needs is on the critical path wherever it is issued, and forking earlier
  moves it rather than hiding it. The same argument applies to `import
  pytest`, which is the 49ms this entry was built around.

  Strike both imports from the hideable column and what remains is discovery
  plus generation: **2.6ms on fast- and slow-tests, 13.2ms on many-files —
  0.7% to 2.5%.** That is H17's ceiling almost exactly (H17 computed 0.6–2.0%),
  and H17 was implemented in full at that ceiling and measured indistinguishable
  on all three shapes.
- **Actual saving:** none available; not implemented. Two rounds had already
  found that the parent's pre-fork work is not where the time is. This round
  gives the stronger version: **it cannot be, because everything expensive the
  parent does before forking is something the host would otherwise have to do
  itself.**

### H26 — Stop loading third-party pytest plugins

- **Phase:** coverage pass
- **Premise, measured first:** `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` with
  pytest-cov loaded explicitly takes the coverage pass from 167→100ms
  (fast-tests) and 215→149ms (many-files) — **40% of the largest phase, the
  single biggest number in this round's measurements.** In this venv most of it
  is one plugin importing 60ms of itself from `pytest_terminal_summary`.
- **Predicted saving:** 15–20%
- **Expected outcome: rejected on correctness, on H2's grounds.** Recorded
  anyway, and measured first, because the size of the number is the point: the
  plugins are the *user's*, their tests may require them, and a suite run
  without them is not the suite. See the entry for what the measurement is
  actually good for.
- **Attempted:** no, and it never will be. **Rejected on correctness**, and the
  size of the number is exactly why it is written down: 40% of the largest
  phase is sitting there, and it is not available.

  A suite that needs `pytest-django`, `pytest-asyncio` or `anyio` does not run
  without them; a suite that needs none of them may still have a `conftest.py`
  that assumes one is loaded. Running the tests without the plugins the project
  installed is not running the project's tests, and every mutant judged that
  way is judged against a suite the user does not have.

  Two narrower versions, also rejected:

  - **`-p no:terminal`.** Measured at 40ms against the full pass's 167ms — and
    the outcome recorder saw **zero tests**, so the run had not happened. Not a
    trade-off; a broken measurement that the wall-clock number alone would have
    flattered.
  - **`-p no:warnings`.** Rejected without measuring: a project with
    `filterwarnings = error` has tests that pass or fail on a warning, and
    turning the plugin off makes some of them stop failing. H2's failure mode
    exactly.
- **Actual saving:** none available. The honest summary is that **what is left
  of the coverage pass is largely other people's code deciding to import
  itself, and moonbuggy does not get a vote.**

### H27 — Splice the changed token instead of unparsing the node

- **Phase:** generation (0.4–2.0%)
- **Premise:** H6 removed the quadratic deep-copy and recorded the next lever
  in the same breath: `ast.unparse` of a deeply nested node is O(subtree) and
  now dominates generation, with 6000 terms still taking 37s.
- **Predicted saving:** under 1% on fast- and slow-tests, 1–2% on many-files
- **Correctness risk:** medium — it changes the operator seam's contract, which
  is the thing H6 deliberately made hard to get wrong.
- **Attempted:** no. **Refuted by measurement before implementing**, the way H9
  and H19 were. Generation on many-files — the shape where it is largest — is
  **9.5ms for 560 mutants over 41 files**, and `ast.unparse` is **~1.4ms of
  it**; it does not reach the top twelve functions by self time. Walking the
  tree (`_mutate_node`, `iter_child_nodes`) is most of the phase.

  A *perfect* fix is therefore worth 1.4ms of a 478ms run — **0.3%**, an order
  of magnitude below what the A/B can resolve — in exchange for changing the
  seam contract H6 built specifically so one operator cannot leak a mutation
  into another's node.

  Generation also already splices by column offset: `_splice` keeps the rest of
  the line and unparses only the replaced node. The quadratic H6 recorded is
  real and reachable — 6000 terms still takes 37s — but it needs an expression
  no real module contains, and this is the second round to measure that and
  find nothing.
- **Actual saving:** none available; not implemented. H6 predicted "under 1% on
  all three shapes" for its own fix and was right; the follow-up lever it named
  is smaller still on anything anyone runs.

### H28 — Collect once in the host; give each grandchild the collected items

- **Phase:** in-child test execution (14.4–25.8%)
- **Premise, measured first:** with H14 and H15 landed, `cProfile` puts
  `perform_collect` at **~4ms of a 6.3ms warm grandchild** — the largest thing
  left in the process that repeats, and its input is the same suite for every
  mutant.
- **Predicted saving:** 8–15%, largest where mutant count is largest
- **Correctness risk:** medium, and **specifically not H1's**, on H14's
  argument. The collection is performed once in the host, before any mutation
  exists; each grandchild inherits a copy-on-write copy, filters it to its own
  node ids, uses it once and exits. No two mutants share a process, and neither
  can see the other's items any more than it can see the other's `sys.modules`.
  Collected items hold references to modules the mutation will later swap
  functions inside, which is the specific thing to prove is safe rather than
  assume.
- **To be checked by** the 728-mutant status-and-tests-run diff H14 and H15
  used, plus `make check-oracle`, `check-robustness` and `check-properties`.
- **Checked by** exactly that, **and the diff found a real bug before any A/B
  ran.** Twelve mutants on slow-tests went KILLED to SUSPICIOUS. The cause:
  `-x` stopping the run raises `_pytest.main.Failed`, and the first
  implementation caught `_pytest.outcomes.Failed` — two unrelated classes with
  the same name. Every mutant its tests actually killed became a crashed
  grandchild, on the only one of the three shapes whose tests can fail.

  Worth being blunt about what that would have looked like unguarded: a 1.1x
  speed-up, three green gates, and a tool reporting SUSPICIOUS instead of
  KILLED. The fix takes the class off the session object so it cannot drift
  from the one the loop raises. Re-run: **728 mutants, 0 disagreements**, and
  `check-oracle`, `check-robustness` and `check-properties` all pass.
- **Attempted:** yes, adopted (commit `443b696`).
- **Actual saving:** **faster on two shapes, indistinguishable on the third**,
  at the bottom of the predicted range.

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.365s [0.363, 0.368] | 0.364s [0.362, 0.367] | indistinguishable |
  | slow-tests | 0.516s [0.514, 0.520] | 0.477s [0.472, 0.483] | **faster 1.08x** |
  | many-files | 0.622s [0.621, 0.626] | 0.566s [0.562, 0.580] | **faster 1.10x** |

  In isolation the grandchild went **6.3ms to 2.3ms** — a third of what it
  was — for 5–12ms paid once in the host. So why is fast-tests unmoved?
  Because what the A/B measures is the mutant *phase*, not the grandchild, and
  on fast-tests that phase is fork-bound rather than execution-bound. Profiled
  on both sides it goes from 52ms in-child + 22ms fork to 36ms in-child + 35ms
  fork: **74ms to 70ms.** The saving is real and exactly where it was
  predicted; on that shape it is spent waiting for processes instead.

  **The prediction confused the process with the phase** — a third variant of
  the mistake this register keeps recording. H8 multiplied a per-mutant latency
  by the mutant count; H19 divided a phase by a shard count; H28 made a
  repeating process three times faster on a shape where the repeating process
  is not what the wall clock waits for.

### H29 — Exit without running interpreter finalisation

- **Phase:** interpreter start/teardown (5.5–9.3%)
- **Premise, measured first:** the profiler's clock stops at the last line of
  `main()`, and CPython then tears down a process holding pytest, coverage and
  moonbuggy. A process that imports exactly what the parent imports takes 85ms
  wall to exit normally and **72ms to `os._exit(0)` after flushing — 13ms**,
  which is the second half of the "interpreter start/teardown" row.
- **Predicted saving:** 2–3% on all three shapes
- **Correctness risk:** medium, and entirely about buffers. `os._exit` skips
  `atexit`, skips module teardown, and skips flushing — so every stream
  moonbuggy writes must be flushed explicitly first, and the results files
  must already be closed. A missed flush loses the report, which is worse than
  a slow run; it is the one change in this round whose failure mode is silent
  and user-visible.
- **Checked by** the 728-mutant diff plus a run of many-files with stdout
  redirected to a file — the fully-buffered case, which is the one that would
  actually lose output. All 560 report lines, both artifacts and the stderr
  summary arrive intact. `check-oracle`, `check-robustness` and
  `check-fresh-install` pass, the last of which exercises the installed console
  script this repoints.
- **Attempted:** yes, adopted (commit `ae6aeaa`).
- **Actual saving:** **faster on all three shapes**, slightly above the
  prediction.

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.324s [0.321, 0.327] | 0.311s [0.308, 0.312] | **faster 1.04x** |
  | slow-tests | 0.432s [0.430, 0.436] | 0.421s [0.419, 0.425] | **faster 1.03x** |
  | many-files | 0.513s [0.508, 0.519] | 0.500s [0.495, 0.506] | **faster 1.03x** |

  13ms, flat across the shapes, which is what a constant looks like. Worth
  keeping for a reason beyond its size: **it is the only change in four rounds
  to come out of the "interpreter start/teardown" row**, and that row only
  became a place to look when the instrument stopped lumping moonbuggy's import
  chain in with it.

### H30 — Build the map in the host, so the parent never imports coverage

- **Phase:** import chain / planning
- **Premise:** H11 made the parent import coverage *once* rather than twice,
  worth 14ms. The host has coverage imported already and has just written the
  data file; if it reads it back and sends the map, the parent needs coverage
  for nothing at all. `read_coverage_data` is 0.6ms (fast-tests) to 4.2ms
  (many-files) — measured by H20 — so this moves a few ms onto the host's
  critical path to take 14ms off the parent's.
- **Predicted saving:** 2–4%, largest on fast-tests where the import chain is
  the biggest share
- **Correctness risk:** low. The same function reads the same file; only the
  process it runs in changes. The map is already crossing a pipe in the other
  direction as jobs, so nothing new is being trusted to a pickle.
- **Note:** this is H11 read forwards rather than backwards, and it is the
  third time the register has had to ask "how many times does this import
  happen on the critical path" rather than "should this process import less".
- **Attempted:** yes, implemented in full and measured. **Discarded.**
- **Actual saving:** **indistinguishable on all three shapes.**

  | shape | baseline | candidate | verdict |
  |---|---|---|---|
  | fast-tests | 0.324s [0.322, 0.327] | 0.323s [0.320, 0.325] | indistinguishable |
  | slow-tests | 0.433s [0.428, 0.434] | 0.435s [0.429, 0.438] | indistinguishable |
  | many-files | 0.508s [0.507, 0.513] | 0.506s [0.505, 0.508] | indistinguishable |

  It worked exactly as designed and bought nothing, and the profile says
  precisely why. It did remove a verified 14ms `import coverage` from the
  parent — checked directly: afterwards `"coverage" in sys.modules` is `False`
  in the parent at the end of a run. But `prewarm_reader` was never only for
  the parent's own read. **The host inherited that import across the fork**,
  and without it pytest-cov imports coverage inside the host instead:

  | phase, fast-tests | before | after |
  |---|---:|---:|
  | import chain (parent) | 46–48ms | 47ms |
  | coverage pass (host) | **146ms** | **162ms** |
  | planning (parent) | 4.0ms | 3.5ms |

  −14ms in the parent, +16ms in the host, and the host is downstream of the
  parent on one critical path.

  **The general result is worth more than the change was.** The register has
  now asked three times how many times an import happens on the critical path.
  The answer here is **once, and it cannot be moved off it** — a parent import
  is a host import that happened earlier. H3 half-saw this, H11 saw it from one
  side, this sees it from the other, and H25 above is refuted by it.

  Discarded on H8's and H17's rule: not strictly less work but differently
  shaped work — a new pipe payload, a new fallback path, a deleted function —
  for nothing measurable. The 728-mutant diff was clean, which is why the
  reason for discarding it is wall clock and not correctness. Kept on the
  branch `h30-map-in-host` (`eb97ed8`) rather than in the tree.


## Results

| # | hypothesis | predicted | actual | outcome |
|---|---|---|---|---|
| H21 | `--assert=plain` in the coverage pass | 4–6% | 1.06–1.08x | adopted |
| H22 | index only the mutable modules | 2–3% | 1.03x on two shapes | adopted |
| H23 | prewarm the host during planning | 1–3% | 1.01–1.04x on two shapes | adopted |
| H24 | cache the map's path resolution | 1–2% | indistinguishable | kept, worth nothing |
| H25 | defer pytest, fork the host first | 2–3% | 0.7–2.5% ceiling | refuted by arithmetic |
| H26 | stop loading third-party plugins | 15–20% | 40% of a phase | **rejected on correctness** |
| H27 | splice instead of `ast.unparse` | <1–2% | 0.3% ceiling | refuted by measurement |
| H28 | collect once in the host | 8–15% | 1.08–1.10x on two shapes | adopted |
| H29 | exit without finalisation | 2–3% | 1.03–1.04x | adopted |
| H30 | build the map in the host | 2–4% | indistinguishable | **discarded** |

**Scoreboard for the predictions: one exactly right (H21), two right about the
direction and the shapes and low about the size (H23, H29), one right about the
size and wrong about which process would spend it (H28), one right about the
milliseconds and wrong about whose they were (H24), one wrong about its
arithmetic in a way another entry in the same round disproved (H25), and one
that worked perfectly and bought nothing (H30).**

Five adopted, one kept at zero, one discarded after implementation, three not
implemented at all. The three that were never implemented cost one measurement
each and between them would have been a seam-contract change, a correctness
regression and a restructure — which is the argument for the register in one
sentence.

### Three things this round is worth reading for

**1. The instrument was the highest-value change, and it was not a hypothesis.**
Naming the import chain turned a 51–70ms "unattributed" remainder into a phase,
which made "interpreter start/teardown" a number small enough to attack (H29)
and made H25's and H30's arithmetic checkable. The third round predicted this
and it still under-sold it: the fix did not merely restore a gate, it produced
two of the round's ten entries.

**2. Two entries measured zero for the same reason, and it was each other.**
H23 hides host work inside the parent's planning window; H24 shortens that
window. Run in the other order, H24 scores ~1.5% on many-files and H23 scores
less. Neither number is wrong, and neither is a property of the change alone —
**each is credited with what it was worth given what had already landed**, which
is the rule H10 and H12 established and the first time it has produced a zero.

**3. "How many times does this import happen on the critical path" has an
answer now.** Once, and it cannot be moved. H3 removed a parent import and
found the host paid it instead. H11 added one and found half of it genuinely
disappeared. H30 removed the other one and found the host paid it instead —
+16ms in the host for −14ms in the parent. The distinction that survives all
three: an import **both** processes would do is worth hoisting into the parent,
because the fork makes one copy free. An import only the host needs is on the
critical path wherever it is issued, and moving it is not optimising, it is
bookkeeping. H25 was refuted by this without being written.

## Outcome

**Cumulative effect of everything adopted, `0de3fe3` → `fc8563a`**, measured by
one interleaved `make ab` rather than by multiplying the individual results:

| shape | before | after | verdict |
|---|---|---|---|
| fast-tests | 0.362s [0.361, 0.363] | 0.302s [0.301, 0.305] | **faster 1.20x** |
| slow-tests | 0.510s [0.506, 0.511] | 0.415s [0.413, 0.424] | **faster 1.23x** |
| many-files | 0.613s [0.612, 0.616] | 0.478s [0.476, 0.484] | **faster 1.28x** |

No adopted change regressed any shape, which is why all three ran on every A/B
(M2.4.2). `make test`, `make check-oracle`, `make check-robustness`,
`make check-properties` and `make check-fresh-install` pass on `fc8563a`.
`make lint`, `format-check` and `typecheck` could not be run: ruff and mypy are
not installed in this checkout's `.venv`, so those three gates are unverified
here rather than passing.

Across four rounds, on the same machine and the same three workloads:
fast-tests 0.554s → 0.302s, slow-tests 0.989s → 0.415s, many-files 1.534s →
0.478s — **1.8x, 2.4x and 3.2x.**

### What the re-taken profile says now

`make profile` on `fc8563a`, five runs per shape, median:

| phase | fast-tests | slow-tests | many-files |
|---|---:|---:|---:|
| coverage pass | 50.8% | 46.6% | 42.3% |
| in-child test execution | 9.8% | 18.5% | 12.6% |
| per-mutant fork | 8.4% | 11.8% | 20.0% |
| import chain | 16.4% | 12.1% | 10.6% |
| interpreter start/teardown | 6.9% | 5.0% | 4.4% |
| planning | 1.1% | 0.6% | 2.2% |
| generation | 0.7% | 0.5% | 2.5% |
| reporting, discovery, cache I/O, flaky probe | ~0.5% | ~0.4% | ~1.3% |
| **unattributed** | **5.2%** | **4.4%** | **4.1%** |

Absolute medians: fast-tests 0.306s / 84 mutants, slow-tests 0.416s / 84
mutants, many-files 0.482s / 560 mutants.

M2.1.2 passes on slow-tests and many-files and **fails on fast-tests by 0.2
percentage points** (94.8%). Same shape of problem the instrument fix just
solved and a much smaller one: the remainder is 16–20ms in absolute terms on
every shape, unchanged while the denominator fell by another 20%. It is the
gaps between spans — argument parsing, the fork itself, the handful of
statements between `main()` and the first span. Recorded rather than fixed,
because the next round should decide whether a 16ms residue is worth a span or
whether the gate's 95% is simply the wrong number for a 300ms run.

### Where the time is now

**The coverage pass is half of a fast run and it is not moving.** H19, H20 and
now H26 have attacked it from six directions across two rounds. What remains
is: coverage's trace core measuring the user's suite, pytest's own session
setup, and third-party plugins importing themselves — and the only lever big
enough to matter is the one that would run the user's tests without the
plugins the user installed.

**The two next-largest numbers are both about starting a Python process.** The
import chain is 10.6–16.4% and 86% of it is `import pytest`; interpreter
start/teardown is another 4.4–6.9%. H25 establishes that the import cannot be
moved off the critical path, and H29 has already taken the teardown half. What
is left is not a moonbuggy problem.

**Per-mutant fork is now 20% on many-files — the largest it has been since the
second round** — not because forking got slower but because H28 took a third out
of what the forks were waiting for. That is the first time in four rounds that
the fork itself, rather than what happens inside it, is the biggest remaining
per-mutant cost. **H1 is the change that would remove it, and H1 is still
deferred**, on the same grounds and with one new fact against it: H28 shows
that a great deal of per-mutant work can be hoisted into the host *without*
letting two mutants share a process, which is the cheap half of H1's benefit
taken at none of H1's risk.

---

# Fifth round: H31–H32 (C2 speed-moat defense)

This round answers the competitive-intel C2 brief — "run cheap/fast operators
first so doomed mutants die early, plus deeper warm-session reuse" — the same
way the first four rounds answered theirs: with a profile, an in-writing
prediction, and an A/B that refuses to call noise a win. Two prior results
bound the space before anything is attempted:

- **Per-mutant failing-fast is already shipped.** `forkserver._mutant_args`
  passes `-x`, so a mutant whose tests kill it stops at the first failure and
  none of its remaining selected tests run. That is the Rybarski/Cosmic-Ray
  byte-for-byte, and this round's profile confirms it is in place on both the
  cold child and the warm prebuilt/precollected grandchild. So "die early" is
  already true *within* a run.
- **H9 refuted dispatch ordering by selected-test count.** The second round
  measured that on the canonical workloads every slow-tests mutant selects a
  uniform 7–8 tests and every dispatched many-files mutant selects 1–2, so
  there was no cost spread for LPT-style scheduling to reorder.

This round's profile (`make profile`, h31 base) reads the same way at operator
granularity. The worker-level distribution, one real run per shape, `--no-cache`:

| shape | dispatched | operator (n) | killed | selected tests (median) |
|---|---|---:|---:|---:|
| slow-tests | 96/96 | arithmetic_swap (24) | 12 | 8 |
|  |  | boundary (12), comparison_swap (12), condition_negation (12), constant_int (36) | 0 | 8 |
| many-files | 160/640 | boundary (80), constant_int (80) | 0 | 2 |
|  | (480 NO_COVERAGE, settled in planning, never forked) | | | |

The premise both C2 levers rest on — that different operators have different
enough per-mutant costs that running the cheap ones first saves wall clock —
is not supported on the benchmark: every dispatched mutant selects the same
test count. The predictions below are written before any change, per the rule.

### H31 — Dispatch mutants by operator cost, cheap operators first

- **Phase:** per-mutant fork / in-child test execution
- **Premise, measured first:** the table above. Operator cost (`low`/`medium`/
  `high`, declared on each operator and surfaced by `moonbuggy operators`) does
  not, on these workloads, vary the per-mutant test count at all. Dispatch
  order therefore cannot change which work runs concurrently — only which
  slot runs it — and the wall clock is bound by the last wave either way.
- **Predicted saving:** indistinguishable on all three shapes. This is H9's
  refutation re-run with the C2 ordering key (operator cost) instead of H9's
  key (selected-test count), because the brief explicitly proposes the
  operator-tier mechanism and H9 measured a different one. The real-project
  case where cost-ordering could matter — a suite with heterogeneous operator
  costs and a high kill rate — is not one any canonical shape exhibits.
- **Correctness risk:** none. Each grandchild remains an isolated process; the
  ordering only decides which isolated grandchild takes which concurrency
  slot, and results are reassembled by mutant index before any record exists.
  The change is a pure, stable sort of the dispatch queue — no new machinery,
  no new code path, invisible to every output artifact.
- **Decision rule:** adopt only if the A/B shows no regression on any shape
  (it is otherwise "different work for nothing", on H8's rule). If adopted, it
  is adopted *as the C2 defense*, honestly recorded as unproven on the harness
  rather than claimed as a win.
- **Attempted:** yes, adopted (commit `bc2c039`). Implemented as a pure,
  stable sort of the warm host's dispatch queue by operator cost, extracted
  into testable helpers (`_operator_dispatch_rank`, `_cheap_first_order` in
  `forkserver.py`) and pinned by `tests/test_fork_ordering.py`.
- **Actual saving:** **indistinguishable on all three shapes** — exactly as
  predicted, and the prediction was the point of measuring.

  | shape | baseline `8a91638` | candidate `bc2c039` | verdict |
  |---|---|---|---|
  | fast-tests | 0.405s [0.345, 0.421] | 0.397s [0.376, 0.409] | indistinguishable |
  | slow-tests | 0.578s [0.556, 0.602] | 0.594s [0.570, 0.637] | indistinguishable |
  | many-files | 0.818s [0.730, 0.861] | 0.837s [0.702, 0.891] | indistinguishable |

  **Adopted, and adopted honestly.** The decision rule said adopt if no shape
  regresses; none does (the intervals all overlap, and no median moves more
  than ~3%). It is kept *as the C2 defense*, not as a harness win: the
  canonical workloads have no operator-cost spread to exploit (every dispatched
  mutant selects the same test count), so this measurement cannot exhibit the
  benefit the brief describes on real projects, and it is not claimed to have
  found one. What it does prove is that the ordering is free — a stable sort of
  an already-built queue, invisible to every output artifact, with a genuine
  mechanism on any suite where operator cost does vary. This is the H5 rather
  than the H8 reading: strictly-not-worse on the harness, not new machinery for
  nothing. `check-oracle`, `check-fast-path`, `check-cli` and
  `check-pytest-args` pass — verdicts unchanged, as the design claim (variants
  are isolated processes keyed by job index) predicts.

### H32 — Order each mutant's selected tests so the killing one runs first

- **Phase:** in-child test execution
- **Premise:** `-x` stops a doomed mutant at its first failing test. If the
  selected tests were ordered so the most-likely-to-kill ran first, doomed
  mutants would die at test 1. The saving is bounded by how many surplus tests
  currently run before the first failure.
- **Refuted by headroom before implementation, H4's way.** The canonical
  shapes kill 12/96 on slow-tests and 0 on many-files; a killed mutant runs at
  most 8 tests and stops at its first failure already. The total redeemable
  work is a handful of surplus test executions per run — microseconds against
  a sub-second total. There is also no cheap kill-likelihood signal in the
  coverage map to order by. The mechanism is real on high-kill-rate projects
  and untestable on the harness, so nothing is implemented.
- **Actual saving:** none available; not implemented.

### This round's outcome

**Both C2 levers were answered with a measurement, and the answer is the same
for each: the premise is absent on the benchmark.** H31 (dispatch cheap
operators first) was implemented and found free but indistinguishable on all
three shapes — adopted as the C2 defense because it cannot regress and has a
genuine mechanism on real suites. H32 (order each mutant's selected tests to
maximise `-x`) was refuted by headroom before implementation: the canonical
shapes kill 12/96 on slow-tests and 0 on many-files, so the redeemable work is
microseconds. And the "deeper warm-session reuse" half of the brief is
recorded as already at its correctness boundary: every remaining hoistable
per-mutant constant was taken across four rounds (config, collection, source
read, module index, heap freeze), and the two remaining big buckets — per-mutant
fork (H1) and the coverage pass (H26) — are rejected or deferred specifically
because the change that would remove each carries a wrong-status or false-
SURVIVED risk. The failing-fast floor the brief appeals to (`-x`, "a mutant is
killed as soon as one test fails") has been in place since before this round.

One finding is worth more than the adopted change. The benchmark shapes the
A/B is judged on cannot distinguish a "failing-fast operator ordering" from
no ordering at all, because every dispatched mutant selects the same test
count. That is not a failing of the idea — it is a property of the harness —
and it is exactly the kind of measurement this register exists to write down
so the next round does not re-attempt the same free-but-invisible change.

`make test`, `make check-oracle`, `make check-fast-path`, `make check-cli` and
`make check-pytest-args` pass on `bc2c039`. `make lint` and `make format-check`
could not run green on the shared checkout: 12 uncommitted ruff findings in
`scripts/metrics_dashboard.py` and `tests/test_killreason_vocabulary.py`
belong to a concurrent lane's in-flight work, not to this change — every file
this round touched passes `ruff check`, `ruff format --check`, `pydoclint` and
`interrogate` (100%) and `mypy --strict` individually.

---

# Sixth round: H33 (child teardown, the H31 spike's named alternative)

**Where this came from.** The H31 spike's verdict named one shape worth a second
look: single-mutant-per-process with shared suite import — attack *teardown*
rather than the fork boundary. H29 already took the interpreter-finalisation
half of that in round four (13ms flat, adopted). This round asks what remains:
not the fork itself, and not the finalisation, but everything else a
grandchild's wall clock pays for that is not running the user's tests.

### H33 — Compress the per-grandchild non-test overhead (fork-to-entry, swap)

- **Phase:** per-mutant fork
- **Premise, measured first.** A tag-gated diagnostic
  (`MOONBUGGY_TEARDOWN_DIAG`, commit on this branch) appends one JSON line per
  warm-session grandchild decomposing its life into fork-to-entry, swap,
  pytest-import, test run, and result-write, using one monotonic clock and the
  warm host's fork timestamp. Measured on all three shapes plus a heavy-test
  shape (10 modules / 2 functions / 3 tests @ 200k iterations, 160 mutants):

  | shape | wall | children | fork→entry | swap | import | test | write |
  |---|---|---|---|---|---|---|---|
  | fast-tests | 0.325s | 24 | 1.21ms | 1.05ms | 0.01ms | 4.28ms | 0.01ms |
  | slow-tests | 0.471s | 96 | 0.98ms | 0.99ms | 0.01ms | 5.31ms | 0.01ms |
  | many-files | ~0.73s | 160 | 1.09ms | 0.89ms | 0.01ms | 2.39ms | 0.01ms |
  | heavy (10×2×3@200k) | 1.110s | 160 | 1.05ms | 0.83ms | 0.01ms | 13.93ms | 0.01ms |

  The decomposition says where the ~5% the M2.4.1 profile attributed to
  teardown actually lives: **~1.1ms fork→first-statement (fork call, COW page
  copy, scheduler resume) plus ~0.9ms codeswap (`apply_swap`) per grandchild,
  and essentially nothing after the tests end** — the child writes a 5-byte
  payload and `os._exit`s (H29), so there is no interpreter finalisation, no
  atexit, no GC collapse left to attack. The post-test teardown is already
  zero. Import of pytest in the grandchild is 0.01ms (inherited, already
  loaded). Both remaining components are per-child constants: they do not
  scale with test time, so their *share* shrinks as tests get slower
  (2.2ms/1.1s ≈ 0.2% heavy; 2.2ms/0.33s ≈ 0.7% fast-tests wall-share).
- **Predicted saving (written before any implementation):** the only concrete
  lever found is a vfork-style/posix_spawn-adjacent reduction of the
  fork→entry cost and micro-shaving inside `apply_swap`. Optimistically both
  halve: ~1.1ms/child on fast-tests' 24-children/4-slot schedule ≈
  2–3% on fast-tests, ~1% on many-files, <0.5% on slow-tests. Nothing else in
  the measured window is reducible without touching the fork boundary itself
  (H1/H31 territory, verdict risk) or the coverage pass (H26, rejected).
- **Correctness risk:** low-to-medium — it is process-creation mechanics, not
  verdict selection; the payload protocol and the warm-session contract are
  untouched. But the absolute numbers are small enough that an implementation
  must beat the A/B harness's indistinguishability bar on fast-tests, not just
  on the heavy shape where the share is negligible by construction.
- **Attempted:** no. Refuted by headroom before implementation, H32's way.
  The closing measurement reconciles the two instruments: 24 children x
  ~2.2ms/child ≈ 53ms, which matches the profile's `per-mutant fork` phase
  (52ms on fast-tests) exactly — the diagnostic accounted for the whole
  bucket, and the swap microbench (`scripts/_h33_swap_microbench.py`) prices
  the Python work inside it at ~195µs (ast.parse 55µs + enclosing-path 70µs +
  compile 60µs on a 27-line module). So the ~0.9ms gap between the in-process
  swap cost and the grandchild's swap window is **first-touch COW page faults
  after fork**, not Python work — and the fork→entry ~1.1ms is the fork call
  and scheduler resume itself. Three conclusions, in order of reachability:
  1. **Post-test teardown is already zero.** The child writes a 5-byte payload
     and `os._exit`s (H29): no atexit, no GC, no interpreter finalisation
     remains. The teardown the task brief describes has already been taken.
  2. **The Python work in `apply_swap` is ~0.2ms/child.** Even eliminating it
     entirely (a host-precomputed qualname map) buys ~0.2-0.7% of wall — below
     what the A/B harness can distinguish on the shapes it judges.
  3. **The remaining ~2ms/child is fork mechanics and COW first-touch** —
     reducible only by abandoning COW inheritance (posix_spawn/exec), which
     discards the warm host's imported pytest state. That is the fork
     boundary itself: H1/H31 territory, NO-GO by the spike's own findings.
- **Actual saving:** none available; not implemented. The instrument
  (`MOONBUGGY_TEARDOWN_DIAG`) is committed — it is how the next round verifies
  this reading rather than re-measuring it.

---

# Fresh-harness verification run (2026-09-16)

**Purpose.** The honor-system benchmark post
(`blog/content/blog/the-honor-system-benchmark.md`) honestly labels the README
citations (41x over naive, ~1.7x over mutmut) as "a self-report... not re-run on
a fresh harness recently." This section is the receipt that closes that caveat.

**Run receipt.**

- Date: 2026-09-16 (UTC); bench executed 15:30-15:45 UTC.
- Machine: Apple M4 Pro, macOS 15.1.1, host `mac.lan`.
- Commit: `c47170922129f56ef80c391632fd34d2df4a32ec` (origin/main, fast-forward
  of `8f5008e`, the commit the blog citation was aligned to in #72).
- Environment: brand-new worktree at `/tmp/mb-main-bench` with a **fresh venv**
  (not the shared dev checkout), editable install resolving to that worktree's
  own `src/moonbuggy` (verified via `moonbuggy.__path__`), deps installed
  independently: coverage 7.15.4, pytest 9.1.1, pytest-cov 7.1.0,
  pytest-xdist 3.8.0, hypothesis 6.165.9, mutmut 3.7.0.
- Command: `MB_PYTHON=<worktree venv python> python scripts/bench_mutation.py`,
  three consecutive runs on the same clean worktree.
- Pre-bench gates on the same worktree venv: `pytest -q` 579 passed / 146
  deselected (7.18s); `pytest -m slow tests/test_runner.py` 12 passed (40.6s);
  `pytest -m slow tests/test_cli.py` 78 passed (271.8s).

**Speed workload results (per run).**

| run | moonbuggy | mutmut | naive | G2 vs mutmut | vs naive |
|-----|-----------|--------|-------|--------------|----------|
| 1   | 0.58s     | 0.96s  | 22.01s | 1.67x       | 38.0x    |
| 2   | 0.54s     | 0.98s  | 22.32s | 1.82x       | 41.7x    |
| 3   | 0.52s     | 0.96s  | 22.18s | 1.85x       | 43.0x    |

Medians: **0.54s / 0.96s / 22.18s → 1.78x over mutmut, 41.1x over naive.**
G3 held on every run: moonbuggy 96 mutants == naive 96 (no pruning), mutmut
108 (12 extra from non-MVP operators, per the standing like-for-like note).
Slow-workload shape also matched the historical pattern (moonbuggy ~8.3s vs
mutmut ~15.6s).

**Verdict: the cited 41x / 1.7x numbers hold on a fresh harness.** Run-to-run
spread (38-43x) brackets the citation; the median reproduces it. The blog post
was NOT edited — outreach may update the caveat line to "re-run on 2026-09-16,
numbers held" against commit `c471709`, citing this section.

---

# C3 Phase C: batch re-injection CLI surface (2026-09-23)

**Hypothesis (from PR #81's cost model).** The re-injection loop is ~24x
cheaper batched (`moonbuggy run -` at ~5.0s/id) than one-at-a-time (~122s/id),
but nothing on the CLI names what *changed* between an export and a batched
re-measurement. Making batched run-over-ids the documented consumer surface —
with machine-readable verdict transitions — converts a measured primitive into
the closed loop, without touching the runner or the warm-session machinery.

**What shipped (`--against`).** `moonbuggy run - --trace-json --against
survivors.jsonl` pairs each fresh verdict with its export record under a
`reinject` subdocument (`reinject_schema: 1`) with a closed transition token:
`survived->assertion_failed` (a real catch) stays distinct from
`survived->killed_by_error` (not a kill, per closing-the-loop.md) and from
`survived->survived` (no transition). The stderr summary adds
`transitions=...` and `caught=N` (assertion_failed catches only). Exit codes
unchanged; `--flaky-probe 0` is the documented invocation, not a changed
default (flipping it would move SUSPICIOUS semantics — a verdict-behavior
change, out of scope here). Contracts untouched: survivor-export-v1 and
survival-reason-v1 are read, never written.

**Mechanism.** No runner change: the transition is a pure pairing made in
`Verification.trace()` from data both sides already carry. The batch's ~24x
economics are the existing `run -` behavior; this surface only makes its
output consumable at loop scale (51 ids -> one `caught=` number).

**Cost.** Zero on the hot path — `--against` is off by default and the pairing
happens after verdicts exist. The batched-leg numbers (257s / ~5.0s/id for 51
ids, PR #81 receipt) are unchanged by construction: same coverage pass, same
subprocess-per-mutant floor.

**Verified.** mypy --strict, ruff check/format, interrogate 100%,
pydoclint, 598 fast tests, `check-cli` + `test_trace_e2e.py` slow suites, and
two live smoke loops (a strengthened test flips both fixtures to
`survived->assertion_failed caught=2`; the unchanged weak test reads
`survived->survived caught=0`, exit 1). Unit coverage for the token
vocabulary's closure and the KILLED_BY_ERROR-is-not-a-kill derivation in
tests/test_reinject.py; the loop e2e in tests/test_reinject_e2e.py.

---

# H34: speed-moat gate poisoned by single-rep runner noise + baseline ratchet (2026-10-07)

**Prediction (written before the change).** The nightly Bench speed-moat gate
failures since 2026-09-22 are not code regressions. The gate measures the speed
workload with a *single cold run* (`runs: 1` in every archived row), GitHub
shared runners have ~±30% run-to-run scheduling noise on that ~1-2s
measurement, and `bench_ci.py` ratchets the baseline *down* to any run 5%
faster (`IMPROVE = 0.95`). A lucky fast draw permanently lowers the bar; an
ordinary draw then trips the 1.25x wall. Two ingredients of one bug:
unreplicated measurement + a ratchet that trusts it.

**Evidence from run history** (all from Actions logs, not inferred):

| run | date | host | speed wall | outcome |
|-----|------|------|-----------|---------|
| 35703038695 | 09-22 | azure | 1.35s | re-primed (push failed, exit 128) |
| 35835501762 | 09-23 | azure | 1.08s | re-primed (push failed) |
| 35972687187 | 09-24 | azure | 0.98s | re-primed (push failed) |
| 36112721974 | 09-25 | azure | 1.36s | re-primed (push failed) |
| 36229017399 | 09-26 | azure | 1.22s | re-primed (push failed) |
| 36307325579 | 09-27 | azure | 1.37s | re-primed (push failed) |
| 36401953727 | 09-28 | azure | 1.38s | re-primed (push failed) |
| 36548531555 | 09-29 | azure | 1.37s | re-primed (push failed) |
| 36694448672 | 09-30 | azure | 1.39s | re-primed (push failed) |
| 36844051328 | 10-01 | azure | 0.87s | re-primed (push failed) |
| 36988457647 | 10-02 | azure | 1.35s | re-primed (push failed) |
| 37110749853 | 10-03 | azure | 1.03s | re-primed (push failed) |
| 37191297688 | 10-04 | azure | 1.35s | re-primed; #93 fixed the push, so this baseline landed (1.3455) |
| 37292801318 | 10-05 | azure | 1.06s | PASS + **ratcheted baseline down to 1.0642** |
| 37444435414 | 10-06 | azure | 1.52s | FAIL: 1.52 > 1.0642 * 1.25 = 1.33 |

Alternatives ruled out:

- No perf-relevant commit merged in the window; the only source changes are
  M1.1 rig work the speed workload does not exercise, and every run in the
  table ran the *same* image (`ubuntu-24.04`, host `Linux 6.17.0-1022-azure`).
  The Ubuntu 26 migration (from 2026-10-19) has not happened yet.
- The spread 0.87-1.52s (max/min = 1.75x) on identical code+host is runner
  scheduling noise on a single cold ~1-2s subprocess measurement. The local
  Darwin numbers for the same workload are ~0.52-0.55s on the same code.
- PR #93 (6500258) made the failure *visible*: before it the commit-back push
  always failed (`could not read Username ... exit 128`) and baselines never
  landed, so every night re-primed and the gate never had a cross-night bar.
  Once #93 landed, the first ratchet-down (10-05's lucky 1.06s draw) armed the
  trap for 10-06's ordinary draw.

**Prediction if the fix is right.** Measuring the speed workload best-of-3
(median for reporting, min for the gate) drops the archived row's cross-night
spread well inside the 1.25x wall (expected nightly minima within ~10% of each
other) and the gate stops failing on noise. G2 is untouched. If a real
regression existed, best-of-3 would still show a sustained shift across
consecutive nights — the gate still catches that, with the noise floor removed.

**Fix.** `scripts/bench_mutation.py` runs the moonbuggy speed leg 3 times
(fresh workload copy per rep) and reports the median; the archived row carries
`runs: 3` plus the `median`/`min` fields harness-output.v1 already supports.
`scripts/bench_ci.py` gates on `min` when present (falling back to
`wall_clock` for legacy single-rep rows), because the minimum is the robust
estimator under one-sided scheduling noise: noise only makes a run slower,
never faster. The ratchet-down compares min-to-min, so lowering the bar now
requires three consecutive good runs. The 1.25x WALL_SLACK is NOT loosened.

**Verified.** `make bench-ci` end-to-end on the local tree: the speed row now
carries `runs: 3`, `median`, `min` (validated by the frozen schema, so
harness-output.v1 needed no bump), the gate prints `gate on best-of-3 min`
and passes; with a foreign host in the baseline it re-primes exactly as
before. The 10-06 failure is reconstructed as a unit test
(`test_min_stat_absorbs_runner_noise_the_wall_slack_cannot`): old gate
verdict on those rows is FAIL, new gate is PASS. Gate unit tests cover
min-gating, legacy-row fallback, and the ratchet now comparing min-to-min.
Full strict gate green: pytest 613 passed (fast suite), mypy --strict
(44 files), ruff check + format, interrogate 100% / pydoclint over
src/moonbuggy (the gates scope to src/; scripts/ is deliberately outside).
The prediction's second half — that nightly minima land within ~10% of each
other — is falsifiable at the next two Bench runs; the 1.25x wall is
unchanged, so a genuine regression still trips it.

**Cost.** ~4s extra wall per nightly Bench (two extra speed reps of ~2s).
mutmut/naive legs and G1-G4 verdict logic untouched; no moonbuggy-source
change, so `make ab` is not applicable.

**Status: falsified (2026-10-10, superseded by H35)** — the mechanism was
real and the fix shipped, but the core prediction ("nightly minima within
~10% of each other, spread well inside the 1.25x wall") did not hold.
Min-of-3 on a single cold ~1-2s subprocess measurement still carries >25%
cross-night spread on azure: the 10-08 run ratcheted the baseline to a
lucky min of 0.8303, arming the wall at ~1.04s, and the next two nights
(10-08 run 37758951785, 10-09 run 37913952284) failed on ordinary min
draws of 1.35s (1.63x the lucky baseline) with G1-G4 all green. More reps
cannot fix this — min-of-5 only sinks the ratchet lower. The sustained
multi-night criterion H34 leaned on for real regressions is now enforced
directly (H35).

---

# H35: speed-moat gate gated on a sustained two-night shift, not one night (2026-10-10)

**Prediction (written before the change).** H34's best-of-3 fix cannot stop
the nightly gate failures: on a single cold ~1-2s subprocess measurement,
even the min-of-3 statistic carries >25% cross-night spread on shared azure
runners (observed nightly minima 0.83s-1.35s on identical code+host), so
any wall anchored to a lucky min trips on ordinary draws. The failure mode
is now proven twice: the 10-08 baseline row (min 0.8303) ratcheted the bar
to 1.04s; runs 37758951785 (10-08) and 37913952284 (10-09) drew min 1.35s
and failed -- G1-G4 all PASS both nights, the wall gate only. Raising reps
makes it worse (min-of-5 lowers the ratchet further); calibrating the
slack from observed spread (~1.7x) loosens the wall for real regressions.
The remaining lever is time, not statistics: runner noise does not repeat
on consecutive nights, a real regression does.

**Nightly min tabulation since 10-08** (from the archived rows + run logs):

| date | run | gate stat (min-of-3) | naive baseline | outcome |
|------|-----|---------------------|----------------|---------|
| 10-08 06:05 | baseline write | 0.8303 | 51.86s | lucky min landed as baseline |
| 10-08 nightly | 37758951785 | 1.35 | 51.86s | FAIL: 1.35 > 0.8303*1.25 = 1.04 |
| 10-09 nightly | 37913952284 | 1.35 | 52.72s | FAIL: same draw, same wall |
| 10-12 nightly | 38233793104 | 1.35 | — | FAIL on pre-merge d2f705b (old logic; not evidence) |
| 10-13 nightly | 38379733587 | 1.45 | 56.31s | WARNING (lone crossing, H35 rule); no baseline write |
| 10-14 nightly | 38533800174 | 1.35 | 53.01s | FAIL: sustained (prev night 1.45s) |

**Fix.** `scripts/bench_ci.py` verdict changes, WALL_SLACK (1.25x) and
IMPROVE (0.95) unchanged:
1. An above-wall night fails the gate only when the immediately preceding
   same-host night was also above the wall (`sustained_shift`); a lone
   crossing passes with a loud WARNING naming the next nightly run as the
   decision point. A real regression trips on the second night -- one day
   of delay, not a loosened wall.
2. The ratchet-down is symmetric (`sustained_improvement`): the baseline
   lowers only after two consecutive nights below `base * IMPROVE`, so a
   single lucky min can never again arm a trap wall (the H35 root cause).
3. Alien-host history rows are skipped for both streaks (a host change
   re-primes and must not count as either a regression night or a fast
   night).

**Prediction if the fix is right.** The next nightly Bench runs pass on
ordinary draws; a warning appears on any lone above-wall night. If a real
regression lands, the gate goes red on the second consecutive slow night.
The two failing nights (37758951785, 37913952284) both drew the same 1.35s
min against a 1.04s wall -- a coincidence of noise, not a regression (no
perf-relevant commit between them; G2 at 3.15x over mutmut both nights) --
so under H35's rule they pass (10-09 with a warning; the ratchet never
landed 0.8303 in the first place).

**Cost.** Zero extra bench wall (rep count unchanged at 3); the gate reads
one more archived row. No moonbuggy-source change, so `make ab` is not
applicable.

**Confirmation outcome (2026-10-15): FALSIFIED as a confirmation gate; the
mechanics work, the wall is miscalibrated.** The two post-merge nights did
not both pass: 10-13 (38379733587) crossed with a WARNING as designed, and
10-14 (38533800174) failed as "sustained (prev night 1.45s)". Investigation
rules out a runner-environment shift: the naive-baseline control is flat
across the four nights (51.86 / 52.72 / 56.31 / 53.01s, ±4% band), as are
the fixture wall (9.28-9.65s) and G2 margins (3.07-3.15x over mutmut).
Moonbuggy speed draws sit in the same ordinary band as before (1.34-1.47).
What actually happened: the wall (0.8303 * 1.25 = 1.04s) sits BELOW the
ordinary min-of-3 draw band (1.34-1.47s), so crossing is the norm and any
two consecutive nights trip the sustained rule. H35's mechanics behaved
exactly as specified -- lone crossing warned without touching the baseline
(intel/perf-baseline.json still holds 52a7f28/0.8303; no ratchet-down
occurred, AC 2 met) -- but the confirmation criterion "both nights pass"
failed, so per the task's rule this is a falsification, not a bug to patch.
The residual defect is upstream of H35: the stored baseline is a lucky
rep-min and WALL_SLACK=1.25 does not clear the observed cross-night spread
(>25%). The 0.8303 baseline row itself is the artifact; H35 was built to
prevent the next lucky ratchet, not to defuse the armed one. Follow-up
needed: re-prime the baseline from an ordinary (median-like) draw or raise
WALL_SLACK to cover the observed 1.34-1.47 band, then re-confirm. (Boss
note 10-15: ubuntu-latest migrates to Ubuntu 26 ~Oct 19; the naive control
shows no shift yet, but a host change would re-prime the baseline anyway.)

**Status: falsified (2026-10-15)** -- mechanics verified by two live
nights (WARNING + no-baseline-write + sustained detection all observed);
the two-night pass criterion failed because the wall sits below the
ordinary draw band against a lucky-min baseline. Not a runner shift
(naive-baseline control flat: 51.86/52.72/56.31/53.01s across the four
nights).

---

# H36: WALL_SLACK calibrated to the observed cross-night spread (2026-10-17)

**Prediction (written before the change).** H35's falsification proved the
residual defect is calibration, not mechanics: the stored baseline is
itself a lucky rep-min (0.8303 on 10-08, median 0.8349 that same night --
all three reps drew fast), and the 1.25x wall (1.04s) sits below the
ordinary min-of-3 draw band (1.34-1.47s), so crossing is the norm and the
sustained rule trips on any two consecutive nights. Runner shift is ruled
out (naive control flat ±4%). Three candidate levers, re-ranked after the
falsification:

- (a) Re-prime from a median-like draw: rejected alone -- the 10-08 row's
  *median* (0.8349) is as lucky as its min; a representative draw of one
  night does not bound the cross-night spread. The Ubuntu 26 migration
  (~Oct 19) forces a re-prime anyway, which covers the stale-artifact half.
- (b) Anchor the wall to the stored baseline's median instead of min:
  rejected -- same defect as (a), median is not lucky-proof (10-08 proved
  it), and it adds a second statistic to the gate.
- (c) Raise WALL_SLACK to cover the observed spread: this is the lever
  H35's falsification reverses. H35 rejected it because "calibrating the
  slack from observed spread (~1.7x) loosens the wall for real
  regressions" -- but the falsification showed the 1.25x wall is not a
  gate at all against a lucky prime: it fails ordinary nights (a false
  positive every night) while providing no real coverage (it never
  measured a genuine regression). A wall that trips on noise has zero
  moat value; the calibrated slack restores coverage where it exists.

**Fix.** `WALL_SLACK` 1.25 -> 1.8 in `scripts/bench_ci.py` (comment
carries the derivation). 1.8 covers the observed cross-night span of the
min-of-3 statistic (nightly azure minima 0.83-1.47, ratio 1.77) with a
margin. The migration fold-in (boss note 10-15): the `ubuntu-latest` ->
Ubuntu 26 host change re-primes the baseline on the first post-migration
nightly run via the existing `verdict()` host-change branch -- that
re-prime IS the calibrated prime; do NOT prime twice, and do NOT
hand-write a baseline. The naive control leg (flat 51.86-56.31s ±4%)
must be re-read across the migration before calling any post-migration
draw ordinary: if the naive control shifts >10%, the speed draw is
contaminated and the gate re-primes on contaminated ground.

**Trade accepted.** A real regression of 1.0-1.8x sustained will not trip
the wall gate; such shifts are covered by the existing A/B harness
(per-commit) and G2 competitive margin, which measure relative change and
are immune to absolute-wall noise. The wall gate's job is catching the
sustained *environmental/infra* scale shifts (>1.8x, e.g. a Python or
runner-image change doubling workload time), and that it still does on
night 2 of the shift.

**Verified.** `pytest tests/test_bench_ci.py` 24 passed (21 pre-existing,
updated to H36 numbers with comments; 3 new: the ordinary-band coverage
test replays the real 1.34/1.47 draws against both a lucky-min and an
ordinary baseline, the sustained-regression test proves >1.8x still
fails and sub-1.8x does not, and the ratchet test proves IMPROVE is
unchanged). Live replay against the real archive
(`scripts/h36_check.py`, run then deleted -- scratch diagnostic): the
10-13 row (min 1.4461, the night that WARNED under H35's 1.04 wall)
passes clean under the H36 wall of 1.4945; the full archived azure
nightly-min span 0.83-1.47 is inside the wall for any prime in the
observed range. Strict gates over src/ are unaffected (no moonbuggy
source change; scripts/ is deliberately outside the src/ scope per
H34's precedent).

**Prediction if the fix is right.** (1) The 10-17/10-18 nightly runs on
azure pass with no WARNING. (2) The Ubuntu 26 migration re-primes once
via the host-change branch and the first post-migration night passes; the
naive control is re-read and flat before that draw is called ordinary.
(3) A future sustained >1.8x shift still fails on night 2.

**Cost.** Zero extra bench wall; one constant + one comment. No
moonbuggy-source change, so `make ab` is not applicable.

**Status: confirmed (2026-10-19)** -- the falsification criterion (next two
nightly Bench runs must pass, warnings allowed) is met: run 39108356157
(10-18) and run 39221977224 (10-19) both passed clean, no WARNING (speed
min-of-3 1.41s and 1.32s against the H36 wall of 1.4945 -- the stored
baseline is still the 10-08 lucky prime 52a7f28/0.8303 x 1.8; the IMPROVE
ratchet never fired and no host change occurred). Naive control flat:
54.88s and 51.08s, inside the 51.86-56.31s band. Prediction (2) is still
open, not failed: the 10-19 run shows the
runner image still ubuntu-24.04 (20261012.334), so the Ubuntu 26
host-change re-prime has not been exercised yet; when it lands, re-read
the naive control before calling the first post-migration draw ordinary.
Prediction (3) (a sustained >1.8x shift still fails on night 2) remains
covered by the unit-tested sustained-regression path.

---

# Seventh round: H37 (dispatch, the shape test that paid per node)

**Where this came from.** The first profile round after the H34–H36 gate
autopsies. `make profile` on `ccbb1e3`, five runs per shape, median:

| phase | fast-tests | slow-tests | many-files |
|---|---:|---:|---:|
| coverage pass | 42.4% | 34.7% | 29.3% |
| per-mutant fork | 17.5% | 24.3% | 37.8% |
| import chain | 16.1% | 10.4% | 8.5% |
| in-child test execution | 9.8% | 20.1% | 9.0% |
| interpreter start/teardown | 5.1% | 3.8% | 2.7% |
| generation | 1.8% | 1.4% | 5.7% |
| planning, reporting, discovery, flaky probe | ~1.5% | ~1% | ~3.2% |
| **unattributed** | **5.8%** | **3.3%** | **3.8%** |

Absolute medians: fast-tests 0.348s / 96 mutants, slow-tests 0.538s / 96
mutants, many-files 0.657s / 640 mutants. M2.1.2 failed on fast-tests
(94.2%) on this read and passed on the next (95.8%) — run-to-run spread in
the unattributed bucket, which the fourth round already named as a 16–20ms
absolute residue.

The top three phases are all closed: the coverage pass by H2/H19/H20/H26
(trace core + other people's imports, correctness-rejected), the fork by
H1 (deferred) and H33 (already at 1.1ms fork→entry + 0.9ms COW swap per
child, teardown zero since H29). What is left is the phases nobody had
re-profiled since their last entry: generation was 0.4–2.0% when H27
measured it at 9.5ms for 560 mutants and read the phase as finished.

### H37 — Resolve each operator's shape once, not once per node

- **Phase:** generation (0.4–2.0% historically; 5.7% on many-files in this
  round's profile)
- **Premise, measured first.** cProfile of `generate_mutants` over the
  many-files source set: **~84% of generation self-time is
  `typing.__instancecheck__` plus `inspect.getattr_static`**, entered from
  one call site — `generate.py`'s `isinstance(operator,
  ContextualOperator)`. `ContextualOperator` is a `@runtime_checkable`
  Protocol, so every isinstance routes through `typing._ProtocolMeta`'s
  structural check: `_shadowed_dict` walks, `getattr_static` per protocol
  attribute. Measured ~0.98–1.48µs per check against the registry;
  a plain tuple isinstance is 0.07µs (22x). Generation makes one check per
  node per operator — 18,767 calls on many-files for 640 mutants — and the
  answer cannot change between nodes: an operator's shape is a property of
  its class.
- **Predicted saving (written before the change):** the check is 10.8–12ms
  of an 114ms generation on many-files per the sweep; dispatch on a
  precomputed boolean removes essentially all of it, so generation should
  fall to roughly half or better on that shape. Against the *run*, that is
  ~2–3% on many-files and under 1% on the two 3-module shapes — near the
  A/B's resolution floor, honestly stated in advance. Nothing downstream
  can change: the flag is resolved from the same protocol the isinstance
  used, once, before any node exists.
- **Correctness risk:** low. The dispatch decision is the same decision made
  in the same place it always was — only how often it is re-derived
  changes. A pre-check (`h37_equiv_all.py` scratch, run then not committed)
  patched the dispatch test in place and compared every mutant's full
  dataclass repr across all three shapes: 96/96/640 mutants, identical.
  The residual risk is a non-registry operator reaching `_mutate_node`
  through a path that skips `generate_mutants` — there is none (`_mutate_node`
  has no other caller), and the shape is still resolved from the same
  `isinstance` the protocol defines.
- **Attempted:** yes, on branch `h37-dispatch-tuple` (commit `782c7ff`):
  `generate_mutants` resolves `contextual = [isinstance(op,
  ContextualOperator) for op in chosen]` once at selection time;
  `_mutate_node` takes a `contextual: bool` and dispatches on it. The
  protocol itself is untouched — `ContextualOperator` stays
  `@runtime_checkable` for any external checker.
- **Actual saving:** **indistinguishable on all three shapes** —
  `make ab BASELINE=ccbb1e3 CANDIDATE=HEAD`, 7 interleaved runs each:

  | shape | ccbb1e3 median (95% int.) | HEAD median (95% int.) |
  |---|---|---|
  | fast-tests | 0.426s [0.388, 0.430] | 0.418s [0.401, 0.440] |
  | slow-tests | 0.576s [0.550, 0.652] | 0.582s [0.571, 0.634] |
  | many-files | 0.874s [0.732, 0.929] | 0.824s [0.775, 0.883] |

  Intervals overlap on all three; no shape regressed. The many-files
  medians (-5.7%) sit inside the run-to-run spread the fourth round named
  for this shape, and the in-process generation micro-benchmark
  (36.5ms → 15.0ms, 2.4x) is confirmed real but is too small a slice of
  the 0.87s run to clear the A/B floor — the ~2–3% predicted saving was
  optimistic by roughly the width of one bucket. **Status: accepted at
  neutral cost.** The change is a strict micro-win on a hot path with
  identical output (625 non-slow tests pass, mutant reprs verified
  identical on all three shapes), but it must not be booked as a
  measured run-level win: the hypothesis's run-level prediction is
  *unconfirmed at the A/B's resolution*.
- **Also settled this round, H36 prediction (2):** the Ubuntu 26 migration
  has *not* landed as of the 10-23 nightly and the 10-24 Bench — both still
  provision `ubuntu-24.04` (20261012.334), so the host-change re-prime
  remains unexercised and prediction (2) stays open. What *did* move: the
  azure kernel flipped 6.17↔7.0 across 10-21..10-23, which tripped the
  `verdict()` host-change branch twice (re-primes on 10-21 and 10-23) —
  those re-primes are the gate working as designed, not the migration. The
  naive control was re-read per H36's instruction before calling the 10-24
  draw ordinary: 42.60s (10-21), 54.46s (10-22), 51.92s (10-23),
  **33.36s (10-24)** — a 1.56x single-night swing against a historical
  51.86–56.31s band. The 10-24 speed draw (min 0.86s, the fastest on
  record) sits against a *contaminated* control, and the gate correctly
  refused to ratchet on it ("below improve bar ... on one night; ratchet
  needs a sustained shift"). No re-prime was needed: the baseline host
  (6.17.0-1022-azure) matches the 10-24 draw's host, and the ratchet guard
  held the lucky min out of the baseline. Conclusion recorded for the next
  round: **the naive control is noisier than the ±4% band it was calibrated
  on** — a single night's control reading cannot certify a draw as ordinary
  or contaminated at the 10% threshold H36 specifies; the threshold needs
  the same sustained-two-night treatment the wall got in H35.

---

# Eighth round: H38 — the contamination call needs two nights, like the wall

**Where this came from.** The H37 round conclusion (above): the 10-24 naive
control read 33.36s against a historical 51.86-56.31s band — a 1.56x
single-night swing while the speed draw itself was ordinary (min 0.86s, but
the ratchet guard, not contamination, held it out of the baseline). H36
specified contamination at a 10% threshold against a *single* night's
control reading, calibrated when the control looked flat ±4%; the 10-24
evidence shows the control's single-night noise exceeds that band, so the
single-night rule has false-positive power and would eventually prime the
baseline on contaminated ground or reject an ordinary draw.

**Prediction (written before the change).** If the contamination call
requires two consecutive same-host nights >10% off the prime (mirroring
H35's sustained-wall rule), the 10-24-style lone control swing becomes a
watch-note instead of a contamination verdict, a genuine environment shift
still flags CONTAMINATED on the second night, and the ratchet is withheld
only on the sustained call. Cost: one extra night of latency before a real
contamination is called — the same latency H35 already accepted for the
wall, and the ratchet-withhold protects the interim.

**Fix.**
- `scripts/bench_ci.py`: new `CONTAMINATION = 0.10` constant;
  `sustained_contamination()` mirrors `sustained_shift()` for control rows
  (same-host scoping, immediately-previous-night check, None prime ⇒ never
  contaminated — a pre-H38 baseline has no trusted reference);
  `contamination_note()` classifies quiet / lone-night NOTE /
  sustained CONTAMINATED; `verdict()` gains `control` and
  `control_history` arguments and emits the note above the wall/ratchet
  verdicts (the gate passes on contamination — a shifted environment
  invalidates the *reading*, not the code); `main()` keys the
  ratchet-withhold off the CONTAMINATED note, primes the baseline with
  tonight's control (`naive_control` field) so the contamination gate has a
  reference from night one, and refreshes that prime on a sustained-
  improvement ratchet.
- `scripts/bench_mutation.py`: the speed-workload naive baseline is emitted
  to the numbers pipe as its own row — suite `naive-control`, reserved
  hypothesis tag `control` — so a cross-night archive of the control
  exists. The fixture-side naive row is not emitted (the contamination gate
  reads the speed shape only). The control is a comparator, not a moonbuggy
  number; the distinct tag keeps it from being mistaken for a
  gate/ratchet candidate row. No schema-version bump: the row shape is
  unchanged, only the suite/hypothesis tag values (both strings the schema
  already permits).

**Verified.** `pytest tests/test_bench_ci.py tests/test_harness_output_integration.py`
40 passed (29 bench_ci, 11 harness-output integration; the bench_ci file
gains 12 H38 tests: lone-night note, sustained CONTAMINATED, band-break,
alien-host scoping, threshold constant, helper scoping, note classification,
`latest_control` picker, the exact 10-24 full replay proving the lone shift
no longer upgrades the draw to CONTAMINATED, and the quiet-control ratchet
path; the integration file proves the control row is emitted with the speed
shape's mutant count and the fixture-side naive row is skipped). Strict
gates over `src/` are unaffected: `make typecheck` clean (44 files), no
moonbuggy-source change, so `make ab` is not applicable (scripts/ is
deliberately outside the src/ scope, per the H34/H36 precedent).

**Live replay against the real archive.** The current `intel/perf-bench.jsonl`
still carries zero `naive-control` rows (the pre-H38 nightly emitted only
the two moonbuggy rows), so the first post-merge nightlies will run with
`control=None`/no prime ⇒ silence, exactly the legacy-archive behavior the
tests pin; the baseline picks up a `naive_control` prime on its next
re-prime. The 10-26 nightly (run 40291514025, 08:22 UTC) was checked as the
H36 re-check evidence step required by this task: the runner image is still
**ubuntu-24.04 (20261012.334)** — GitHub's announced ubuntu-latest → Ubuntu
26 migration has not landed on this repo's Bench — so the H36 host-change
re-prime remains unexercised, and prediction (2) of H36 stays open. The
10-26 speed min-of-3 was 1.18s (below the 1.34s × 0.95 improve bar, lone
night, ratchet correctly withheld under H35), passing clean under the H36
wall.

**Prediction if the fix is right.** (1) The first post-merge nightlies
emit one `naive-control` row per night (3 numbers-pipe rows total) and the
gate stays silent on the control until a prime exists. (2) A future
two-night control shift >10% off the prime flags CONTAMINATED on night 2
and the ratchet is withheld on that night's draw. (3) A lone 10-24-style
swing produces only the NOTE and can no longer influence the baseline.

**Cost.** Zero extra bench wall (the naive control was already being run
every night; it is now recorded instead of printed). One extra archive row
per night. No moonbuggy-source change.

**Status: implemented, pending confirmation (2026-10-26)** — mechanics
verified by the unit path above; the live confirmation criterion is the
next two post-merge nightly Bench runs (control rows present, no
CONTAMINATED false-fire), the same shape H35/H36 used. QA co-sign on the
gate change requested per standing convention.

---

# Ninth round: H39 — the coverage pass is the largest phase in every shape (2026-10-27)

Registered from a fresh `make profile` on the h38-control-sustained tree
(bafdb2c), before any implementation, per the standing rule.

## Phase breakdown (median of 5, `--no-cache`, unprofiled check within 20%)

| phase | fast-tests | slow-tests | many-files |
|---|---|---|---|
| wall clock | 0.357s | 0.544s | 0.667s |
| **coverage pass** | **0.157s (43.9%)** | **0.195s (35.9%)** | **0.205s (30.7%)** |
| per-mutant fork | 0.056s (15.6%) | 0.126s (23.1%) | 0.265s (39.8%) |
| in-child test execution | 0.033s (9.2%) | 0.111s (20.4%) | 0.060s (9.0%) |
| import chain | 0.058s (16.3%) | 0.059s (10.9%) | 0.059s (8.9%) |
| interpreter start/teardown | 0.018s (5.0%) | 0.018s (3.3%) | 0.019s (2.8%) |

(fast-tests attributed 92.5%, below the 95% M2.1.2 floor — flagged by the
Makefile gate; the remainder is 7.5% "other", consistent with the sub-second
scheduler-noise caveat in profile_run.py. slow-tests 96.4% and many-files
97.1% pass. The ranking is unambiguous regardless.)

## Premise, measured first

The coverage pass runs the suite once under `pytest-cov` (in a fork) and then
reads the data file back. Splitting the phase on the fast-tests workload
(96 mutants, same generator, forked path, 5 reps):

| step | median |
|---|---|
| `forkserver.run_pytest_in_fork` (instrumented) | 0.247s |
| `read_coverage_data` (LineMap build) | 0.002s |

So essentially all of the phase is the instrumented run itself; the read-back
H11/H3 already touched is noise at this suite size. Within the instrumented
run, against an uninstrumented fork of the same suite:

| fork run variant | median |
|---|---|
| no coverage | 0.151s |
| coverage, no dynamic context | 0.217s |
| coverage + `--cov-context=test` | 0.236s |

The raw C-tracer instrumentation costs ~66ms; per-test dynamic-context
switching costs ~19ms on top. The suite itself executes in ~55ms
uninstrumented — the coverage pass pays ~1.5x the suite's own execution cost
to learn which tests touch which lines.

Note the unattributed 19ms gap between this probe's instrumented fork
(0.236s) and the phase number (0.157s): the phase excludes the fork-server
round-trip the probe pays per call (the real run forks once for the pass and
reuses the warm session after). The *deltas* between variants are the signal,
not the absolute values.

## H39 — cut the coverage pass's instrumentation overhead

- **Phase:** coverage pass (30.7–43.9%, largest in every shape).
- **Premise:** the pass's cost is the C tracer (~66ms fast-tests), not the
  read-back and not context switching. Candidate mechanisms, to be measured
  individually before any adoption:
  1. **Shrink the traced set.** `--cov={source_dir}` traces everything under
     the source dir; the forkserver host already imports every module before
     the pass (warm-up). Tracing only modules actually imported during
     collection — or starting the tracer after collection completes —
     should cut the tracer's per-event cost on import-time execution.
  2. **Drop `--cov-context=test` on suites that cannot use it.** ~19ms here;
     only worth a hypothesis if a no-context LineMap can still select
     mutants (it cannot today — the context IS the per-test attribution —
     so this mechanism likely falsifies unless an alternative attribution
     source exists. Recorded so the falsification is on file.)
  3. **Conditional static context** — attribute via the baseline probe's
     outcome recorder plus per-test coverage deltas rather than dynamic
     contexts; riskiest, touches verdict-relevant mapping.
- **Predicted saving:** mechanism 1 alone: 5–10% wall on fast-tests
  (0.157s → ~0.14s), 3–6% on the other shapes. If mechanism 1 pans out and
  extends to many-files (640 mutants across 40 modules, most import-only),
  the upper end.
- **Correctness risk:** mechanism 1 is mapping-affecting. The LineMap decides
  NO_COVERAGE and test selection; a mutant whose module was only executed at
  import time must still be attributed. Gated on the full oracle suite
  (`make check-oracle check-robustness check-properties`) plus the
  differential check; QA sign-off required before merge, per the standing
  rule for anything touching verdict selection.
- **Attempted:** no — registered first, per the rule. Implementation starts
  only on a branch off main after PR #103 resolves.

## Status: registered, not attempted (2026-10-27)

---

# Tenth round: H39 mechanism 1 — shrink the traced set, measured (2026-10-29)

The ninth round registered mechanism 1 with a 5–10% prediction. This round
measures it, on the post-#108 tree (00f4a2e), before any implementation.

## What mechanism 1 turned out to be

"Trace only modules actually imported during collection" is not reachable
through the CLI: `--cov={source_dir}` installs the C tracer before
`pytest_configure`, and the tracer's `should_trace` decides per *file*, with
the per-file decision cached — nothing about collection can change it. The
realizable form is **pause the tracer across collection**: `CovController.
pause()` at `pytest_sessionstart` (tryfirst), `resume()` at
`pytest_collection_finish` (trylast). The tracer is off for the ~46ms of
collection on fast-tests, and the whole tracer-on cost falls on the tests
themselves.

## Map correctness, verified first

`run_coverage_pass` with the pause/resume conftest vs without, full map
comparison (this is a mapping-affecting change; the map is the gate):

| shape | paused map | baseline map | identical |
|---|---|---|---|
| fast-tests | 90 tests, 36 lines | 90 tests, 36 lines | **identical** |
| slow-tests | 90 tests, 60 lines | 90 tests, 60 lines | **identical** |
| many-files | 120 tests, 240 lines | 120 tests, 240 lines | **identical** |

Collection does not execute a measured line of the source under these
workloads — the pause is free of correctness cost *on this workload class*,
which is the caveat the adoption decision has to carry: any suite whose
**fixtures or module imports execute source lines** would lose exactly those
attribution lines from the map. The differential check and oracle gates below
are the standing insurance for the fixture half; the import-time half is why
QA sign-off is required before merge rather than the change shipping silent.

## Wall, measured

`run_coverage_pass` in-process (not the warm host, to isolate the pass), 9
reps, median; the warm host would add the pause machinery to every session
but the mechanism is the same:

| shape | baseline | paused-collection | delta | ratio |
|---|---:|---:|---:|---:|
| fast-tests | 259.8ms | 253.7ms | +6.1ms | 1.024x |
| slow-tests | 297.3ms | 290.4ms | +6.9ms | 1.024x |
| many-files | 320.8ms | 300.7ms | +20.1ms | 1.067x |

Context: a fresh profile on this tree reads the coverage pass at 150ms
(fast-tests), 184ms (slow-tests), 192ms (many-files), in a phase that shares
a process with everything else. The in-process probe's absolute baseline
(260ms, 297ms, 321ms) carries a coverage-import and a warm-up the real phase
does not pay per-run; **the deltas are the signal, not the ratios** — 6–20ms
per shape, or **2.4% of the pass, under 1% of the run on fast/slow-tests,
~2.7% of many-files' run**.

The prediction (5–10% wall on fast-tests, 3–6% elsewhere) is refuted. The
9th round's own premise table already said why, and this round confirms it:
collection under the tracer is 135.6ms on fast-tests whether or not the
tracer is actually switched on — the *cost of being in coverage's process*,
not the tracer's per-event work — so pausing across collection reclaims only
the 6–20ms of tracer events collection itself would have generated, which on
these workloads is almost none: the source under test is not executed at
import time by any fixture, so there was nothing for the tracer to record
there in the first place.

## Status: refuted by measurement (2026-10-29)

Mechanism 1 does not survive contact with the workload the prediction was
written against. Not implemented; not gated. Mechanisms 2 and 3 remain as
recorded in the ninth round (2: likely falsifying; 3: only with headroom,
which mechanism 1 was predicted to create and did not).

---

# H40 — extend the rank-1 instrument surface to the R2 bench-real baseline (2026-10-31)

**Where this came from.** The 10-31 weekly brief (§3): perf's rank-1 internal
signal — one trustworthy bench-instrument surface extended to the R2
bench-real surface — remained half unaddressed after H36/H37 (calibration and
a hot path, not the surface). The R2 nightly bench-real baseline (t_7ed08bd5)
captured a conforming harness-output row on 2026-09-29
(`intel/perf-bench-real-baseline.jsonl`: moonbuggy 277.8s / 381 mutants on
more-itertools v11.1.0 @ 64be96ce, Darwin, ~8x load contention) — and nothing
consumed it. The synthetic nightly gate had H34/H35/H36/H38 machinery; the
bench-real surface had an archive and a prayer.

**Assessment before the change (the gap, itemized).**
1. *Instrument coverage*: bench_real.py archived only the moonbuggy row. The
   naive leg — the surface's natural environment control (same operators, no
   selection, moves when the machine moves) — was printed and dropped. The
   synthetic gate's H38 contamination call has a cross-night control archive;
   bench-real had no control rows at all.
2. *Drift alarm*: no code path compared a fresh bench-real row against the
   stored one. A regression, a comparator shift, or a corrupt run would sit
   in the archive unnoticed until someone re-read the file by hand.
3. *Calibration band treatment*: nothing. No wall, no sustained rule, no
   host-change re-prime — the surface predates every convention H34–H38
   established.

**Prediction (written before the change, `prediction-r2-bench-real.md`).**
If the bench-real row is checked against a stored prime with the synthetic
gate's calibrated rules — reusing `bench_ci.py`'s machinery rather than
growing a second rule set — then (1) a fresh row >1.8x (H36-calibrated slack)
above the prime fails on the second consecutive night (H35 sustained rule),
a lone crossing warns; (2) a fresh row <0.95x ratchets the prime down only
after two consecutive nights; (3) a host change re-primes (H36); (4) a
sustained >10% control shift flags the draw CONTAMINATED and withholds the
ratchet (H38); (5) the synthetic gate's behavior is untouched (distinct suite
names keep the rows apart by construction). Cost: zero bench wall for the
check itself (it reads the archive); no moonbuggy-source change; scripts/,
tests, Makefile, docs only — outside src/ per the H34/H36 precedent.

**Fix.**
- `scripts/bench_real.py`: `emit_numbers` now also archives the naive leg as
  suite `real-more-itertools-v11.1.0-naive-control`, hypothesis `control`
  (same convention as bench_mutation.py's H38 control rows). New
  `--check-drift` mode: reads the newest gate/control rows from the
  bench-real archive (`MB_REAL_ARCHIVE`, default
  `intel/perf-bench-real-baseline.jsonl`), loads the stored prime
  (`MB_REAL_BASELINE`, default `intel/perf-baseline-real.json`), and calls
  `bench_ci.verdict()` with bench-real's suite names — one calibration, two
  surfaces. Primes on first check or host change (with tonight's control, so
  the contamination gate has a reference from night one); ratchets down on a
  sustained improvement (writing tonight's row); withholds the ratchet on
  sustained contamination. Exit: 0 pass/prime, 2 sustained regression, 3
  archive/baseline error.
- `Makefile`: `bench-real-drift` target (the check is free — it does not run
  the ~75-min bench).
- `tests/test_bench_real_drift.py`: 16 unit tests pinning each rule through
  the real entry point (prime, sustained regression, lone crossing,
  host-change re-prime, lone-improvement withhold, sustained-improvement
  ratchet, sustained-contamination withhold, control prime on fresh prime,
  empty-archive error, both-rows emission, no-pipe noop, CLI flag, and the
  wall-outcome parametrization).

**A latent defect found on the way (recorded; FIXED 2026-10-31, t_9e27cf52).**
`bench_ci.py`'s nightly ratchet branch used to rewrite the *loaded old row*
after refreshing its `naive_control` — the stored `wall_clock` never actually
moved on a sustained improvement, so the wall's floor could not ratchet down
until the next host-change re-prime. The bench-real path implements the
ratchet correctly (tonight's row becomes the prime). The synthetic gate's
defect was left for a QA-gated fix since it changes gate behavior on merged
code, and is now fixed: `bench_ci.py`'s ratchet branch writes tonight's row
as the new prime via `store_base` (H38 contamination-withhold intact), pinned
by a regression test in `tests/test_bench_ci.py`. The two surfaces now agree
on ratchet behavior — one calibration, two surfaces.

**Live replay against the real archive.** `make bench-real-drift` on the
committed 277.8s row: primes `intel/perf-baseline-real.json` on first run and
passes silently on re-check (exit 0 both times). Synthetic archive and
baseline files untouched by the drift path (verified by `git status` across
every scenario run). Scenarios exercised against the real archive
(`_drift_scenarios.py` in the round workspace, since removed): sustained
regression 550s→exit 2 with "sustained (prev night 550.00s)"; lone crossing
550s→exit 0 WARNING; lone improvement→ratchet withheld; sustained improvement
200s→ratchet to 200; each restored the archive byte-for-byte after.

**What the surface still lacks (honest scope note).** The check is a tool,
not a schedule: bench-real is deliberately CI-unwired (the naive leg alone is
~60 min; the skill's standing guidance is capture-and-archive, not nightly).
Until a boss decision wires bench-real into a cadence, drift alarms fire only
when someone runs `make bench-real-drift` after a fresh capture. That is the
half of the surface a scheduling decision owns, not an instrument gap.

**Prediction vs outcome.** All five predicted behaviors verified (unit +
live archive replay); the only surprise was the bench_ci.py ratchet defect
found *by* building the H40 path — the surface extension did what an
instrument surface is for: it made an existing claim ("the ratchet-down is
symmetric") checkable, and the check failed.

**Status: merged on `main` — QA co-sign received 2026-10-31 (independent diff
read + 655-test suite + live drift replay), and the synthetic-gate ratchet
defect is fixed by #111 (`e6f5c4b`, merged): `bench_ci.py` now writes
tonight's row as the new prime, so both surfaces agree on ratchet behavior.**

## H40 addendum — the bench-real drift cadence (2026-11-03, t_ad5398cd)

H40's honest scope note ("the check is a tool, not a schedule") is closed with
a scheduling decision. The three candidates and their tradeoffs:

| Option | Cost per firing | Alarm latency | What it actually watches |
|---|---|---|---|
| (a) nightly drift-only in the Bench workflow | ~0 (reads the archive) | none better — archive is only re-captured manually | re-reads the same stale row nightly; inert |
| (b) weekly fresh capture + drift check | ~75 min wall, 1 runner-night/week | ≤ 1 week | tonight's bench-real row vs the prime |
| (c) manual-only with documented trigger | 0 unless a human decides | as long as the human waits | whatever the human remembers to check |

(a) is the trap: the check is free, but a free check with no fresh input is
theater — the 2026-09-29 row would be "checked" every night against itself.
(c) is what we had. (b) is the only option where the alarm's input is fresher
than the alarm: bench-real is deliberately not a nightly surface (the naive
leg alone is ~60 min), but a weekly slot is where the ~75-min capture is
affordable, and the check rides it at zero marginal cost.

**Decision: (b) — weekly, Mondays 06:00 UTC, ahead of the 08:00 Weekly tier
(`.github/workflows/bench-real.yml`, new).** The workflow runs `make
bench-real` (capture + drift gate in one process, one exit code), then commits
back `intel/perf-bench-real-baseline.jsonl` and
`intel/perf-baseline-real.json` under the same no-op-if-unchanged convention
as `bench.yml`; failures report through `scripts/report_ci_failure.sh`. The
first Monday run primes the baseline (host changes to the ubuntu runner, so
H36 re-priming is expected and correct — the Darwin hand-capture row stays in
the archive as history). The pinned-subject + pinned-SHA design means the
runner-host change is the only re-prime trigger, not subject drift.

Glue tests (`tests/test_bench_real_cadence.py`, 12) pin the workflow
structurally — cron slot, `make bench-real` wiring, both intel/ artifacts in
the commit-back, the no-op guard, the failure reporter, the timeout ceiling —
so a Makefile rename fails a test here instead of failing silently in a
Monday cron, plus the exit-contract pins (help advertises `--check-drift`;
missing archive → exit 3) that the workflow's gate-on-exit depends on.

**No src/ change; no bench wall added anywhere except the new weekly slot
itself.** Status: merged on `main` (#113, 2026-11-03) — gates green at merge
(mypy strict src/ clean, ruff check/format clean, interrogate/pydoclint clean,
668-test suite green). The H40 status close-out above carries the QA co-sign
(2026-10-31: independent diff read + 655-test suite + live drift replay, and
the synthetic-gate ratchet defect fixed by #111, `e6f5c4b`).

---

# Eleventh round: H41–H44 — scoped from a fresh profile of post-H40 main (2026-11-04)

Registered from a fresh `make profile` on `main` at `4ab72e8` (H39 refutation
and the round-4 stack merged, bench-real cadence in), before any
implementation, per the standing rule. Doc-only round: nothing here has been
attempted. Every entry carries its cheap refutation — the measurement that
can kill it before code exists — because this register's own history (H8,
H17, H19, H24, H25, H30) says the cheapest entry is the one that dies at the
measurement.

## Phase breakdown (median of 5, `--no-cache`, unprofiled check within 20%)

| phase | fast-tests | slow-tests | many-files |
|---|---|---|---|
| wall clock | 0.355s | 0.529s | 0.657s |
| **coverage pass** | **0.153s (43.1%)** | **0.205s (38.8%)** | **0.199s (30.3%)** |
| per-mutant fork | 0.061s (17.3%) | 0.134s (25.2%) | **0.264s (40.2%)** |
| in-child test execution | 0.036s (10.0%) | 0.102s (19.3%) | 0.062s (9.4%) |
| import chain | 0.059s (16.5%) | 0.059s (11.2%) | 0.059s (8.9%) |
| interpreter start/teardown | 0.019s (5.4%) | 0.018s (3.5%) | 0.018s (2.7%) |
| generation | 0.003s (0.9%) | 0.003s (0.6%) | 0.017s (2.6%) |
| planning, reporting, discovery, flaky probe, cache I/O | ~1.5% | ~1.0% | ~3.3% |
| **unattributed** | **5.3%** | **0.6%** | **2.6%** |

fast-tests attribution is 94.7% — the M2.1.2 gate flags it, and it is the same
16–20ms sub-second residue the fourth and seventh rounds recorded, not a new
regression. slow-tests (99.4%) and many-files (97.4%) pass. The ranking is
unambiguous regardless of the residue.

**What changed since the ninth round's profile.** Absolute walls moved
downward everywhere (fast-tests 0.357→0.355s, slow-tests 0.544→0.529s,
many-files 0.667→0.657s — within run-to-run spread, as expected for a docs +
instrument round), and the *shape* is the same top three. What is genuinely
new is on many-files: **per-mutant fork is now 40.2% of the run while
in-child test execution is 9.4%** — the fork phase is 4.3x the work its
children actually do. The ninth round read this phase at 24.6% against
43.8% test execution; H28 (grandchild 6.3ms → 2.3ms) has inverted the ratio.
The round's candidates come from three places this points at.

### H41 — Defer the parent's module-level `import pytest`

- **Phase:** import chain (8.9–16.5%, flat ~59ms in every shape)
- **Premise, measured first.** `-X importtime` over `import moonbuggy.cli`:
  the chain is ~65ms cumulative, of which **`import pytest` is ~36ms** and
  moonbuggy's own modules ~8ms. pytest enters the parent's import graph
  through exactly two module-level imports:
  `baseline.py` (`import pytest`, line 43) and `plugin.py` (`import pytest`,
  line 20). What each actually uses of it:
  - `baseline.py`: type annotations on four plugin hooks
    (`pytest.TestReport`, `pytest.Config`, `pytest.CollectReport`,
    `pytest.ExitCode` in a signature union) — all resolvable as strings under
    `from __future__ import annotations` + `typing.TYPE_CHECKING`; plus the
    plugin itself is loaded *by pytest* (`-p moonbuggy.baseline`), where
    pytest is by definition already imported.
  - `plugin.py`: the same shape — `pytest.Config` on one hook signature, the
    plugin likewise loaded only by pytest.
  - `forkserver.py`'s `import pytest` calls are already function-local.
- **Predicted saving (written before anything is attempted):** the parent's
  import chain drops by whatever pytest costs there — but **H25/H30's
  measured law bounds the win**: an import the warm host needs is on the
  critical path wherever it is issued. The host inherits the parent's
  modules across the fork, so deferring the parent's pytest import moves
  ~36ms into the host's own startup unless the host's `warm_up()` (which
  imports pytest deliberately, `forkserver.py:140`) still runs early enough
  to inherit. The honest ceiling is therefore **0–3%**, and the sign is not
  known in advance: if `warm_up()` is reached before the deferred import
  resolves, the parent still pays nothing and the host inherits the loaded
  module for free (a strict win of the parent's ~36ms of annotation-only
  importing); if the child-side `import pytest` resolves after the parent's
  deferral broke inheritance, the host pays it instead and the change is a
  wash. The premise that makes this worth one probe: **the parent imports
  pytest only to satisfy annotations**, and annotation-only imports are
  removable at near-zero risk.
- **How it could be refuted cheaply before code:** one scratch measurement —
  `grep`-verified that no module-level pytest name is used at runtime in
  `baseline.py`/`plugin.py` (the four hooks run inside pytest's process,
  where pytest is loaded), then a two-line scratch edit guarded by
  `TYPE_CHECKING` and an `-X importtime` diff of the parent. If the parent's
  chain does not shrink by ≥20ms, the annotation premise is wrong and the
  entry dies for the price of an edit. If it shrinks but the full-run A/B is
  indistinguishable, H25's law absorbed it — record that and stop.
- **Correctness risk:** low — the warm-session contract is untouched (the
  host imports pytest itself and grandchildren import it function-locally;
  nothing about *who imports pytest when* changes for any process that runs
  tests). The one trap: `baseline.py`'s hooks execute inside pytest, so any
  `TYPE_CHECKING` conversion must keep the *plugin* path working under
  `-p moonbuggy.baseline`. The oracle gates
  (`make check-oracle check-robustness check-properties`) plus
  `check-fast-path` and `check-cli` are the standing insurance.
- **Attempted:** yes — refuted by the scratch edit + A/B, 2026-11-06. The
  two-line `TYPE_CHECKING` deferral (with `from __future__ import
  annotations`) applied to both files removed pytest from the parent's import
  graph entirely: `-X importtime` on `python -m moonbuggy.cli` went from
  ~697ms cumulative with `pytest` at ~51ms inside `moonbuggy.baseline`
  (before), to ~164ms cumulative with no pytest entry at all (after) —
  ~3.2ms of the CLI's own chain remains. So the *premise* held: the parent
  imports pytest only for annotations, and deferral removes its ~36–51ms of
  chain cost. But the **full-run A/B is indistinguishable** — H25/H30's
  inheritance law absorbed it, exactly as the honest ceiling anticipated.
  With the cache primed in one state, warm-cache walls on fast-tests
  (`--cache`, all-mutants-cached): before 0.32/0.28/0.27/0.27/0.27s
  (median 0.275) vs after 0.29/0.28/0.28/0.27/0.27s (median 0.28) — within
  noise. Cold `--no-cache` walls: before 0.30/0.32/0.33s (median 0.32) vs
  after 0.30/0.33/0.32s (median 0.32) — no difference. The host's
  `warm_up()` pays the pytest import the parent no longer does, so the ~36ms
  move from parent to host and nets zero on the wall. Per the standing
  no-regression rule, an indistinguishable A/B is a refuted entry, not a
  merge: recorded and stopped at the one-edit price. (Measurement note: the
  first A/B attempt contaminated itself by interleaving `git stash` with the
  repo's pre-existing QA stash; the numbers above are from a clean rerun
  using side-by-side `src` trees selected by `PYTHONPATH`, no stash.)
- **Verdict: refuted (indistinguishable).**

### H42 — Batch the reap loop: reap every outstanding child per wake-up

- **Phase:** per-mutant fork (40.2% on many-files — the largest the phase has
  ever been on any shape)
- **Premise, measured first.** The teardown diagnostic
  (`MOONBUGGY_TEARDOWN_DIAG`, committed since H33) on many-files, 160 warm
  grandchildren: fork→entry median 1.07ms, swap 0.87ms, import 0.007ms,
  **test 2.30ms**, write 0.011ms — matching H33's numbers exactly, so the
  per-child constants have not drifted. Summing: fork+swap ≈ 337ms of
  child-time against the 264ms fork-phase wall. And the warm host's dispatch
  loop (`_fork_grandchildren`, `forkserver.py:1266`) still ends every scan
  with `time.sleep(0.002)` while any child is outstanding — **H8's exact
  2ms, still in the tree**. H8 measured that sleep as indistinguishable on
  walls of 0.5–1.4s. Two things have changed since: H28 cut in-child work
  from 6.3ms to 2.3ms per grandchild, so a 2ms reap quantum is now the same
  order as the work being reaped; and the shape where children are
  shortest-lived (many-files: 400 of 640 mutants settle in planning, the
  rest select ≤2 tests) is the shape where the fork phase is now the single
  largest phase. The loop's structure also serialises the *host side*: one
  thread forks up to 13 children, then scans them one `waitpid(WNOHANG)` at
  a time. With 2.3ms children, the host's per-scan cost (fork next wave +
  reap scan + 2ms sleep) is plausibly the bottleneck the wall is waiting on
  — which is H28's own closing observation ("fork-bound rather than
  execution-bound") given a mechanism the H8 experiment did not test: H8
  replaced the sleep with a pipe-read select, a *latency* fix; batching the
  reap (one `waitpid` scan over all running pids, or `os.waitpid(-1,
  WNOHANG)`) is a *throughput* fix on the host thread.
- **Predicted saving (written before anything is attempted):** the last-wave
  arithmetic first, per this register's own discipline: with 13 slots and
  160 jobs, there are ~13 waves; the final wave is 13 children whose
  completion is detected up to 2ms late each — but detection of a *single*
  last child costs at most one 2ms sleep, not 13 (they overlap). So the
  poll's direct cost is bounded by ~2ms/wave ≈ 26ms on many-files ≈ **4%**,
  plus whatever the serial one-pid-per-scan reap adds when children exit
  between scans (each scan reaps at most one child per pid it checks; a
  batch of simultaneous exits takes multiple scans = multiple sleeps). The
  honest range is **1–4% on many-files, ~0 elsewhere** — near the A/B floor,
  stated in advance, with the many-files fork phase's 40% share as the
  reason to look once more.
- **How it could be refuted cheaply before code:** the diag's
  `fork_to_entry_us` distribution already bounds it — median 1.07ms with p90
  1.53ms means children are *not* queuing behind a congested fork call. The
  direct measurement: instrument the host loop (tag-gated, H33's way) to
  count scans and sleeps per run on many-files. If scans ≈ waves (the loop
  is not spinning between children), the poll costs only the last-wave tail
  and the ceiling is ~4%; if scans ≫ waves (many sleeps between reaps of
  short children), the batching premise holds. Either number is one tagged
  run away, before any scheduling change.
- **Correctness risk:** low for the batch-reap itself (statuses are keyed by
  job index, reassembly is order-free — the invariant H31 relied on), but
  the timeout path moves if the reap loop is restructured, and timeout
  semantics are verdict-adjacent (a TIMEOUT that arrives late is a wrong
  verdict). `check-robustness` is where the timeout, self-exiting-test and
  crash-recovery cases live; H8's discarded select-rewrite is the cautionary
  precedent — a rewrite that buys nothing measurable is not worth the
  surface area, and this entry starts from the measurement, not the rewrite.
- **Attempted:** no — registered with its cheap refutation first.

### H43 — Persist the LineMap across runs (cache the coverage pass's answer)

- **Phase:** coverage pass (30.3–43.1%, largest phase in every shape, closed
  by H2/H19/H20/H26/H39-mechanism-1 *inside* the pass)
- **Premise.** Every prior entry attacked the cost of *running* the
  instrumented pass. None attacked *whether it needs to run at all*. The
  results cache (`cache.py`) persists per-mutant verdicts keyed on mutant +
  module source + selected test files + conftest chain + first-order imports
  + run fingerprint; the LineMap that decides selection and NO_COVERAGE is
  rebuilt from a live instrumented run on every invocation, including runs
  where every mutant is a cache hit and the map is consulted only to compute
  the keys. The doc's own cache note marks the boundary honestly: the key
  covers everything that changes a *verdict*; the map is one more derived
  artifact of the same inputs. A stale map's failure mode is asymmetric —
  a missing covering test is a false SURVIVED — so the key must cover
  exactly what the map depends on: the source tree under `--cov` (source
  dir + test files + conftest chain, the same bytes the results key already
  hashes) plus the run fingerprint. Same input bytes ⇒ same instrumented
  run ⇒ same map; that is a stronger claim than the results cache's (which
  keys per-mutant) but it is the same *kind* of claim.
- **Predicted saving (written before anything is attempted):** the whole
  coverage phase on a warm-cache run — **~30% on many-files, ~39% on
  slow-tests, ~43% on fast-tests** — for runs where the map key hits. On
  cold runs, zero. This is the largest single number any h21+ entry has
  been able to write down, and it is also the one with the sharpest
  correctness edge: this is the map that decides NO_COVERAGE and test
  selection; QA sign-off is required before merge, per the standing rule
  for anything touching verdict selection.
- **How it could be refuted cheaply before code:** two measurements, no
  code. (1) **How often does a map-only hit occur?** On the benchmark
  shapes, back-to-back runs with `--no-cache` off: if the second run's
  every-mutant-cached case is rare in real use (the R2 bench-real leg and
  the `run -` re-injection loop are the actual consumers), the payoff
  surface is small. (2) **Does the map key actually cover the map?** Build
  the map twice on identical inputs and byte-compare `LineMap.to_dict` —
  if two runs on identical bytes produce different maps (coverage
  nondeterminism, plugin hooks), persistence is wrong by construction and
  the entry dies. The differential check (`scripts/differential.py`) is the
  standing map-correctness instrument.
- **Correctness risk:** **high** — the map is the verdict-selection input.
  A stale map that *gains* a covering test costs time; one that *loses*
  one is a false SURVIVED, H2's failure mode, indistinguishable from a real
  finding. The falsification path above (byte-identical maps on identical
  inputs, across N repeats) is necessary but not sufficient; the
  adoption gate needs the full oracle suite plus the differential check
  plus QA sign-off, and an explicit statement of what the key does *not*
  cover (pytest configuration and plugin versions are already known gaps
  in the results key — the map inherits them).
- **Attempted:** yes — both no-code probes run on 2026-11-06, both **pass**;
  the entry survives to an implementation round.
  - *Probe 1, byte-identity:* `run_coverage_pass` twice+ on the same fresh
    workload, `LineMap.to_dict` JSON sha256-compared. fast-tests: 4/4 runs
    identical (`fcf4cbe3…`, 90 tests); many-files: 3/3 identical
    (`2ca68d22…`, 120 tests). Identical input bytes produce byte-identical
    maps — persistence is not wrong by construction.
  - *Probe 2, payoff surface:* back-to-back runs with the cache enabled on
    fast-tests: cold run `cached=0`, every subsequent run `cached=96/96`
    (all mutants hit), wall 0.38s cold → 0.27–0.29s warm. The
    every-mutant-cached case is real and routinely reached. With
    `MOONBUGGY_PROFILE` on those warm runs, the coverage pass is still the
    largest phase of a warm-cache wall: fast-tests 0.158/0.268s (58.8%),
    slow-tests 0.196/0.319s (61.6%), many-files 0.203/0.364s (55.7%) —
    so the predicted 30–43% surface is live, and in this measurement even
    larger as a *share* of the (now smaller) warm wall.
  - *Open before implementation:* the map key must cover source bytes +
    test files + conftest chain + run fingerprint, and the false-SURVIVED
    asymmetry means the adoption gate needs the oracle suite, the
    differential check and QA sign-off exactly as registered above.
- **Implemented: yes — `perf/h43-linemap-cache`, 2026-11-11, measured.**
  `linemap_cache.py` (new) persists the map keyed on the run fingerprint
  plus every file under the project root outside tool-state directories
  (path-plus-bytes, cache.py's hashing widened: the false-SURVIVED asymmetry
  puts the "errs wide" direction on the key, so pytest configuration — a
  known results-key gap — is covered here). `LineMap.from_dict`/
  `augment_with` (coverage_pass.py) round-trip and re-union the stored map
  against the live run's recorder outcomes. The wiring deliberately keeps
  the warm-session contract intact: a key hit replaces the instrumented
  run's *map*, not the run itself — the suite still runs in the host once,
  uninstrumented ("verified baseline" phase), because the baseline must be
  observed fresh every run and the host must still import the modules the
  grandchild forks mutate in place. A miss falls through to the
  byte-for-byte pre-H43 path.
- **Numbers (A/B, warm-cache walls, median of 7 interleaved reps, verdict
  records compared field-by-field, 2026-11-11):** fast-tests 0.144 →
  0.111s (**+22.9%**), many-files 0.234 → 0.164s (**+29.9%**), slow-tests
  0.151 → 0.118s (**+21.9%**) — verdicts equal on all three shapes. On a
  map hit the profile shows `coverage pass: 0.0` and a `verified baseline`
  phase ~⅔ the size of the old instrumented pass: the prediction's 30–43%
  bound was the coverage phase's share of the wall, and the measured win is
  that share minus the (now smaller, uninstrumented) baseline re-run.
  Cold `--no-cache` interleaved A/B: 0.197 → 0.198s (−0.3%,
  indistinguishable) — the miss path is untouched, as designed. A first
  cold A/B that showed −8.1% was workload-placement noise, not the change:
  the interleaved rerun on one interpreter with roles fixed collapsed it.
- **Correctness evidence:** 14 new unit tests (stale/corrupt/wrong-version/
  wrong-shape/missing-file all degrade to a miss; self-exclusion of the
  cache file's own bytes from its key; round-trip resolution); the full
  unit suite (684), check-fast-path (12), check-cli (78 — including the
  cached-run-identical-output and corrupt-cache-degrades pins),
  check-oracle (6), check-pytest-args (4), check-robustness (17),
  check-properties (7), check-spike (7) — all green. mypy --strict, ruff
  check/format, interrogate, pydoclint clean.
- **Status: implemented and merged — PR #115, 2026-11-15.** The full gate
  battery above was green at merge time and the A/B verdicts were equal on
  all three shapes. As a verdict-selection input this change sits under the
  standing QA rule; the differential check (`scripts/differential.py`) and
  the oracle suite remain the standing instruments for any follow-up that
  touches the map's key or its round-trip.

### H44 — `posix_spawn` the cold-fallback children (and the probe child)

- **Phase:** per-mutant fork (cold path) / interpreter start+teardown
- **Premise, measured first.** The warm path's per-child cost is 1.07ms
  fork→entry + 0.87ms COW swap (diag, this round). The cold path
  (`run_batch`, and `_start_probe_child` for the flakiness probe) forks a
  full child that then `chdir`s, dup2's, and runs pytest from scratch —
  there, `os.fork()`'s COW page-copy on a large heap is the dominant
  per-child constant, and the parent's heap on the cold path is the parent's
  whole imported world. `os.posix_spawn` exists on this stack
  (macOS 15.1 / Python 3.12) and starts the child *without* inheriting the
  parent's address space — the trade is losing the warm inheritance H1
  refuses to give up, which is precisely why this is scoped to the *cold*
  path only, where the inheritance is already not being used for the
  heavy state (the cold child re-imports everything anyway).
- **Predicted saving (written before anything is attempted):** cold-path
  only, and the cold path is the fallback, not the benchmark's path —
  so the predicted saving **on the canonical shapes is 0%** and the entry
  lives or dies on the real-project surface (bench-real legs and suites
  where the warm host dies: xdist runs, unswappable modules). There the
  per-child saving is bounded by the fork+exec difference on a loaded
  parent, plausibly 3–10ms/child on a large heap — worth nothing unless a
  cold-path-heavy workload shows up in the bench-real cadence's archive.
- **How it could be refuted cheaply before code:** one microbench — time
  `os.fork()`+`os._exit` vs `os.posix_spawn()`+`os._exit` from a parent
  holding a pytest-sized heap (~25k tracked objects), 100 reps each. If the
  delta is under ~2ms/child, the entry dies: the cold path's real cost is
  pytest import (~90ms, the number H29's module docstring records), not
  process creation, and no spawn mechanism touches that.
- **Correctness risk:** low (cold-path scheduling only; statuses keyed by
  index as everywhere else), with one real trap: `posix_spawn` does not run
  the child's Python at all until exec, so `FORK_AVAILABLE`-gated
  behaviour, the `MOONBUGGY_DIAG_FORK_AT` diagnostic, and anything that
  assumes the child begins at `_grandchild`/`_child` need an
  exec-shaped equivalent. Registered at low priority for exactly this
  reason: the machinery cost is real and the benchmark-visible payoff is
  zero by construction.
- **Attempted:** no — and the microbench above is the gate.

## Ranking (expected payoff vs risk), and what to build first

| # | phase attacked | predicted saving | correctness risk | cheap-refutation cost |
|---|---|---|---|---|
| H43 | coverage pass (all shapes) | up to 30–43% on warm-cache runs | **high** (verdict-selection map) | two no-code probes |
| H41 | import chain (all shapes) | 0–3%, sign unknown | low | one grep + one scratch edit |
| H42 | per-mutant fork (many-files) | 1–4% | low-med (timeout path) | one tagged diagnostic run |
| H44 | per-mutant fork (cold path) | 0% on canonical shapes | low-med | one microbench |

**Round outcome (2026-11-11, updated after execution):** H43 implemented on
`perf/h43-linemap-cache` and measured at **+21.9% to +29.9% on warm-cache
walls** (median-of-7 interleaved A/B, verdicts field-equal on all three
shapes; cold path indistinguishable at −0.3%) — awaiting QA sign-off before
merge, per the verdict-selection rule. H41 refuted (scratch A/B
indistinguishable — H25/H30's inheritance law absorbed the import). H42 and
H44 remain registered with their cheap refutations still unrun.

**Build order I would choose: H43's byte-identity probe first, then H41's
scratch edit — both before any code.** H43 has the only payoff that could
change the shape of the profile (the coverage pass has survived six attacks
and is still the largest phase; making it conditional is the one direction
nobody has tried), and its two probes cost nothing and decide the entry
outright. H41 is the cheapest possible real change with a bounded, honest
ceiling and a one-edit refutation. H42 is the disciplined re-test of a
number the register already owns (H8's 2ms) under changed conditions —
worth one diagnostic run, not worth a rewrite until the scan count says
the loop is actually spinning. H44 stays last: zero benchmark payoff by
construction, real machinery cost, and its microbench can run any time.

The round's honest meta-note: **the profile's top three phases are the same
top three the seventh and ninth rounds recorded**, and every cheap mechanism
against two of them (coverage pass, import chain) is either measured-closed
or bounded by H25/H30's inheritance law. What is actually new this round is
the fork/test inversion on many-files and the realisation that the coverage
pass's cost is only mandatory on runs that need a *fresh* map — which is an
input-question, not an instrumentation-question, and the register had not
asked it.

# H42 — batch the reap loop: the tagged diagnostic's answer (2026-11-14)

H42 was registered in the h41+ round (scoped on `perf/h43-linemap-cache`,
commit `0e09086`; that round's H43 is PR #115, H41 already refuted there).
Its cheap refutation — one tag-gated diagnostic run, no scheduling change —
is recorded here because main is where it was measured.

**Premise recap:** the warm host's dispatch loop (`_fork_grandchildren`)
still ends every scan with `time.sleep(0.002)` while any child is
outstanding (H8's exact 2ms). H28 cut grandchildren to ~2.3ms, so a 2ms
reap quantum is now the same order as the work being reaped, and many-files'
fork phase is 40.2% of the run. The prediction: 1–4% on many-files, ~0
elsewhere. The refutation test the round registered: count scans and sleeps
per run. If scans ≈ waves, the poll costs only the last-wave tail; if
scans ≫ waves, the batching premise holds.

**Instrument:** `MOONBUGGY_REAP_DIAG`, a scratch tag-gated env var on
`_fork_grandchildren` (per-reap flush, not post-loop — see the measurement
note below), counting outer-loop scans, sleeps, sleep seconds, pids
scanned, reaps and forks. Applied as a scratch edit on main `978ff14`
content and reverted after measurement; the tree is clean again.

**Measured (3 runs per shape, `--no-cache`, unprofiled; per-host final
counters):**

| shape | forks | outer scans | sleeps | sleep seconds | scans/wave |
|---|---:|---:|---:|---:|---:|
| fast-tests (24 jobs) | 24 | 4 | 2 | 0.020s | ~2 |
| slow-tests (96 jobs) | 96 | 16 | 15 | 0.131s | ~2 |
| many-files (160 jobs) | 160 | 24 | 22 | 0.175–0.228s | ~1.9 |

**The loop is not spinning.** With 13 slots, many-files has ~13 waves and
the host performs ~24 scans — about 1.85 scans per wave, essentially one
fork-wave scan plus one reap scan. Total sleep time across the *entire*
run is 0.18–0.23s of host sleep, but that time overlaps the grandchildren's
execution almost entirely (the host has nothing else to do while 13
children run; the sleep is inside the wave, not gating it). The
directly-attributable cost is the last-wave tail only: at most one 2ms
sleep, i.e. **~0.3% of a 0.6s many-files wall** — below the floor of the
registered 1–4% prediction, and unresolvable by the A/B harness.

**Verdict: refuted by the diagnostic, before any scheduling change.** The
H8 finding survives the changed conditions H28 created: children are short,
but they are *concurrent*, so the poll quantum is hidden behind other
children's work except in the final wave. Batching the reap
(`os.waitpid(-1, WNOHANG)`) would touch the timeout path for a mechanism
the scan counts say is not loaded. Not worth the surface area — H8's own
closing rule.

**Measurement note for whoever instruments the host next:** the
warm-session host is killed by the parent (`_kill(pid)` in
`run_warm_session`'s `finally`) the moment the last status frame arrives.
A post-loop diagnostic flush in the host *never runs* — three instrument
attempts died exactly there before the flush was moved inside the reap
loop. Flush per reap, not at loop exit. (The same asymmetry means any
future host-side accounting must not assume the host function returns
normally.)

**Status: refuted, 2026-11-14.** H44 (cold-path `posix_spawn` microbench)
is the only h41+ entry with its cheap refutation still unrun.

---

# Twelfth round outcome: H44's microbench — refuted, opposite sign (2026-11-24)

The last two h41+ cheap refutations are now both run. H42's was measured
above (refuted: the loop is not spinning, ~0.3% last-wave tail). H44's
microbench — the gate the entry explicitly died on — ran on the same stack
(macOS 15.1 / Python 3.12, 100 and 200 reps each side) from a parent holding
the recipe's pytest-sized heap (~25k tracked objects):

| mechanism | median | p10 | p90 |
|---|---:|---:|---:|
| `os.fork()` + `_exit` | 0.84ms | 0.60ms | 0.92ms |
| `os.posix_spawn` (exec of a trivial image) | 2.88ms | 2.68ms | 3.15ms |
| delta (fork − spawn), 200-rep run | **−2.03 / −2.75ms** | | |

**The sign is inverted, not just small.** `posix_spawn` is ~2–3ms *slower*
per child than fork from a loaded parent on this stack — the exec itself
(syscall round-trip + dyld/image setup on macOS) costs more than the COW
page-copy it avoids, even against the full imported-world heap the cold
parent holds. The registered gate ("if the delta is under ~2ms/child the
entry dies") kills it on both readings: the mechanism saves nothing, it
*costs* something. The cold path's real per-child constant remains the
pytest import (~90ms, H29's number), which no spawn mechanism touches.

**Verdict: refuted by its own gate, 2026-11-24.** No scheduling change was
made; the bench is a standalone scratch script, the tree is clean.

## Round-12 close-out

| # | cheap refutation | outcome |
|---|---|---|
| H42 | tagged `MOONBUGGY_REAP_DIAG` run | refuted — loop not spinning, ~0.3% tail |
| H44 | fork-vs-`posix_spawn` microbench | refuted — delta negative (~2–3ms/child against spawn) |

The h41+ round is fully dispositioned: H41 refuted (scratch A/B, 2026-11-11),
H43 landed (PR #115), H42 refuted by diagnostic (2026-11-14, measured on
main), H44 refuted by microbench (2026-11-24). Every entry died at its
measurement except H43 — the register's cheap-refutation discipline doing
exactly what it is for. The next round needs a *new* profile, not this one's
leftovers: the fork phase on many-files is now the largest attackable phase
and its mechanisms (reap quantum, fork congestion) are both measured-closed.


---

# Thirteenth round: H45–H46 — scoped from a fresh profile of post-#118 main (2026-11-30)

Registered from a fresh `make profile` on `main` at `a7f0b94` (the h41+
register closed by PR #118), before any implementation, per the standing
rule. This round differs from the eleventh in one respect: both of its
entries arrived with their cheap refutations **already run** — the probes
were the scoping, and both produced verdicts before the register entries
existed. Both are dispositioned in this section.

## Phase breakdown (median of 5, `--no-cache`, unprofiled checks within 20%)

| phase | fast-tests | slow-tests | many-files |
|---|---|---|---|
| wall clock | 0.341s | 0.671s | 0.637s |
| **coverage pass** | **0.142s (41.7%)** | **0.214s (31.9%)** | 0.196s (30.7%) |
| per-mutant fork | 0.058s (17.1%) | 0.125s (18.7%) | **0.248s (39.0%)** |
| in-child test execution | 0.035s (10.2%) | 0.159s (23.7%) | 0.064s (10.0%) |
| import chain | 0.055s (16.2%) | 0.069s (10.3%) | 0.059s (9.2%) |
| interpreter start/teardown | 0.020s (5.8%) | 0.024s (3.6%) | 0.019s (3.0%) |
| generation / planning / reporting / discovery / flaky probe | ~2.3% | ~1.4% | ~6.3% |
| **unattributed** | **6.6%** | **10.4%** | 2.1% |

fast-tests (93.4%) and slow-tests (89.6%) **fail the M2.1.2 attribution
gate** this round — see H46. The top-three ranking is unchanged from rounds
9 and 11: coverage pass, fork/test phases, import chain. Per the round-12
close-out, the fork phase's known mechanisms are measured-closed, so the
round's candidates come from the coverage pass's *mechanism* (H45) and the
attribution residue itself (H46).

### H45 — Replace coverage.py's tracer with a `sys.monitoring` LINE tool (PEP 669)

- **Phase:** coverage pass (30.7–41.7%, the rank-1 phase in two of three
  shapes). This is the round-11 note's "coverage-map input question",
  asked and answered.
- **Premise, measured first.** A subprocess ladder on the built shapes
  (plain pytest → `+ --cov` → `+ --cov-context=test`, median of 5 each):
  fast-tests 174.8 → 235.4 → 237.9ms; many-files 206.9 → 275.8 → 281.2ms.
  Reading: **coverage's tracing adds ~60–69ms; dynamic context tracking
  adds only ~2.5–5.4ms on top.** The pass's instrumented overhead is
  almost entirely the line tracer itself, and since Python 3.12 ships
  `sys.monitoring` with per-line events and near-zero disabled cost, a
  minimal LINE tool recording `(path, line)` pairs is the obvious
  replacement candidate.
- **Cheap refutation, run:** in-process microbench (7 reps, median) running
  the shape's suite twice — once under `coverage.Coverage(source=app)`,
  once under a minimal `sys.monitoring` LINE callback accumulating
  `(path, line)` into a set — and comparing walls plus the covered-line
  sets:
  - fast-tests: coverage.py **76.1ms** vs monitoring **87.4ms**; 36 lines
    both, sets identical.
  - many-files: coverage.py **104.1ms** vs monitoring **118.6ms**; 240
    lines both, sets identical.
- **Verdict: refuted by its own measurement, opposite sign.** The naive
  PEP 669 tracer is ~11–15ms *slower* per suite run than coverage.py's C
  tracer on this stack (macOS 15.1 / Python 3.12.13 / coverage 7.x), while
  producing a line-identical map. A pure-Python callback per line event
  costs more than the C tracer it would replace. A *compiled* monitoring
  tracer is conceivable but inherits all of coverage.py's accumulated
  correctness work (context tracking, dynamic contexts, unexecutable-line
  handling) for a mechanism whose ceiling is now measured as negative.
- **Status: refuted, 2026-11-30. No code attempted; probes were scratch
  scripts under `_trash/` (untracked).** The ladder's secondary finding
  stands as the useful residue: H43's cached path (uninstrumented
  baseline run) already banks the ~60ms; nothing else in the pass's
  instrumentation is worth attacking, because the context tracking is
  ~2.5–5.4ms and the tracer is the fastest available one.

### H46 — The attribution residue ("other") regressed past the M2.1.2 gate

- **Phase:** unattributed, all shapes. Round 11 recorded 5.3% / 0.6% /
  2.6%; this round's profile reads **6.6% / 10.4% / 2.1%** and fails the
  gate on fast-tests (93.4%) and slow-tests (89.6%). The profiling
  module's own design constraint says an "other" bucket is "the answer",
  not a rounding error.
- **Premise, measured first:** single profiled runs dump the residue at
  4.4% (slow-tests, 28.4ms) and 5.7% (fast-tests, 18.6ms) — but with
  visibly unstable phase attribution between runs (import chain read
  120.8ms on one slow-tests run against the 69.3ms harness median), so
  the gate failure is partly real residue and partly sub-second median
  instability. One candidate mechanism was checked and **eliminated**:
  H43's `profiler.span("linemap cache")` (runner.py:567) uses a phase
  name absent from `PHASES` in profiling.py — a real taxonomy gap, since
  `PHASES` exists precisely so undeclared phases "show as 0.0 instead of
  vanishing" — but the span cannot fire under `--no-cache` (the CLI
  passes `linemap_cache=not args.no_cache`), and profile runs are
  `--no-cache`, so it contributes nothing to this residue. Recorded as a
  latent defect worth its one-line fix regardless.
- **Predicted saving (written before anything is attempted):** none
  directly — this is a measurement-correctness entry. If the residue
  redistributes into named phases, the next round's ranking becomes
  trustworthy at the sub-10% level the gate exists to guarantee.
- **Cheap refutation (registered, then run the same day):** one
  tag-gated diagnostic on the warm-session parent — a
  `MOONBUGGY_GAP_DIAG` env var that records `time.perf_counter()`
  deltas around every unspanned stretch of `run_warm_session` between
  existing spans (post-baseline to first fork, per-wave reap-loop
  return, post-loop teardown before `profiler.write`). If the deltas
  sum to the residue, the taxonomy is missing a phase name (fix:
  declare it); if they sum to near zero while `other` stays at 10–30ms,
  the residue is interpreter-level (GC passes over the forked heap are
  the prime suspect — `gc.collect()` calls are not spanned) and the fix
  is to span or disable it, measured first.
- **Correctness risk:** none — profiling taxonomy only; no
  verdict-selection, warm-session, or multi-mutant surface touched.
- **Attempted — the diagnostic's answer (2026-11-30).** The instrument
  went in as a scratch tag-gated edit on `profiling.py`: `span()` and
  `add()` append to a timeline (an `add()` records its *claimed*
  interval as `[now − seconds, now]`), and `write()` dumps the timeline
  beside the profile JSON. One slow-tests run (`--no-cache`, wall
  485.2ms, other 16.7ms / 3.4%):
  - the warm-session block is covered by an arithmetic identity, not a
    gap: the host-reported phases plus the split's `remaining`
    (`mutant_wall − already_attributed`) sum to exactly the block's real
    parent-side wall (408.1ms of 485.2ms) — any boundary leakage the
    host clock introduces is *absorbed by the split into the fork
    buckets*, not dropped into `other`. The 17.2ms difference between
    the host's own phase sum (185.0ms) and the block's real interval
    (202.1ms) therefore lands in per-mutant fork / in-child execution,
    where it is a small systematic overstatement of the fork phase, not
    unattributed time.
  - **Mechanism, confirmed:** `other` is precisely the parent-side wall
    *outside* the session call and outside the named CLI spans —
    `wall − (session-block claims) − (import chain, discovery,
    generation, cache I/O, reporting)` reproduces 16.7ms exactly. The
    residue is real parent orchestration (StreamingJSONL setup,
    prewarm, assembly, interpreter teardown) that no phase name
    claims, and on sub-second shapes its *percentage* swings widely
    between runs (4.4–10.4% observed) because the denominator moves,
    not because the residue grew since round 11 — the absolute residue
    (17–22ms) is stable across rounds.
  - GC was not the answer; the diagnostic's registered alternative
    resolved to the first branch, with the correction that the missing
    coverage is outside the session call, not inside it.
- **Fix (shipped with this round):** the `PHASES` declaration gains the
  two names the code already records but the taxonomy did not declare
  (`linemap cache`, `verified baseline`) — the latent defect the grep
  found, fixed so a cached run's profile lists them instead of
  vanishing them. The ~17ms of parent-side orchestration stays in
  `other` *deliberately*: naming it would mean spanning
  `run_session`'s dispatch and `_assemble`, phases whose cost is a
  constant few-ms each, and the register's rule is that a phase is
  named when it is worth attacking, not when it is merely visible. The
  gate failure on fast/slow-tests is hereby recorded as explained:
  small stable absolute residue, unstable sub-second denominator, no
  hidden runtime.
- **Status: dispositioned by the diagnostic, 2026-11-30.** The scratch
  instrument is reverted after measurement per the register discipline.

## Ranking and build order

| # | phase attacked | predicted saving | correctness risk | cheap refutation |
|---|---|---|---|---|
| H45 | coverage pass instrumentation | 0% (measured negative) | — | microbench, run — refuted |
| H46 | profile attribution (not runtime) | measurement correctness; taxonomy gap fixed | none | tagged gap diagnostic, run — dispositioned |

**Build order: done — both entries are dispositioned.** H45 died at its
gate with the sign inverted; H46's diagnostic named the residue
mechanism and its `PHASES` declaration fix is in this round's diff.
Both fork-phase mechanisms remain measured-closed from round 12. The
round's honest meta-note: the coverage pass has survived a seventh attack
(H45, dead at the microbench), and its only remaining exposed cost — the
~60ms of C tracer time — is what H43's cache already avoids on every run
whose inputs match. Next round needs either a genuinely new phase (none is
|visible in this profile) or an input-shape change (bench-real cadence).


---

# Round 14 scoping: no attackable phase in the fresh post-#120 profile — the register is open-loop closed (2026-12-01)

## Fresh phase breakdown (median of 5, `--no-cache`, post-PR-#120 main at `c76002b`)

| phase | fast-tests | slow-tests | many-files |
|---|---|---|---|
| wall clock | 0.406s | 0.605s | 0.815s |
| **coverage pass** | **0.143s (35.3%)** | **0.181s (29.9%)** | 0.185s (22.7%) |
| per-mutant fork | 0.116s (28.4%) | 0.218s (36.1%) | **0.406s (49.8%)** |
| import chain | 0.057s (14.0%) | 0.056s (9.2%) | 0.060s (7.3%) |
| in-child test execution | 0.029s (7.0%) | 0.098s (16.2%) | 0.070s (8.6%) |
| interpreter start/teardown | 0.027s (6.5%) | 0.024s (3.9%) | 0.033s (4.1%) |
| generation / planning / reporting / discovery / flaky probe | ~1.6% | ~1.4% | ~5.4% |
| unattributed | 6.5% (gate borderline) | 2.5% | 2.0% |

M2.1.4 unprofiled checks PASS on all three shapes (0.97x / 1.03x / 0.95x);
M2.1.2 PASS on slow-tests and many-files, borderline on fast-tests (93.5%,
one run of 5 — the round-13 disposition explains this as a stable ~17–22ms
absolute residue against an unstable sub-second denominator, and the
fresh profile's absolute residue matches at 26ms/1.5–6.5%). The
distribution is unchanged from round 13: no new phase appeared, no phase
grew past a threshold the register has not already attacked.

## Cross-check against the register

Every named phase now sits behind a measured-closed or landed mechanism:

- **Coverage pass** (rank 1 or 2 in every shape): seven attacks survived —
  H39/H39-mechanism-1 (refuted), H43 (landed, PR #115 — banks the ~60ms
  C-tracer cost on every cache-matching run), H45 (refuted with opposite
  sign at the microbench). The pass's only remaining exposed cost is the
  ~60ms tracer itself, which is the fastest available instrument measured.
- **Per-mutant fork** (rank 1 or 2 in every shape): H42 (reap-loop batching,
  refuted — loop not spinning), H44 (`posix_spawn`, refuted — negative
  delta ~2–3ms/child). Mechanisms measured-closed.
- **Import chain** (~7–14%): H41 (defer parent's `import pytest`, refuted
  by scratch A/B). The residual cost is the child's pytest import
  (~90ms, H29), a measured constant of the subprocess model.
- **In-child test execution** (7–16%): the G2 verdict surface; by policy a
  correctness-escalation trigger, not an optimization target.
- **Interpreter start/teardown** (3–6.5%): interpreter constant; below
  every attack threshold the register has used.
- **Attribution residue**: H46's diagnostic named it precisely
  (~17–22ms stable parent-side orchestration, deliberately unnamed).

No phase is both large and unattacked. There is no honest H47 to
register from this profile.

## Bench-real cadence check

`make bench-real-drift` on the same main: 277.8s / 381 mutants /
1.3714 mut/s — byte-identical to the priming baseline (real
more-itertools v11.1.0, 2026-09-29). No drift, no regression, no new
signal from the real-project surface. (This run armed the drift check;
the baseline row is untouched.)

## Verdict: close the round, no hypothesis forced

The standing rule said: find a genuinely new phase, or shift cadence, or
close with an honest meta-note. This profile offers no new phase, and the
bench-real drift check is clean, so the honest close-out is:

**The optimization register for the current architecture is effectively
exhausted.** Every mechanism in the phase profile has been attacked,
refuted with numbers, or landed and banked. The wall is now structural:
the subprocess-per-mutant model's constants (child pytest import ~90ms,
fork ~0.8ms/child from a loaded parent, interpreter start ~25ms) and the
coverage pass's C tracer (~60ms, cached by H43) are the measured floor of
this design. Further gains require changing the architecture — e.g.
in-process multi-mutant execution or a persistent worker process — and
both are hard escalation triggers under the standing rules: they require
@moonbuggy-boss sign-off and @moonbuggy-qa correctness review of verdict
selection and the warm-session contract. That decision is not a
hypothesis for this register; it is an architecture proposal.

**Recommended next cadence:** bench-real drift on every perf-affecting
merge (already armed), plus periodic re-profiling only after any
architecture-level change lands. No H47+ entries until then.

## H47 — ctrace forcing cost on 3.14 (externally forced by PR #135)

Externally forced, not registered: PR #135 (`d1ca024`) fixes #122 by
forcing `COVERAGE_CORE=ctrace` on every instrumented child when the
interpreter is 3.14+ and the caller has not chosen a core
(`coverage_pass.coverage_core_env()`). On 3.14 the `sysmon` default
under pytest-cov per-test contexts records a line only for the first
test that runs it — the map under-counts covering tests (201 vs 577 on
moonbuggy's own suite) and mutants report false SURVIVED. The forcing
is therefore a correctness requirement, not a perf choice; this entry
records its cost and closes the mitigation question.

### Measurement (3.14.7, /tmp/mb-pr135 worktree, `scratch/ab_core.py`)

One instrumented coverage pass over moonbuggy's own suite
(`pytest tests --cov=src/moonbuggy --cov-context=test`):

| core | wall (QA, full 874) | wall (re-run, 703 after `slow` deselect) |
|------|--------------------:|------------------------------------------|
| sysmon | 6.8 s | 7.39 s |
| ctrace | 11.3 s | 9.95 s |

Same sign both runs: +66% (QA, full suite) / +35% (re-run,
slow-deselected) on the pass. 1000-test synthetic project: 1.15 s →
1.69 s (QA).

### Scope of the cost — already bounded twice

1. **Version-gated.** `coverage_core_env()` returns `{}` on <3.14.
2. **Cache-gated.** The baseline coverage pass is skipped entirely on a
   linemap-cache hit (runner.py:573), and the warm session's
   instrumented run drops the core override the same way
   (`env_updates=None if stored_map is not None else
   coverage_core_env()`). The forcing cost is paid only on cache-miss
   campaigns — i.e. once per source change, not per run. The H43 cache
   already banks it.
3. **Not per-mutant.** Mutant runs are uninstrumented; unaffected.

Residual recurring exposure: one instrumented pass per cache-miss
campaign on 3.14, +2.5–4.5 s wall. Against a multi-minute campaign that
is a low-single-digit percentage, version-specific.

### Mitigations considered

- **Force ctrace only when per-test contexts are on:** already the de
  facto design — moonbuggy's linemap always needs per-test contexts, so
  the forcing is unconditional on 3.14 and the caller's explicit
  `COVERAGE_CORE` always wins. Adding a contexts flag would create a
  config surface that can silently reintroduce #122 if toggled wrong,
  for zero measured savings. Rejected.
- **Parallelize the baseline pass chunks:** reopens the closed register
  for a bounded, version-specific, cache-miss-only cost below every
  attack threshold the register has used. Rejected for now; candidate
  for a future round only if 3.14 becomes the primary dev/gate
  interpreter.
- **Caching:** already landed (H43, PR #115) — it is the reason the
  cost is one-time per source change.

### Ratchet check

`scripts/bench_ci.py` resolves the interpreter as `MB_PYTHON` or
`sys.executable`; the gate host and the dev `.venv` are 3.12.13, where
`coverage_core_env()` is a no-op. **No perf-bench ratchet update
needed.** If a gate host ever moves to 3.14, its baseline re-primes on
host change by design — do that deliberately and record the row, rather
than tuning ratchets around the forcing.

### Verdict: measured, closed — accept the cost

The +66% instrumented-pass cost on 3.14 is the measured price of a
correctness fix (#122), it is version-gated, cache-gated to once per
source change, and excluded from per-mutant work. No mitigation change
is warranted; no register hypothesis is opened.
# Side-entry: #126 child stderr capture — wall-clock constraint verified, not a speed hypothesis (2026-12-20)

Not a speed hypothesis: a diagnosability feature (forked children's stderr
used to go to /dev/null, so a crashed, errored or hung mutant was
undiagnosable) whose acceptance constraint is that it must NOT move wall
clock and must not change a verdict. Recorded here because the repo's rule
is that every change with a wall-clock stake carries an interleaved `make ab`
citation, and because the mechanism has a measurable cost surface worth
naming for the next person: two extra pipes per running child, a parent-side
drain per reap tick (one non-blocking `os.read` per stream, an EAGAIN when
quiet), a bounded last-N buffer per stream (8 KB), and a 2-byte length plus
tail on evidence-carrying statuses in both warm-session framings.

**Prediction, written before measuring:** indistinguishable on all three
shapes. The drain runs inside reap loops that already sleep 2-5 ms per tick;
a quiet pipe costs one EAGAIN; the framing extension is bytes on a pipe the
parent was already reading, and only on the three statuses that carry
evidence.

**A/B, `make ab` (7 interleaved runs per side, bootstrap CI on the median):**

| shape | `main~` baseline | candidate `b00be2f` | verdict |
|---|---|---|---|
| fast-tests | 0.361s [0.346, 0.373] | 0.364s [0.351, 0.365] | indistinguishable |
| slow-tests | 0.541s [0.524, 0.552] | 0.519s [0.506, 0.539] | indistinguishable |
| many-files | 0.675s [0.624, 0.683] | 0.677s [0.663, 0.703] | indistinguishable |

Re-baselined against `main` itself (the tree the change sits on, so the
delta is exactly this diff):

| shape | `main` baseline | candidate `b00be2f` | verdict |
|---|---|---|---|
| fast-tests | 0.349s [0.346, 0.365] | 0.354s [0.339, 0.366] | indistinguishable |
| slow-tests | 0.543s [0.517, 0.547] | 0.535s [0.507, 0.547] | indistinguishable |
| many-files | 0.655s [0.638, 0.676] | 0.658s [0.649, 0.694] | indistinguishable |

The prediction was right on both baselines. Verdict semantics are untouched
by construction (capture is parent-side evidence; the grandchild's
`_release_inherited_capture` and `_retarget_faulthandler` touch only where
pytest's inherited capture and faulthandler dump write, never what pytest
reports); `make check-oracle`, `check-fast-path`, `check-robustness`,
`check-properties`, `check-cli`, `check-pytest-args`, `check-spike` and the
new `tests/test_stderr_capture.py` (13 tests, one per guarantee) all pass on
`b00be2f`. Static gates (mypy --strict, ruff check/format, interrogate,
pydoclint) green.

## Selection-width fix for module-level mutants (#128, not a register hypothesis)

Externally forced bug fix, recorded here because it is the second-largest
selection lever after coverage-guided selection itself. Module-level
mutants widened to the whole suite (their import-time line is attributed
to no test), so on large suites every constant died as a TIMEOUT inside
the fixed `--timeout` — 490 of 580 TIMEOUTs in the reporter's run.

### Change

`LineMap.select_for` widens a module-level mutant to the tests that can
observe the mutated module: every test the map saw execute any of its
lines, plus test files naming a name the mutated statement binds. The
whole suite remains the fallback when that union is empty, so the false
NO_COVERAGE the original widen guarded against stays impossible. The
correctness direction is preserved: the union can only be *smaller* than
the old widen, and every test in it either executed the module or names
its binding — a test that can kill a constant mutant without doing either
has no mechanism to observe the value.

### Measurement (synthetic: `pkg/core.py` `_MAX_TAGS = 20`, conftest-level
import so the line is attributed to no test, N filler tests, `--timeout 30`;
wall = the whole one-mutant campaign, dominated by the coverage pass)

| N fillers | before `tests_run` | after `tests_run` | before wall | after wall |
|-----------|--------------------|-------------------|-------------|------------|
| 8,000     | 8,001              | 1                 | 14.7 s      | 13.5 s     |
| 30,000    | 30,001             | 1                 | 110.8 s     | 95.1 s     |

The mutant's own cost collapses from a full-suite run to a single-test
run; the campaign walls stay comparable because the one-time coverage
pass dominates both. One implementation pitfall the measurement caught:
scanning the test-file text once per node id instead of once per distinct
file made selection the slowest phase of the run (30k node ids over a
1 MB file pushed a 30k-test campaign past 300 s) — the per-file grouping
is load-bearing. At the reporter's 13,875 real tests the before-leg
exceeds the 30 s default timeout and reads TIMEOUT; the after-leg runs
the tests that reference the constant.

### Verdict: accepted — landed as the #128 fix

Correctness-gated: `tests/test_module_level_selection.py` pins the union,
the no-signal fallback, and the bound-name shapes;
`tests/test_runner.py`'s module-level invariant now asserts
`0 < tests_run <= total` with at least one narrowed mutant; the e2e
large-suite test asserts KILLED/SURVIVED with `tests_run < total`.
