// Bounded formal specification of harness_core/guard.py decision lattice and
// harness_core/coherence_loop.py bounded fixed-point convergence state machine.
module guard_and_loop_safety {
  pure val ALLOW: int = 0
  pure val FORCE_ASK: int = 1
  pure val DENY: int = 2
  pure val DECISIONS: Set[int] = Set(ALLOW, FORCE_ASK, DENY)

  pure val FAULT_KINDS: Set[str] = Set(
    "empty_stdin",
    "corrupt_json",
    "non_object",
    "timeout",
    "internal_error"
  )

  pure val MIN_MAX_WAVES: int = 1
  pure val MAX_WAVES_LIMIT: int = 5
  pure val MAX_INCOMPLETE_RETRIES: int = 2

  pure val LEDGERS: Set[str] = Set("L1", "L2", "L3", "L4", "L5")
  pure val WAVE_FPS: Set[str] = Set("FP1", "FP2", "FP3", "FP4", "FP5")

  pure val TERMINAL_LOOP_STATES: Set[str] = Set(
    "CONVERGED_CLEAN",
    "FAILED_GATE",
    "OSCILLATION_HALT",
    "MAX_WAVES_HALT",
    "BLOCKED_EXTERNAL"
  )
  pure val ALL_LOOP_STATES: Set[str] = TERMINAL_LOOP_STATES.union(Set("RUNNING"))

  pure def merge_rank(cur: int, cand: int): int =
    if (cand > cur) cand else cur

  pure def ledger_delta_err(wave_count: int, last_ledger: str, files_mod: int, ledger: str): bool =
    wave_count >= 1 and files_mod == 0 and ledger != last_ledger

  var last_event: str

  var guard_decision: int
  var guard_prev_decision: int
  var guard_last_cand: int
  var guard_last_fault: str
  var guard_faulted: bool
  var guard_saw_deny: bool
  var guard_monotone_ok: bool

  var loop_status: str
  var loop_prev_status: str
  var loop_max_waves: int
  var loop_wave_count: int
  var loop_waves_recorded: int
  var loop_incomplete_retries: int
  var loop_seen_ledgers: Set[str]
  var loop_last_ledger: str
  var loop_last_fp: str
  var loop_last_files_modified: int
  var loop_last_test_failures: int
  var loop_last_open_findings: int
  var loop_last_cert_valid: bool
  var loop_last_all_deferred: bool
  var loop_last_ledger_arg: str
  var loop_last_fp_arg: str
  var loop_last_repeated_sig: bool

  action keep_guard = all {
    guard_decision' = guard_decision,
    guard_prev_decision' = guard_prev_decision,
    guard_last_cand' = guard_last_cand,
    guard_last_fault' = guard_last_fault,
    guard_faulted' = guard_faulted,
    guard_saw_deny' = guard_saw_deny,
    guard_monotone_ok' = guard_monotone_ok,
  }

  action keep_loop = all {
    loop_status' = loop_status,
    loop_prev_status' = loop_status,
    loop_max_waves' = loop_max_waves,
    loop_wave_count' = loop_wave_count,
    loop_waves_recorded' = loop_waves_recorded,
    loop_incomplete_retries' = loop_incomplete_retries,
    loop_seen_ledgers' = loop_seen_ledgers,
    loop_last_ledger' = loop_last_ledger,
    loop_last_fp' = loop_last_fp,
    loop_last_files_modified' = loop_last_files_modified,
    loop_last_test_failures' = loop_last_test_failures,
    loop_last_open_findings' = loop_last_open_findings,
    loop_last_cert_valid' = loop_last_cert_valid,
    loop_last_all_deferred' = loop_last_all_deferred,
    loop_last_ledger_arg' = loop_last_ledger_arg,
    loop_last_fp_arg' = loop_last_fp_arg,
    loop_last_repeated_sig' = false,
  }

  action init = {
    nondet mw = oneOf(Set(1, 2, 3, 4, 5))
    all {
      last_event' = "init",
      guard_decision' = ALLOW,
      guard_prev_decision' = ALLOW,
      guard_last_cand' = ALLOW,
      guard_last_fault' = "",
      guard_faulted' = false,
      guard_saw_deny' = false,
      guard_monotone_ok' = true,
      loop_status' = "RUNNING",
      loop_prev_status' = "RUNNING",
      loop_max_waves' = mw,
      loop_wave_count' = 0,
      loop_waves_recorded' = 0,
      loop_incomplete_retries' = 0,
      loop_seen_ledgers' = Set(),
      loop_last_ledger' = "",
      loop_last_fp' = "",
      loop_last_files_modified' = 0,
      loop_last_test_failures' = 0,
      loop_last_open_findings' = 0,
      loop_last_cert_valid' = true,
      loop_last_all_deferred' = false,
      loop_last_ledger_arg' = "",
      loop_last_fp_arg' = "",
      loop_last_repeated_sig' = false,
    }
  }

