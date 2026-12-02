r"""The LOCAL gate (CI policy 2026-11-24, amended: the laptop has 8 GB RAM, so G2 is NOT run locally by default): chunk check + G1 chunks one at a time, then ONE line
`LOCAL CHEAP GATE: PASS` / `FAIL`.

    LOCAL ENVIRONMENT (2026-12-01): the global Python is not used. One-time setup, in the repo root:
        py -3.12 -m venv .venv ; .venv\Scripts\python.exe -m pip install -r requirements.txt pytest psutil hypothesis      (.venv/ is in .gitignore)
    then run everything with it:  .venv\Scripts\python.exe tools/cheap_gate.py   (the chunks run with the same interpreter: sys.executable)

    python tools/cheap_gate.py                 # chunk check, chunks 1-7, fuzz-fast, fuzz-slow (G1 only; G2 runs on GitHub: gh workflow run verify --ref <branch> -f tier=cheap)
    python tools/cheap_gate.py --with-g2       # ... and the G2 3 % fingerprint check locally (needs a machine with the memory; about 10-15 min more)
    python tools/cheap_gate.py --g2-only       # the fingerprint check only
    python tools/cheap_gate.py --chunks 7 fuzz-fast --keep-going --min-free-gb 4

Everything runs ONE command at a time (never in parallel; the machine kills big runs for memory pressure). Before every step the free memory is checked and a step is NOT started
below --min-free-gb; while G2 runs the free memory is sampled every few seconds and the run is stopped (reported as FAIL: memory) before the OS has to kill something else.
Full output of every step goes to state/local_gate/<step>.txt. It never touches git, the network or any secret.

G2 expectation (3 %, shadow off, PYTHONHASHSEED=0 as in CI): SIGNALS=079f03dc8e10f91b OUTCOMES=0130429e5f77efc3 n=362. If the baseline changes ON PURPOSE, update EXPECT_* below, in
.github/workflows/verify.yml (g2-spotfeed) and in ROADMAP.md 0.8a together.
"""
import argparse
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHUNKS_PY = os.path.join(ROOT, '.claude', 'skills', 'verify-change', 'chunks.py')
DEFAULT_CHUNKS = ['1', '2', '3', '4', '5', '6', '7', 'fuzz-fast', 'fuzz-slow']
EXPECT_SIGNALS, EXPECT_OUTCOMES, EXPECT_N = '079f03dc8e10f91b', '0130429e5f77efc3', 362
RESULT_RE = re.compile(r'^RESULT passed=(\d+) failed=(\d+) errors=(\d+) seconds=(\d+) exit=(-?\d+)', re.M)
G2LINE_RE = re.compile(r'^G2LINE shadow=(\S+) rate=(\S+) cache=(\S+) SIGNALS=(\S+) OUTCOMES=(\S+) n=(\d+)', re.M)


def parse_result(text):
    """chunks.py's `RESULT ...` line -> dict or None."""
    m = RESULT_RE.search(text or '')
    return None if not m else dict(zip(('passed', 'failed', 'errors', 'seconds', 'exit'), map(int, m.groups())))


def chunk_ok(res):
    return bool(res) and res['failed'] == 0 and res['errors'] == 0 and res['exit'] == 0 and res['passed'] > 0


def parse_g2line(text):
    m = G2LINE_RE.search(text or '')
    return None if not m else dict(shadow=m.group(1), rate=m.group(2), cache=m.group(3), signals=m.group(4), outcomes=m.group(5), n=int(m.group(6)))


def g2_verdict(text, rc):
    """(ok, why): the pytest run passed AND its G2LINE equals the baseline fingerprints (3 %, shadow 0, n=360)."""
    g = parse_g2line(text)
    if g is None:
        return False, 'no G2LINE in the output (the run did not finish)'
    if rc != 0:
        return False, f'pytest exit code {rc}'
    if g['shadow'] != '0' or g['rate'] not in ('0.03', '0.030'):
        return False, f"unexpected leg shadow={g['shadow']} rate={g['rate']} (the cheap gate is shadow 0 at 3 %)"
    if (g['signals'], g['outcomes'], g['n']) != (EXPECT_SIGNALS, EXPECT_OUTCOMES, EXPECT_N):
        return False, f"fingerprint differs: SIGNALS={g['signals']} OUTCOMES={g['outcomes']} n={g['n']} (expected {EXPECT_SIGNALS} / {EXPECT_OUTCOMES} / {EXPECT_N})"
    return True, f"SIGNALS={g['signals']} OUTCOMES={g['outcomes']} n={g['n']}"


def free_gb():
    try:
        import psutil
        return psutil.virtual_memory().available / 1e9
    except Exception:  # noqa: BLE001
        return None


