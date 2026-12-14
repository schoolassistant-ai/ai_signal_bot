"""MONTHLY_SEEDVARIANTS (seedvariants.py): seed variants of the champion recipe as shadow-only packages. Synthetic data, no network, nothing uploaded."""
import json
import os

import numpy as np
import pandas as pd
import pytest

import monthly_job as M
import seedvariants as SV
import spot_pack as SP
import train_futures as T
from test_monthly_job import (cfg_for, FakeS3, loader_for, small_leaves, world, END_MS, HOUR_MS)  # noqa: F401


class FakeBooster:
    def __init__(self, tag):
        self.tag = tag

    def model_to_string(self):
        return f'tree\nversion=v4\n{self.tag}\n'


def _fit(tag, thr_l=0.2, thr_s=0.3):
    return {'L': (FakeBooster(tag + 'L'), thr_l), 'S': (FakeBooster(tag + 'S'), thr_s)}


META = {'features': ['a', 'b'], 'feature_set': 'xs1-ref', 'trained_at': '2026-10-30 17:00:00', 'train_rows': 1000, 'thr_L': 0.1, 'thr_S': 0.1, 'coins': 64}
ANCHOR = {'trained_at': '2026-10-30 17:00:00', 'thr_L': 0.1768, 'thr_S': 0.2402, 'model_L_sha256': 'x'}


def test_default_off_and_the_switch_is_read_from_the_environment():
    assert M.make_cfg(env={})['seedvariants'] is False
    assert M.make_cfg(env={'MONTHLY_SEEDVARIANTS': 'true'})['seedvariants'] is True
    assert 'seedvariants' in M.BRAIN_STUDY_FLAGS                                    # the brain's auto month switches it off


def test_fit_models_changes_only_the_seed_and_the_default_is_the_recipe(monkeypatch):
    import lightgbm as lgb
    seen = []

    class Boo:
        def predict(self, X):
            return np.zeros(len(X))
    monkeypatch.setattr(lgb, 'train', lambda params, ds, rounds: (seen.append((dict(params), rounds)), Boo())[1])
    D = {'X': np.zeros((10, 2), np.float32), 'RL': np.zeros(10, np.float32), 'RS': np.zeros(10, np.float32)}
    M.fit_models(D, np.arange(10), ['a', 'b'], 2)
    M.fit_models(D, np.arange(10), ['a', 'b'], 2, seed=11)
    base, var = seen[0][0], seen[2][0]
    assert base['seed'] == 7 == T.PARAMS['seed'] and var['seed'] == 11
    assert {k: v for k, v in base.items() if k != 'seed'} == {k: v for k, v in var.items() if k != 'seed'} and seen[0][1] == seen[2][1] == T.ROUNDS


def test_a_variant_package_verifies_says_shadow_only_and_has_its_own_thresholds():
    b = SV.make_blobs(_fit('s11', 0.21, 0.31), 11, META, 1234, ANCHOR, 'note')
    it = SV.build_variant_package(b, 11, META['trained_at'], {'x': 1})
    pkg = SP.verify_package(it['package'], expect_sha256=it['sha256'])
    assert it['version'].startswith('spot-20261030-xs1-ref-s11-') and SP.check_version(it['version'])
    assert pkg['meta']['thr_L'] == 0.21 and pkg['meta']['thr_S'] == 0.31 and pkg['meta']['seed'] == 11 and pkg['meta']['train_rows'] == 1234
    assert pkg['meta']['trained_at'] == '2026-10-30 17:00:00' and pkg['meta']['features'] == ['a', 'b'] and pkg['meta']['shadow_only'] is True
    assert pkg['wf']['purged'] is True and pkg['wf']['embargo_hours'] >= 48 and pkg['wf']['shadow_only'] is True
    assert pkg['manifest']['evidence']['shadow_only'] is True and b'purge>=48h' in b['wf_report.txt']
    other = SV.build_variant_package(SV.make_blobs(_fit('s13'), 13, META, 1234, ANCHOR, 'note'), 13, META['trained_at'], {})
    assert other['version'] != it['version'] and '-s13-' in other['version']


def test_agreement_counts_c1_all_three_and_c2_mean_per_side():
    p = [{'L': [0.3, 0.3, 0.3, 0.1], 'S': [0, 0, 0, 0]}, {'L': [0.3, 0.1, 0.9, 0.3], 'S': [0, 0, 0, 0]}, {'L': [0.3, 0.3, 0.1, 0.3], 'S': [0, 0, 0, 0]}]
    t = [{'L': 0.2, 'S': 1}] * 3
    a = SV.agreement(p, t)['L']
    assert 'c1_only' not in a and a['champion'] == 3 and a['c1'] == 1                                     # row 0 only: all three above their own threshold
    assert a['c2'] == 3 and a['c2_only'] == 1                                      # means 0.3, 0.233, 0.433 >= 0.2 and row 3 (mean 0.233) the committee has but the champion does not
    assert SV.agreement(p, t)['S']['champion'] == 0 and SV.agreement(p, t)['S']['c1_share'] is None


