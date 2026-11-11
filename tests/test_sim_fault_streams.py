"""T0.1c: the long-run simulation's fault decisions are independent per (method, call index)."""
from test_long_run_simulation import IndependentFaults


def _run(calls, rate=0.3, seed=1):
    f = IndependentFaults(seed, 'x')
    return [(w, f.fires(w, rate)) for w in calls]


def test_a_methods_decisions_do_not_depend_on_other_methods_calls():
    only_a = [d for w, d in _run(['a'] * 50) if w == 'a']
    mixed = [d for w, d in _run(['a', 'b', 'b', 'c'] * 50) if w == 'a']
    assert mixed[:50] == only_a  # extra calls to b/c never shift a's faults


def test_deterministic_and_seed_sensitive_and_label_sensitive():
    calls = ['a', 'b'] * 40
    assert _run(calls) == _run(calls)
    assert _run(calls, seed=1) != _run(calls, seed=2)
    assert IndependentFaults(1, 'x').fires('a', 0.5) in (True, False)
    f1, f2 = IndependentFaults(1, 'exchange'), IndependentFaults(1, 'telegram')
    assert [f1.fires('m', 0.5) for _ in range(64)] != [f2.fires('m', 0.5) for _ in range(64)]


def test_rate_is_respected_and_zero_never_fires():
    f = IndependentFaults(7, 'x')
    hits = sum(f.fires('m', 0.1) for _ in range(20000))
    assert 1700 < hits < 2300
    z = IndependentFaults(7, 'x')
    assert not any(z.fires('m', 0.0) for _ in range(1000))
    one = IndependentFaults(7, 'x')
    assert all(one.fires('m', 1.0) for _ in range(100))
