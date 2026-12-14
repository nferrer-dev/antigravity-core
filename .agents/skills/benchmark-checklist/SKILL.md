---
name: benchmark-checklist
description: Vets performance benchmarks across limiters, production tuning, arithmetic limits, error counts, repeatability, end-to-end relevance, and work verification. Use before reporting speedups, regressions, or performance tuning comparisons. Do not use for functional correctness or unit-test-only changes.
license: MIT
---

# Benchmark checklist

Use this whenever producing or citing a performance measurement: a before/after diff, regression claim, optimization bake (`coherence-bake`), or library/config trade-off. Answer every check from observed runs rather than guesses about code.

For a quick ballpark explicitly requested by the user, one run is acceptable if you still verify questions 4 and 7 and label it as a single run. Never treat a single run as a choice between competing implementations.

## Before you run anything

- Write down the exact claim you plan to report (for example, `export is 30% faster at p50 on the 60k-row fixture`).
- Inspect the benchmark script with read_file / view_file to note what it times, counts, warms up, and ignores.
- Record host load and CPU count (`uptime` / `nproc` on Linux/macOS, or `Get-CimInstance Win32_Processor` and CPU utilization on Windows). If background load cannot be eliminated, alternate A/B runs (`A, B, A, B`) so both sides experience the same noise, and disclose it.

## The questions

1. **Why not double?** Identify the bottleneck in a separate profiling run (do not report timed profiling numbers). Use CPU/runtime profilers (`node --cpu-prof`, `py-spy`, `cProfile`, `perf`, or Windows Performance Recorder), I/O wait, and syscall counts, then map hotspots to source. Check the load generator too so you do not accidentally benchmark the client.
2. **Was it tuned?** Benchmark each side under realistic production settings (release builds, production flags, batching/transactions, connection pools, matched warm/cold cache states, identical inputs). Comparing tuned code against untuned defaults measures configuration, not design.
3. **Did it break limits?** Check the arithmetic against hardware and subsystem ceilings (bytes/sec vs. disk or network bandwidth, ops/sec vs. core count, Amdahl's Law). Removing 10% of work cannot yield a 50% end-to-end speedup; impossible gains indicate caching, dead-code elimination, or skipped work.
4. **Did it error?** Count non-200s, exceptions, timeouts, and retries, and verify output correctness rather than trusting fast failure responses.
5. **Does it reproduce?** Run at least 5 alternating trials per side (`A, B, A, B, ...`) and report median plus min-max range. Differences smaller than run-to-run noise are not measurable differences; use a rank-sum test for tight comparisons.
6. **Does it matter?** Pair microbenchmarks with an end-to-end user-facing measurement at realistic data sizes and concurrency, reporting the helper's share of total latency.
7. **Did it even happen?** Verify the timed work actually executed inside the timer window (writes flushed, lazy iterators consumed, promises awaited, JIT did not dead-code-eliminate outputs).

## Report

- Lead with the verdict: `faster`, `slower`, `no measurable difference`, or `inconclusive`.
- State the metric with units, run count, min-max range, and observed limiter (for example, `p50 41 ms -> 33 ms across 7 alternating runs/side, range 32 to 35 ms, limited by single-core JSON parsing`).
- Mark the verdict `inconclusive` if the limiter is unknown, one side ran untuned, or questions 4 and 7 were not checked.

## Other perf material

- Run this checklist on every Stage 5 `OPTIMIZATION` and `SOTA_BENCHMARK` claim inside `coherence-bake` before grading `0..3` BARS rubric evidence in `rubric_grade_gate.py`.

## Attribution

- Adapted under the MIT License (`Copyright (c) 2026 Lauren Tan`) from [`cursor/plugins` `benchmark-checklist`](https://github.com/cursor/plugins/tree/main/pstack/skills/benchmark-checklist).