def test_grid_years_lands_on_the_champions_own_data_start():
    cfg = dict(years=0.5, warmup_days=90)                                          # the configured years do not matter: the recipe's 3 years (MJ.YEARS) are used
    anchor = 1_793_318_400_000
    for end in (anchor + 45 * 86400_000, anchor + 44 * 86400_000 + 5 * HOUR_MS, anchor + 61 * 86400_000):
        y, target = SV.grid_years(cfg, anchor, end)
        assert int(end - (y * 365 + cfg['warmup_days']) * 86400_000) // HOUR_MS * HOUR_MS == target


def test_the_monthly_hook_never_reaches_the_publish(tmp_path):
    said, logged = [], []

    def boom(*a, **k):
        raise RuntimeError('x' * 500)
    import seedvariants
    orig = seedvariants.fit_variants
    seedvariants.fit_variants = boom
    try:
        r = SV.ship_for_refit_safe(None, None, None, META, None, {'threads': 2, 'workdir': str(tmp_path)}, said.append, log=logged.append, version='v')
    finally:
        seedvariants.fit_variants = orig
    assert r == [] and 'unaffected' in said[0] and len(said[0]) < 400


def test_the_standalone_job_ships_two_verified_packages_and_never_uploads(world, tmp_path, monkeypatch):
    said, sent = [], []
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), report_only=True, seedvariants=True)
    cfg['years'], cfg['warmup_days'] = 0.9, 20
    r = SV.standalone(cfg, notify=said.append, log=lambda *a: None, loader=loader_for(world['raw']), send=lambda p, c: sent.append((p, c)))
    assert r['status'] == 'shipped', r
    assert len(sent) == 2 and all(os.path.isfile(p) for p, _ in sent) and all('SHADOW ONLY' in c and 'do NOT promote' in c for _, c in sent)
    for it in r['items']:
        pkg = SP.verify_package(open(it['path'], 'rb').read(), expect_sha256=it['sha256256'] if 'sha256256' in it else it['sha256'])
        assert pkg['meta']['seed'] in (11, 13) and pkg['meta']['trained_at'] == world['meta']['trained_at'] and pkg['meta']['features'] == world['meta']['features']
        assert pkg['meta']['thr_L'] != world['meta']['thr_L'] or pkg['meta']['thr_S'] != world['meta']['thr_S']       # a different seed: its own thresholds
    assert 'SEED VARIANTS' in r['report'] and 'out of sample' in r['report'].lower() and 'untouched' in r['report'] and 'recipe control' in r['report']
    assert not os.path.exists(os.path.join(str(tmp_path), 'state.json')) and 'latest' not in ' '.join(os.listdir(str(tmp_path)))
    assert 'FAILED' not in said[-1]


def test_a_failed_recipe_control_ships_nothing(world, tmp_path):
    bad = tmp_path / 'badchamp'
    bad.mkdir()
    for n in ('model_L.txt', 'model_S.txt'):
        (bad / n).write_bytes((world['cdir'] / n).read_bytes())
    m = dict(world['meta'], thr_L=world['meta']['thr_L'] * 1.5)
    (bad / 'meta.json').write_text(json.dumps(m))
    sent, said = [], []
    cfg = cfg_for(tmp_path, champion_dir=str(bad), report_only=True, seedvariants=True)
    r = SV.standalone(cfg, notify=said.append, log=lambda *a: None, loader=loader_for(world['raw']), send=lambda p, c: sent.append(p))
    assert r['status'] == 'stopped' and not sent and 'Nothing shipped' in said[-1]
    assert not os.path.exists(os.path.join(str(tmp_path), 'seedvariants'))


def test_the_monthly_run_ships_variants_after_the_publish_and_a_failure_changes_nothing(world, tmp_path, monkeypatch):
    from test_monthly_job import _ok_block
    monkeypatch.setattr(M, 'recipe_ok', _ok_block)
    calls = []
    import seedvariants
    monkeypatch.setattr(seedvariants, 'default_send', lambda: (lambda p, c: calls.append(c)))
    s3, said = FakeS3(), []
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), publish=True, seedvariants=True)
    r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=s3, notify=said.append, log=lambda *a: None)
    assert r['status'] == 'published' and calls == [] and callable(r['ship_variants'])          # nothing yet: main() runs it after the marker / send / ping
    r['ship_variants']()
    assert len(calls) == 2 and any('generation 2' in s for s in said)
    assert [k for k, _ in s3.puts][-1] == 'spot/latest.json' and len(s3.puts) == 3                  # package, manifest, latest: the variants are NOT in the bucket
    monkeypatch.setattr(seedvariants, 'fit_variants', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('boom')))
    s3b, said2 = FakeS3(), []
    r2 = M.run_monthly(dict(cfg, workdir=str(tmp_path / 'b')), loader=loader_for(world['raw']), s3=s3b, notify=said2.append, log=lambda *a: None)
    assert r2['status'] == 'published' and r2['ship_variants']() == [] and any('unaffected' in s for s in said2)
    off = cfg_for(tmp_path / 'c', champion_dir=str(world['cdir']), publish=True)
    calls.clear()
    monkeypatch.undo()
    monkeypatch.setattr(M, 'recipe_ok', _ok_block)
    M.run_monthly(off, loader=loader_for(world['raw']), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
    assert calls == [] and M.run_monthly(off, loader=loader_for(world['raw']), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)['ship_variants'] is None      # default off: no variant work at all
