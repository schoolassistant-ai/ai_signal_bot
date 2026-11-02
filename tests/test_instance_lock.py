"""AUDIT v3: the single-instance lock that stops an overlapping redeploy from running two bot
processes against the same candle at once. Exercises the REAL OS-level file lock (fcntl.flock on
POSIX, msvcrt.locking on Windows) via two independent open() calls racing for the same file -
not a mocked-out primitive - so these tests are meaningful on whichever platform runs them."""
import threading

import instance_lock


def test_acquire_succeeds_immediately_when_nothing_else_holds_the_lock(tmp_path):
    path = str(tmp_path / 'bot.lock')
    fh = instance_lock.acquire(timeout_seconds=5, poll_seconds=0.05, lock_path=path)
    assert fh is not None
    instance_lock.release(fh)


def test_only_one_of_two_competitors_acquires_the_lock(tmp_path):
    path = str(tmp_path / 'bot.lock')
    fh1 = instance_lock.acquire(timeout_seconds=5, poll_seconds=0.05, lock_path=path)
    assert fh1 is not None

    result = {}

    def competitor():
        result['fh2'] = instance_lock.acquire(timeout_seconds=0.4, poll_seconds=0.05, lock_path=path)

    t = threading.Thread(target=competitor)
    t.start()
    t.join()

    assert result['fh2'] is None, 'a second competitor must never get the lock while the first holds it'
    instance_lock.release(fh1)


def test_a_waiting_competitor_gets_the_lock_once_the_holder_releases_it(tmp_path):
    path = str(tmp_path / 'bot.lock')
    fh1 = instance_lock.acquire(timeout_seconds=5, poll_seconds=0.05, lock_path=path)
    assert fh1 is not None

    result = {}

    def competitor():
        result['fh2'] = instance_lock.acquire(timeout_seconds=3, poll_seconds=0.05, lock_path=path)

    t = threading.Thread(target=competitor)
    t.start()
    instance_lock.release(fh1)  # release shortly after the competitor starts polling
    t.join()

    assert result['fh2'] is not None, 'once released, a waiting competitor must get the lock within its timeout'
    instance_lock.release(result['fh2'])


def test_release_with_none_is_a_noop():
    instance_lock.release(None)  # must not raise


def test_a_held_lock_can_be_reacquired_after_the_file_handle_is_simply_closed(tmp_path):
    """Simulates the crash-safety guarantee: closing the fd (what the OS does automatically when
    a process dies, with or without a clean release() call) must free the lock for the next
    acquirer - there is no on-disk state that needs manual cleanup."""
    path = str(tmp_path / 'bot.lock')
    fh1 = instance_lock.acquire(timeout_seconds=5, poll_seconds=0.05, lock_path=path)
    assert fh1 is not None
    fh1.close()  # not release() - simulates an abrupt process death, not a graceful shutdown

    fh2 = instance_lock.acquire(timeout_seconds=2, poll_seconds=0.05, lock_path=path)
    assert fh2 is not None, 'the OS must free the lock the instant the holder\'s fd is closed'
    instance_lock.release(fh2)
