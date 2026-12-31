"""G1 chunk runner for the verify-change skill.

Usage (run from the repo root, ONE chunk per command, in the foreground):
    python .claude/skills/verify-change/chunks.py --check      # every tests/test_*.py is in exactly one chunk
    python .claude/skills/verify-change/chunks.py 1            # run chunk 1, print counts + seconds
    python .claude/skills/verify-change/chunks.py fuzz-fast    # fuzz file, test 1 alone
    python .claude/skills/verify-change/chunks.py fuzz-slow    # fuzz file, test 2 alone
    python .claude/skills/verify-change/chunks.py list

Why chunks: the machine kills big pytest runs for memory pressure (see HANDOFF.md), so the suite is
never run in one invocation. Chunks 1-4 are the AUDIT v3 lists (AUDIT_V3_REPORT section 6); chunks
5-7 hold every test file added since. --check fails if a test file exists that no chunk lists, so a
new test file can never silently escape the gate.

Note: pytest.ini already passes -q (adding another -q would hide the summary line). Default options already exclude the `live` and `replay` markers; the long-run
simulation (G2) and replay tests are NOT part of G1 chunks - see SKILL.md.
"""
import glob
import os
import re
import subprocess
import sys
import time

CHUNKS = {
    '1': ['execution', 'execution_guard', 'account_sync', 'account_sync_guard', 'max_open', 'atomic_save',
          'persistence', 'instance_lock', 'graceful_shutdown'],
    '2': ['binance_account', 'binance_execution', 'price_rounding', 'reconcile', 'healthcheck', 'research',
          'cross_sectional', 'telegram_output', 'send_long', 'telegram_secrets'],
    '3': ['robustness', 'verify2_fixes', 'production_bugs', 'section_j_findings', 'telegram_ux',
          'stats_status_text', 'failure_injection', 'derivs'],
    '4': ['features_meta', 'futures_scaling', 'model', 'model_version', 'no_lookahead', 'signal_levels',
          'sizing', 'time_boundaries', 'trades_update', 'user_layer', 'xs_reference_population',
          'migrate_predictions_csv', 'chat_send'],
    '5': ['binance_live_execution', 'duplicate_order_safety', 'sim_sl_invariant', 'sim_fault_streams', 'mode_resume', 'fake_exchange_reduce_only',
          'symbol_ownership', 'journal', 'mode', 'a10_close_message', 'a11_msg_fixes', 'a12_manual_close_scale', 'a13_spotfeed_diag', 'a14_target_names', 'a15_broadcast', 'b_review1', 'b_review2', 'spec_gaps'],
    '6': ['seedvariants', 'stoprules', 'posfilter', 'edgestrata', 'funding_sim', 'exit_plans', 'exit_plans_execution', 'live_check', 'live_confirm_auto', 'live_risk_limits',
          'exec_debug_and_e2e_commands', 'testnet_e2e', 'live_account_smoke', 'a9_spot_import', 'spotfeed_prewarm', 'spotfeed_readout', 'provisional_r', 'async_followups', 'futrec', 'futrec_disk', 'broadcast_realtime', 'startup_universe', 'reconciler', 'status_export', 'status_export_brain', 'btc_panel', 'needs_notice', 'risk_controls', 'weekly_summary', 'brain_overlay', 'dashboard_function', 'drift', 'drift_features', 'promote_notice'],
    # new test files added by later roadmap tasks go into chunk 7 (or a new chunk) - --check enforces it
    '7': ['state_load_after_lock', 'backup', 'status_pnl_unknown', 'health', 'entry_race', 'rate_limit_backoff', 'degraded_heartbeat', 'dead_id', 'e2e_isolation', 'sl_never_cancelled', 'fetch_window', 'fetch_feed', 'bot_event_dispatch', 'panic_not_behind_lock', 'train_futures', 'warmup_parity', 'wf_futures', 'registry', 'shadow', 'purge_calib', 'wf_mtm', 'backup_registry', 'shadow_bot_hook', 'longrun_cache', 'save_race', 'futures_live_parity', 'futfeed', 'shadow_futures', 'challenger_pack', 'shadow_report', 'futfeed_audit', 'unconfirmed_entry', 'futfeed_visibility', 'futfeed_coverage', 'futfeed_frame', 'commissions', 'announce_once', 'exit_slippage', 'daily_report_live', 'exit_research', 'exit_stage', 'shadow_deferred', 'same_dir_half_size', 'announcements', 'flat_check', 'sl_research', 'msg_batch', 'startup_recovery', 'macro_research', 'promotion', 's3sigv4', 'bucket_selftest', 'cheap_gate', 'spot_data', 'spot_pack', 'monthly_job', 'champion_export', 'monthly_job_review', 'monthly_schedule', 'weightlog', 'spotfeed', 'monthly_progress', 'spot_parallel', 'monthly_gate_d', 'signal_dump', 'universe_cache', 'conc_research', 'rel_research', 'monthly_decision_table', 'spot_report', 'live_vs_sim', 'risk_pct_at_entry', 'research_plans_match_bot', 'spotfeed_unicode_warmup', 'auto_messages', 'live_stream_dust', 'monthly_deadman', 'stop_slip', 'attr_dump', 'attr_dump_monthly', 'attr_stage', 'a1_safety', 'a1_panic_reconcile_deadlock', 'a2_small', 'a2_ux', 'watchdog', 'live_entry_fail_closed', 'a5_entry_journal', 'a7_branch2b', 'a8_equity_isolated', 'monthly_package_send', 'pit_universe', 'equity_stop_study', 's0l_batch1', 'pseries', 's1rm1', 'rmodel', 'lab4', 'feature_ref', 'brain', 'futarchive', 'brain_auto', 'owner_gate', 'qa_fixes_a', 'qa_fixes_b', 'qa_fixes_c', 'sl_algo_watch', 'stop_all_reports', 'a61_records', 'a64_broadcast_rt', 'a65_committee', 'a67_ban_alert', 'a72_telegram_dead', 'a73_callback_owner', 'a76_refit_evidence', 'a78_error_redact', 'a79_health_stale', 'a82_guards_alert_only', 'a86_weekly_normal'],
}
# the fuzz file is run as two separate invocations (one test each), never as one file
FUZZ = {'fuzz-fast': 'tests/test_state_machine_fuzz.py::test_fast_fuzz_layer',
        'fuzz-slow': 'tests/test_state_machine_fuzz.py::test_slow_fuzz_layer_exercises_real_run_cycle_gating'}
