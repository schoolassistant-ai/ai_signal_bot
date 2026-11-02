"""AUDIT v3 / Layer 2 follow-up: an exclusive single-instance lock so at most one bot process is
ever running cycles, sending Telegram messages, holding streams, placing testnet orders, or
writing state.json at a time.

Why this matters now, not in phase 3: a Railway redeploy's immediate startup cycle (bot.py's
RUN_NOW path) can process the exact same already-closed candle a second time if it lands within
the same hourly window as the previous container's last cycle - VERIFY_REPORT.md already caught
real evidence of this (duplicate predictions.csv rows, same timestamp, two different ranking
populations, minutes apart after a restart). Without a lock, that reprocessing could send a
genuinely duplicate new signal: two Telegram messages, two testnet entries today, two real
entries once phase 3 goes live - and whichever process's state.json save lands last would
silently discard the other's tracking of its own "duplicate" signal.

POSIX (production: Railway's python:3.13-slim container) uses fcntl.flock - advisory, held for
the life of the open file descriptor, and released automatically by the OS the instant the
process dies or the descriptor is closed, crash or not. No stale lock to clean up by hand: a
killed process (OOM, `railway restart`, a crash) can never leave the lock stuck held. Windows
(local dev) uses msvcrt.locking on the same file as an equivalent exclusive, non-blocking lock,
so tests exercise a real OS-level lock on every platform instead of a mocked-out primitive.

Checked directly against Railway's own docs (docs.railway.com/reference/volumes) rather than
assumed: Railway explicitly guarantees "we prevent multiple deployments from being active and
mounted to the same service at once" - a redeploy of a service with a volume attached gets "a
small amount of downtime... even if there is a healthcheck endpoint configured," specifically
BECAUSE the old and new containers are never both given the volume at the same time. Replicas
are also disallowed outright on a volume-backed service ("replicas cannot be used with
volumes"). So Railway's own platform already rules out the literal two-containers-writing-at-
once case this module's docstring originally worried about - flock is NOT the thing preventing
that; Railway's deploy orchestration is.

What flock here actually still buys, given that:
  (1) A fail-loud, fail-fast guard rather than a silent assumption - if Railway's guarantee ever
      doesn't hold for some reason (a platform bug, a future architecture change, a
      misconfiguration that somehow enables multi-replica despite the volume), this process
      exits non-zero immediately instead of quietly running a second, uncoordinated cycle.
  (2) Protection against a human accident, not a platform race: e.g. running this bot locally
      against a copy or direct mount of the same /data path while the Railway deployment is also
      live, or two deploy triggers somehow landing on the same instance.
  (3) It does NOT, by itself, prevent the actual observed risk from VERIFY_REPORT.md Section A.1
      (the new container's own RUN_NOW startup cycle reprocessing the same already-closed candle
      the just-torn-down old container's last cycle also processed) - that's a SEQUENTIAL
      restart, not a concurrency race, so the new process acquires this lock immediately with no
      contention at all. The real defence against THAT is bot.py's graceful SIGTERM handling
      (_handle_sigterm/_interruptible_sleep_until): it lets the old container's in-flight cycle
      step - including its per-signal state.json save, which already happens right after each
      Telegram send, not batched at the end - finish inside Railway's shutdown grace period
      instead of being hard-killed mid-write, so by the time the new container starts, anything
      the old one already sent is already durably on disk and correctly seen as "already open"
      on the new container's very first cycle. Layer 2's execution-side pre-check (positionRisk +
      open orders in execution.py) covers the same gap specifically for testnet entries."""
import logging
import os
import time

import config

log = logging.getLogger('instance_lock')

LOCK_PATH = os.path.join(config.DATA_DIR, 'bot.lock')

try:
    import fcntl
    _POSIX = True
except ImportError:
    import msvcrt
    _POSIX = False


def _try_lock(fh):
    fh.seek(0)
    try:
        if _POSIX:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        return True
    except OSError:
        return False


def acquire(timeout_seconds=60, poll_seconds=2, lock_path=None):
    """Blocks (polling every poll_seconds) up to timeout_seconds trying to get the exclusive
    lock. Returns an open, locked file handle on success - callers must keep it referenced for as
    long as the lock should be held, and pass it to release() on a clean shutdown (otherwise the
    OS frees it automatically the instant the process exits, crash or not). Returns None if the
    timeout elapses first - callers must treat that as fatal: exit non-zero without running any
    cycle, sending any Telegram message, starting any stream, or writing state, so Railway
    restarts the process and it tries again from a clean slate."""
    path = lock_path or LOCK_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    deadline = time.time() + timeout_seconds
    while True:
        fh = open(path, 'a+')
        if _try_lock(fh):
            fh.seek(0)
            fh.truncate()
            fh.write(str(os.getpid()))
            fh.flush()
            return fh
        fh.close()
        if time.time() >= deadline:
            return None
        time.sleep(poll_seconds)


def release(fh):
    """Explicit release, used on a graceful shutdown to free the lock immediately rather than
    waiting on process exit. Safe to call with None (e.g. if acquire() never succeeded)."""
    if fh is None:
        return
    try:
        if _POSIX:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        else:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    finally:
        fh.close()
