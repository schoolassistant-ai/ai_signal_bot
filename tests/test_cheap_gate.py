"""tools/cheap_gate.py: parsing, the G2 fingerprint verdict, the memory guards and the PASS/FAIL line - all with fake runners (no pytest/chunk is executed)."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import cheap_gate as C  # noqa: E402

G2_OK = f'noise\nG2LINE shadow=0 rate=0.03 cache=abc123def456 SIGNALS={C.EXPECT_SIGNALS} OUTCOMES={C.EXPECT_OUTCOMES} n={C.EXPECT_N}\n1 passed in 600s\n'


def test_the_baseline_fingerprints_are_the_documented_ones():
    assert (C.EXPECT_SIGNALS, C.EXPECT_OUTCOMES, C.EXPECT_N) == ('7e1a19d4d0d358d9', '471b124ea033e2e1', 361)
    assert C.EXPECT_SIGNALS in open(os.path.join(ROOT, '.github', 'workflows', 'verify.yml'), encoding='utf-8').read()      # the CI spotfeed leg checks the same values


def test_chunk_result_parsing_and_verdict():
    r = C.parse_result('x\nRESULT passed=1407 failed=0 errors=0 seconds=676 exit=0\n')
    assert r == dict(passed=1407, failed=0, errors=0, seconds=676, exit=0) and C.chunk_ok(r)
    assert not C.chunk_ok(C.parse_result('RESULT passed=10 failed=1 errors=0 seconds=3 exit=1')) and not C.chunk_ok(C.parse_result('RESULT passed=0 failed=0 errors=0 seconds=3 exit=0'))
    assert C.parse_result('no result here') is None and not C.chunk_ok(None)


def test_g2_verdict_needs_the_exact_fingerprints_a_clean_exit_and_the_cheap_leg():
    assert C.g2_verdict(G2_OK, 0)[0] is True
    assert C.g2_verdict(G2_OK, 1) == (False, 'pytest exit code 1')
    assert 'fingerprint differs' in C.g2_verdict(G2_OK.replace(C.EXPECT_SIGNALS, 'deadbeefdeadbeef'), 0)[1]
    assert 'fingerprint differs' in C.g2_verdict(G2_OK.replace('n=361', 'n=360'), 0)[1]
    assert 'unexpected leg' in C.g2_verdict(G2_OK.replace('shadow=0', 'shadow=1'), 0)[1] and 'unexpected leg' in C.g2_verdict(G2_OK.replace('rate=0.03', 'rate=0.10'), 0)[1]
    assert 'no G2LINE' in C.g2_verdict('killed', -9)[1]


def test_the_g2_environment_is_pinned_and_has_no_flag_on_variables():
    e = C.g2_env({'SIM_SHADOW': '3', 'SIM_FLAT_CHECK': '1', 'SIM_FAULT_RATE': '0.10', 'PATH': 'x'})
    assert e['PYTHONHASHSEED'] == '0' and e['SIM_FAULT_RATE'] == '0.03' and 'SIM_SHADOW' not in e and 'SIM_FLAT_CHECK' not in e and e['PATH'] == 'x'


class FakeProc:
    def __init__(self, polls, rc, out=''):
        self.polls, self.returncode, self.killed = polls, None, False
        self.rc, self.out = rc, out

    def poll(self):
        if self.killed:
            return self.returncode
        if self.polls <= 0:
            self.returncode = self.rc
            return self.rc
        self.polls -= 1
        return None

    def kill(self):
        self.killed, self.returncode = True, -9

    def wait(self):
        return self.returncode


def test_a_step_is_not_started_below_the_free_memory_floor_and_a_running_one_is_stopped_before_the_os_kills_it(tmp_path):
    rc, text, note = C.run_step('s', ['x'], str(tmp_path), min_free_gb=3.0, free=lambda: 1.2, popen=lambda *a, **k: (_ for _ in ()).throw(AssertionError('must not start')))
    assert rc is None and 'not started' in note and '1.2 GB' in note
    frees = iter([8.0, 7.0, 0.3, 0.3])
    p = FakeProc(polls=50, rc=0)
    rc, text, note = C.run_step('g2', ['x'], str(tmp_path), min_free_gb=3.0, stop_free_gb=0.6, free=lambda: next(frees), popen=lambda *a, **k: p, sleep=lambda s: None)
    assert p.killed and 'stopped: free memory fell to 0.3 GB' in note
    rc, text, note = C.run_step('ok', ['x'], str(tmp_path), free=lambda: 8.0, popen=lambda *a, **k: FakeProc(2, 0), sleep=lambda s: None)
    assert rc == 0 and note == '' and os.path.exists(tmp_path / 'ok.txt')


def test_main_prints_one_verdict_stops_at_the_first_failure_and_reports_what_was_not_run(tmp_path):
    seen = []
    ok_chunk = 'RESULT passed=5 failed=0 errors=0 seconds=1 exit=0'

    def runner(name, cmd, out_dir, env=None, min_free_gb=3.0):
        seen.append(name)
        if name == 'chunk-check':
            return 0, 'chunk check: 132 test files -> OK', ''
        if name == 'g2-3pct':
            return 0, G2_OK, ''
        return (1, 'RESULT passed=5 failed=2 errors=0 seconds=1 exit=1', '') if name == 'chunk-2' else (0, ok_chunk, '')
    out = []
    assert C.main(['--out-dir', str(tmp_path)], runner=runner, say=out.append) == 1
    assert seen == ['chunk-check', 'chunk-1', 'chunk-2'] and out[-1].startswith('LOCAL CHEAP GATE: FAIL') and any(l.startswith('not run:') and 'chunk-3' in l and 'fuzz-slow' in l and 'g2-3pct' not in l for l in out)
    seen.clear()
    out = []
    assert C.main(['--out-dir', str(tmp_path), '--keep-going', '--chunks', '1', '2', '--with-g2'], runner=runner, say=out.append) == 1 and seen == ['chunk-check', 'chunk-1', 'chunk-2', 'g2-3pct']
    seen.clear()
    out = []
    ok_runner = lambda n, c, o, env=None, min_free_gb=3.0: runner(n, c, o, env, min_free_gb) if n != 'chunk-2' else (0, ok_chunk, '')      # noqa: E731
    assert C.main(['--out-dir', str(tmp_path), '--chunks', '1', '2'], runner=ok_runner, say=out.append) == 0 and out[-1].startswith('LOCAL CHEAP GATE: PASS') and 'g2-3pct' not in seen      # G1 only by default
    assert any('G2 was NOT run here' in l and 'tier=cheap' in l for l in out)
    seen.clear()
    out = []
    assert C.main(['--out-dir', str(tmp_path), '--chunks', '1', '--with-g2'], runner=ok_runner, say=out.append) == 0 and seen[-1] == 'g2-3pct'
    assert C.main(['--out-dir', str(tmp_path), '--g2-only'], runner=ok_runner, say=[].append) == 0