# not chunked: long-run simulation + test_replay need -m replay (G2); the fuzz file has its own two entries above
EXCLUDED = {'long_run_simulation', 'state_machine_fuzz', 'replay'}


def all_test_names():
    return sorted(re.sub(r'^test_|\.py$', '', os.path.basename(p)) for p in glob.glob('tests/test_*.py'))


def check():
    listed = [n for names in CHUNKS.values() for n in names]
    dup = sorted({n for n in listed if listed.count(n) > 1})
    present = set(all_test_names())
    missing = sorted(present - set(listed) - EXCLUDED)
    ghost = sorted(set(listed) - present)
    ok = not (dup or missing or ghost)
    print(f'chunk check: {len(present)} test files, {len(listed)} chunked, '
          f'unchunked={missing} duplicated={dup} nonexistent={ghost} -> {"OK" if ok else "FAIL"}')
    return 0 if ok else 1


def run(targets):
    t0 = time.time()
    for stream in (sys.stdout, sys.stderr):                  # Windows consoles default to cp1252: pytest prints Arabic, and a replacement char must never crash the runner
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except Exception:  # noqa: BLE001
            pass
    env = {**os.environ, 'PYTHONIOENCODING': 'utf-8'}
    p = subprocess.run([sys.executable, '-m', 'pytest', '-p', 'no:cacheprovider', *targets],
                       capture_output=True, text=True, encoding='utf-8', errors='replace', env=env)    # pytest prints Arabic: never let the Windows default codec crash the runner
    tail = (p.stdout + p.stderr).strip().splitlines()
    print('\n'.join(tail[-25:]))
    m = re.search(r'(\d+) passed', p.stdout)
    f = re.search(r'(\d+) failed', p.stdout)
    e = re.search(r'(\d+) error', p.stdout)
    print(f'RESULT passed={m.group(1) if m else 0} failed={f.group(1) if f else 0} '
          f'errors={e.group(1) if e else 0} seconds={time.time() - t0:.0f} exit={p.returncode}')
    return p.returncode


def main(argv):
    if not argv or argv[0] == 'list':
        for k, v in CHUNKS.items():
            print(k, v)
        print('fuzz-fast / fuzz-slow')
        return 0
    if argv[0] == '--check':
        return check()
    if argv[0] in FUZZ:
        return run([FUZZ[argv[0]]])
    if argv[0] in CHUNKS:
        if not CHUNKS[argv[0]]:
            print('RESULT passed=0 failed=0 errors=0 seconds=0 exit=0  (chunk empty - skipped)')
            return 0
        return run([f'tests/test_{n}.py' for n in CHUNKS[argv[0]]])
    print('unknown chunk', argv[0])
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