def run_step(name, cmd, out_dir, env=None, min_free_gb=2.5, stop_free_gb=0.6, free=free_gb, popen=subprocess.Popen, poll_s=3.0, sleep=time.sleep):
    """Runs one command to completion, output to out_dir/<name>.txt. Returns (rc, text, note); note != '' when it was not started or was stopped for memory."""
    stop_free_gb = min(stop_free_gb, min_free_gb / 2)                  # a lowered start floor lowers the stop floor too
    f = free()
    if f is not None and f < min_free_gb:
        return None, '', f'not started: only {f:.1f} GB memory free (need {min_free_gb:.1f}); close other programs and run again'
    path = os.path.join(out_dir, name.replace('/', '_') + '.txt')
    os.makedirs(out_dir, exist_ok=True)
    note = ''
    with open(path, 'w', encoding='utf-8', errors='replace') as fh:
        p = popen(cmd, cwd=ROOT, env=env, stdout=fh, stderr=subprocess.STDOUT)
        while p.poll() is None:
            sleep(poll_s)
            f = free()
            if f is not None and f < stop_free_gb:
                p.kill()
                p.wait()
                note = f'stopped: free memory fell to {f:.1f} GB (below {stop_free_gb:.1f} GB)'
                break
    with open(path, encoding='utf-8', errors='replace') as fh:
        text = fh.read()
    return p.returncode, text, note


def g2_env(base=None):
    e = dict(os.environ if base is None else base)
    for k in [k for k in e if k.startswith('SIM_')]:
        del e[k]                                                        # no flag-on leg in the cheap gate
    e.update(PYTHONHASHSEED='0', SIM_FAULT_RATE='0.03')
    return e


def main(argv=None, runner=run_step, say=print):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--chunks', nargs='*', default=None, help='chunks to run (default: all nine)')
    ap.add_argument('--with-g2', action='store_true', help='also run the G2 3 %% fingerprint check locally (default: G2 runs on GitHub, tier=cheap)')
    ap.add_argument('--g2-only', action='store_true')
    ap.add_argument('--keep-going', action='store_true', help='run the remaining steps after a failure (default: stop at the first one)')
    ap.add_argument('--min-free-gb', type=float, default=2.5)
    ap.add_argument('--out-dir', default=os.path.join(ROOT, 'state', 'local_gate'))
    a = ap.parse_args(argv)
    steps, results, t0 = [], [], time.time()
    if not a.g2_only:
        steps.append(('chunk-check', [sys.executable, CHUNKS_PY, '--check'], 'check'))
        steps += [(f'chunk-{c}', [sys.executable, CHUNKS_PY, c], 'chunk') for c in (a.chunks if a.chunks else DEFAULT_CHUNKS)]
    if a.with_g2 or a.g2_only:
        steps.append(('g2-3pct', [sys.executable, '-m', 'pytest', '-m', 'replay', '-s', 'tests/test_long_run_simulation.py', '-q'], 'g2'))
    for name, cmd, kind in steps:
        s = time.time()
        rc, text, note = runner(name, cmd, a.out_dir, env=g2_env() if kind == 'g2' else None, min_free_gb=a.min_free_gb)
        if note:
            ok, detail = False, note
        elif kind == 'check':
            ok, detail = (rc == 0 and ' OK' in text), (text.strip().splitlines() or ['no output'])[-1]
        elif kind == 'chunk':
            r = parse_result(text)
            ok, detail = chunk_ok(r), (f"passed={r['passed']} failed={r['failed']} errors={r['errors']}" if r else 'no RESULT line (the chunk did not finish)')
        else:
            ok, detail = g2_verdict(text, rc)
        results.append((name, ok))
        say(f"{'PASS' if ok else 'FAIL'}  {name:<12} {time.time() - s:6.0f} s  {detail}")
        if not ok and not a.keep_going:
            break
    done = {n for n, _ in results}
    skipped = [n for n, _, _ in steps if n not in done]
    allok = bool(results) and all(ok for _, ok in results) and not skipped
    if skipped:
        say('not run: ' + ', '.join(skipped))
    if allok and not (a.with_g2 or a.g2_only):
        say('G2 was NOT run here (policy: G2 on GitHub): gh workflow run verify --ref <branch> -f tier=cheap  (HIGH tier: the full matrix instead)')
    say(f"LOCAL CHEAP GATE: {'PASS' if allok else 'FAIL'}  ({time.time() - t0:.0f} s, output in {os.path.relpath(a.out_dir, ROOT)})")
    return 0 if allok else 1


if __name__ == '__main__':
    sys.exit(main())