  action guard_merge_segment(cand: int): bool = {
    val next_dec = merge_rank(guard_decision, cand)
    val next_saw = guard_saw_deny or (cand == DENY)
    val next_mono = guard_monotone_ok and (next_dec >= guard_decision)
    all {
      not(guard_faulted),
      cand.in(DECISIONS),
      last_event' = "guard_merge",
      guard_prev_decision' = guard_decision,
      guard_decision' = next_dec,
      guard_last_cand' = cand,
      guard_last_fault' = "",
      guard_faulted' = false,
      guard_saw_deny' = next_saw,
      guard_monotone_ok' = next_mono,
      keep_loop,
    }
  }

  action guard_fault(kind: str): bool = {
    val next_mono = guard_monotone_ok and (DENY >= guard_decision)
    all {
      kind.in(FAULT_KINDS),
      last_event' = "guard_fault",
      guard_prev_decision' = guard_decision,
      guard_decision' = DENY,
      guard_last_cand' = DENY,
      guard_last_fault' = kind,
      guard_faulted' = true,
      guard_saw_deny' = true,
      guard_monotone_ok' = next_mono,
      keep_loop,
    }
  }

  action guard_reset_call = all {
    last_event' = "guard_reset",
    guard_decision' = ALLOW,
    guard_prev_decision' = ALLOW,
    guard_last_cand' = ALLOW,
    guard_last_fault' = "",
    guard_faulted' = false,
    guard_saw_deny' = false,
    guard_monotone_ok' = guard_monotone_ok,
    keep_loop,
  }

  action loop_incomplete_retry = {
    val next_retries = loop_incomplete_retries + 1
    val next_status = if (next_retries > MAX_INCOMPLETE_RETRIES) "FAILED_GATE" else "RUNNING"
    all {
      loop_status == "RUNNING",
      last_event' = "loop_retry",
      keep_guard,
      loop_prev_status' = loop_status,
      loop_status' = next_status,
      loop_max_waves' = loop_max_waves,
      loop_wave_count' = loop_wave_count,
      loop_waves_recorded' = loop_waves_recorded,
      loop_incomplete_retries' = next_retries,
      loop_seen_ledgers' = loop_seen_ledgers,
      loop_last_ledger' = loop_last_ledger,
      loop_last_fp' = loop_last_fp,
      loop_last_files_modified' = loop_last_files_modified,
      loop_last_test_failures' = loop_last_test_failures,
      loop_last_open_findings' = loop_last_open_findings,
      loop_last_cert_valid' = loop_last_cert_valid,
      loop_last_all_deferred' = loop_last_all_deferred,
      loop_last_ledger_arg' = loop_last_ledger_arg,
      loop_last_fp_arg' = loop_last_fp_arg,
      loop_last_repeated_sig' = false,
    }
  }

  action loop_airtight(
    files_mod: int,
    test_fail: int,
    open_find: int,
    cert_ok: bool,
    ledger: str,
    fp: str
  ): bool = {
    val d_err = ledger_delta_err(loop_wave_count, loop_last_ledger, files_mod, ledger)
    val clean_ok = not(d_err) and files_mod == 0 and test_fail == 0 and open_find == 0 and cert_ok
    val next_status = if (clean_ok) "CONVERGED_CLEAN" else "FAILED_GATE"
    val next_wave = if (clean_ok) (loop_wave_count + 1) else loop_wave_count
    val next_ledgers = if (clean_ok) loop_seen_ledgers.union(Set(ledger)) else loop_seen_ledgers
    all {
      loop_status == "RUNNING",
      ledger.in(LEDGERS),
      fp.in(WAVE_FPS),
      last_event' = "loop_airtight",
      keep_guard,
      loop_prev_status' = loop_status,
      loop_status' = next_status,
      loop_max_waves' = loop_max_waves,
      loop_wave_count' = next_wave,
      loop_waves_recorded' = loop_waves_recorded + 1,
      loop_incomplete_retries' = 0,
      loop_seen_ledgers' = next_ledgers,
      loop_last_ledger' = if (clean_ok) ledger else loop_last_ledger,
      loop_last_fp' = if (clean_ok) fp else loop_last_fp,
      loop_last_files_modified' = files_mod,
      loop_last_test_failures' = test_fail,
      loop_last_open_findings' = open_find,
      loop_last_cert_valid' = cert_ok,
      loop_last_all_deferred' = false,
      loop_last_ledger_arg' = ledger,
      loop_last_fp_arg' = fp,
      loop_last_repeated_sig' = false,
    }
  }

