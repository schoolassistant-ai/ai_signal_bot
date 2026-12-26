"""A76: /promote check 7 for a REFIT package (flag PROMOTE_REFIT_EVIDENCE, default off). The producer (monthly_job.evidence_block) writes the top-level fields from the refit's own
recipe_ok; the consumer (promotion._wf_check) judges a refit on them and fails CLOSED on anything missing. A variant / unknown kind keeps the strict path. No network."""
import copy
import math

import pytest

import config
import monthly_job as M
import promotion as P


def summ(n_half=5, mean=0.1, dd=-10.0):
    return {'n': 120, 'mean_R': mean, 'max_dd_mtm_pct': dd, 'by_half': {f'20{24 + i // 2}H{i % 2 + 1}': {'n': 5, 'mean_R': mean} for i in range(n_half)}}


GATES = {'a_recipe_control': {'ok': True}, 'b_feature_parity': {'ok': True}, 'c_no_lookahead': {'ok': True}, 'd_sanity': {'ok': True, 'hard_ok': True, 'sanity_warn': False}}


def block(reference=None, **kw):
    s = summ(**kw)
    return M.evidence_block(s, GATES, M.recipe_ok(s, GATES, reference), {})


REF = {'max_dd_mtm_pct': -10.0, 'source': 'x'}


def test_the_flag_is_off_by_default_and_listed():
    assert config.PROMOTE_REFIT_EVIDENCE is False and 'PROMOTE_REFIT_EVIDENCE' in config.FEATURE_FLAGS and config.MODEL_PROMOTION is False


def test_the_producer_copies_the_refits_own_recipe_ok_and_invents_no_difference():
    b = block(REF)
    assert b['verdict'] == 'pass' and b['half_years_pass'] == 5 and b['half_years_total'] == 5 and b['dd_not_worse'] is True
    assert 'diff_R' not in b and 'diff_se' not in b and b['evidence_kind'] == 'refit' and b['recipe_ok']['verdict'] == 'pass' and b['superiority']['verdict'] == 'n/a'
    assert block(None)['dd_not_worse'] is None                                              # first run: no reference -> not passing
    worse = block(dict(REF, max_dd_mtm_pct=-5.0))                                          # the drawdown criterion fails -> recipe fails -> false
    assert worse['dd_not_worse'] is False and worse['verdict'] == 'fail'
    f = block(REF, mean=-0.1)
    assert f['verdict'] == 'fail' and f['half_years_pass'] == 0


def test_the_producer_keeps_every_old_key():
    old = {'schema', 'embargo_hours', 'purged', 'evidence_kind', 'policy', 'tier_usd', 'summary', 'recipe_ok', 'sanity_warn', 'sanity', 'superiority', 'gates', 'provenance'}
    assert old <= set(block(REF))


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(config, 'PROMOTE_REFIT_EVIDENCE', True)


def test_a_good_refit_passes_with_the_flag_on_and_fails_with_it_off(monkeypatch):
    b = block(REF)
    monkeypatch.setattr(config, 'PROMOTE_REFIT_EVIDENCE', False)
    assert P._wf_check(b)[0] is False                                                      # today's behaviour: no diff_R -> incomplete
    monkeypatch.setattr(config, 'PROMOTE_REFIT_EVIDENCE', True)
    ok, text = P._wf_check(b)
    assert ok is True and '5/5' in text


def _bad(b, **kw):
    out = copy.deepcopy(b)
    for k, v in kw.items():
        if v == 'DEL':
            out.pop(k, None)
        else:
            out[k] = v
    return out


@pytest.mark.parametrize('kw', [
    dict(verdict='fail'), dict(verdict=None), dict(verdict='DEL'),
    dict(dd_not_worse=None), dict(dd_not_worse=False), dict(dd_not_worse='DEL'), dict(dd_not_worse=1), dict(dd_not_worse='true'),
    dict(half_years_pass=3), dict(half_years_pass='DEL'), dict(half_years_pass=None), dict(half_years_pass=float('nan')), dict(half_years_pass=True), dict(half_years_pass='4'),
    dict(half_years_total=4), dict(half_years_total='DEL'), dict(half_years_total=float('nan')), dict(half_years_total=None),
    dict(half_years_pass=6, half_years_total=5),
    dict(recipe_ok='DEL'), dict(recipe_ok='pass'), dict(recipe_ok={'verdict': 'fail'}), dict(recipe_ok={}),
    dict(half_years_pass=4),                                                                   # disagrees with recipe_ok.criteria (5 of 5)
    dict(summary='DEL'), dict(summary={}), dict(summary={'n': 0}), dict(summary={'n': float('nan')}), dict(summary={'n': None}), dict(summary={'n': True}),
    dict(evidence_kind='DEL'), dict(evidence_kind='variant'), dict(evidence_kind='something'),
])
def test_refit_evidence_fails_closed_on_anything_missing_or_wrong(on, kw):
    b = block(REF)
    assert P._wf_check(b)[0] is True
    assert P._wf_check(_bad(b, **kw))[0] is False


def test_a_refit_block_from_before_this_change_stays_blocked(on):
    old = {k: v for k, v in block(REF).items() if k not in ('verdict', 'half_years_pass', 'half_years_total', 'dd_not_worse')}
    assert P._wf_check(old)[0] is False
    assert P._wf_check(None)[0] is False and P._wf_check({})[0] is False and P._wf_check('x')[0] is False


def test_a_variant_or_unknown_kind_keeps_the_strict_path(on):
    strict = dict(embargo_hours=48, purged=True, verdict='pass', diff_R=0.03, diff_se=0.012, half_years_pass=4, half_years_total=5, dd_not_worse=True)
    assert P._wf_check(strict)[0] is True and P._wf_check(dict(strict, evidence_kind='variant'))[0] is True
    assert P._wf_check(dict(strict, evidence_kind='variant', diff_R=0.019))[0] is False
    assert P._wf_check(dict(strict, evidence_kind='variant', diff_se='DEL'))[0] is False
    refit_like_without_diff = {k: v for k, v in strict.items() if k not in ('diff_R', 'diff_se')}
    assert P._wf_check(dict(refit_like_without_diff, evidence_kind='variant'))[0] is False      # the relaxed rule is for refits only


def test_with_the_flag_off_a_refit_block_with_a_diff_is_judged_exactly_as_before(monkeypatch):
    monkeypatch.setattr(config, 'PROMOTE_REFIT_EVIDENCE', False)
    strict = dict(verdict='pass', diff_R=0.03, diff_se=0.012, half_years_pass=4, half_years_total=5, dd_not_worse=True, evidence_kind='refit')
    assert P._wf_check(strict)[0] is True and P._wf_check(dict(strict, diff_R=0.0))[0] is False
    assert math.isnan(float('nan'))                                                         # (keeps math imported for the NaN cases above)