  action loop_proceed_fix(
    files_mod: int,
    test_fail: int,
    open_find: int,
    all_def: bool,
    ledger: str,
    fp: str
  ): bool = {
    val d_err = ledger_delta_err(loop_wave_count, loop_last_ledger, files_mod, ledger)
    val can_ext = all_def and open_find > 0
    val osc = ledger.in(loop_seen_ledgers) or (
      loop_waves_recorded > 0 and loop_last_fp == fp and loop_last_open_findings == open_find
    )
    val next_wave = loop_wave_count + 1
    val failed = d_err or (files_mod == 0 and not(can_ext))
    val next_status =
      if (d_err) "FAILED_GATE"
      else if (files_mod == 0) (if (can_ext) "BLOCKED_EXTERNAL" else "FAILED_GATE")
      else if (osc) "OSCILLATION_HALT"
      else if (next_wave >= loop_max_waves) "MAX_WAVES_HALT"
      else "RUNNING"
    val repeated_sig = not(d_err) and files_mod > 0 and osc
    all {
      loop_status == "RUNNING",
      ledger.in(LEDGERS),
      fp.in(WAVE_FPS),
      last_event' = "loop_proceed_fix",
      keep_guard,
      loop_prev_status' = loop_status,
      loop_status' = next_status,
      loop_max_waves' = loop_max_waves,
      loop_wave_count' = if (failed) loop_wave_count else next_wave,
      loop_waves_recorded' = loop_waves_recorded + 1,
      loop_incomplete_retries' = 0,
      loop_seen_ledgers' = if (failed) loop_seen_ledgers else loop_seen_ledgers.union(Set(ledger)),
      loop_last_ledger' = if (failed) loop_last_ledger else ledger,
      loop_last_fp' = if (failed) loop_last_fp else fp,
      loop_last_files_modified' = files_mod,
      loop_last_test_failures' = test_fail,
      loop_last_open_findings' = open_find,
      loop_last_cert_valid' = true,
      loop_last_all_deferred' = all_def,
      loop_last_ledger_arg' = ledger,
      loop_last_fp_arg' = fp,
      loop_last_repeated_sig' = repeated_sig,
    }
  }

  action loop_terminal_stutter = all {
    loop_status.in(TERMINAL_LOOP_STATES),
    last_event' = "loop_terminal_stutter",
    keep_guard,
    keep_loop,
  }

  action step = {
    nondet cand = oneOf(DECISIONS)
    nondet kind = oneOf(FAULT_KINDS)
    nondet files_mod = oneOf(Set(0, 1, 2))
    nondet test_fail = oneOf(Set(0, 1))
    nondet open_find = oneOf(Set(0, 1, 2))
    nondet cert_ok = oneOf(Set(false, true))
    nondet all_def = oneOf(Set(false, true))
    nondet ledger = oneOf(LEDGERS)
    nondet fp = oneOf(WAVE_FPS)
    any {
      guard_merge_segment(cand),
      guard_fault(kind),
      guard_reset_call,
      loop_incomplete_retry,
      loop_airtight(files_mod, test_fail, open_find, cert_ok, ledger, fp),
      loop_proceed_fix(files_mod, test_fail, open_find, all_def, ledger, fp),
      loop_terminal_stutter,
    }
  }

  val inv_guard_valid_domain: bool =
    guard_decision.in(DECISIONS) and guard_prev_decision.in(DECISIONS)

  val inv_guard_deny_absorption: bool =
    guard_saw_deny implies (guard_decision == DENY)

  val inv_guard_monotone_escalation: bool =
    guard_monotone_ok and (guard_decision >= guard_prev_decision)

  val inv_guard_fail_closed_fault: bool =
    guard_faulted implies (guard_decision == DENY)

  val inv_loop_valid_bounds: bool = all {
    loop_status.in(ALL_LOOP_STATES),
    MIN_MAX_WAVES <= loop_max_waves,
    loop_max_waves <= MAX_WAVES_LIMIT,
    0 <= loop_wave_count,
    loop_wave_count <= loop_max_waves,
    0 <= loop_waves_recorded,
    loop_waves_recorded <= loop_max_waves,
    (loop_status == "RUNNING") implies (loop_wave_count < loop_max_waves),
  }

  val inv_loop_terminal_absorption: bool =
    loop_prev_status.in(TERMINAL_LOOP_STATES) implies (loop_status == loop_prev_status)

  val inv_loop_converged_clean_preconditions: bool =
    (loop_status == "CONVERGED_CLEAN") implies all {
      loop_last_files_modified == 0,
      loop_last_test_failures == 0,
      loop_last_open_findings == 0,
      loop_last_cert_valid,
    }

  val inv_loop_oscillation_detected: bool =
    (last_event == "loop_proceed_fix" and loop_last_repeated_sig) implies (
      loop_status == "OSCILLATION_HALT"
    )

  val inv_loop_retry_bound: bool =
    (loop_status == "RUNNING") implies (loop_incomplete_retries <= MAX_INCOMPLETE_RETRIES)

  val safety_invariant: bool = all {
    inv_guard_valid_domain,
    inv_guard_deny_absorption,
    inv_guard_monotone_escalation,
    inv_guard_fail_closed_fault,
    inv_loop_valid_bounds,
    inv_loop_terminal_absorption,
    inv_loop_converged_clean_preconditions,
    inv_loop_oscillation_detected,
    inv_loop_retry_bound,
  }
}
