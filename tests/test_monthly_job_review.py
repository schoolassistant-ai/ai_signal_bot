"""T1.5 review fixes (no-lookahead review of 7099146): Retry-After cool-down, per-coin skips, the environment guard on the module entry point, the live-function xs parity,
empty half-years, the reference anchor, the walk-forward purge check, the unlabelled-tail signal rate, ETag check, named model columns."""
import json
import os

import numpy as np
import pytest

import futures_data as FD
import monthly_job as M
import s3sigv4
import spot_data as SD
import train_futures as T
from test_monthly_job import (COINS, FakeS3, _ok_block, cfg_for, loader_for, make_raw, small_leaves, world)  # noqa: F401  (fixtures + helpers of the main suite)


def _said():
    out = []
    return out, out.append


def test_a_418_with_retry_after_blocks_the_next_run_for_that_long(world, tmp_path):
    def banned(*a, **k):
        raise SD.RateLimited('HTTP 418 from the spot REST API, Retry-After 7200s: stopping the run (no retry)', status=418, retry_after=7200)
    said, notify = _said()
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), publish=True)
    import time
    t0 = time.time()
    assert M.run_monthly(cfg, loader=banned, s3=FakeS3(), notify=notify, log=lambda *a: None)['status'] == 'failed'
    st = json.load(open(os.path.join(cfg['workdir'], 'state.json')))
    assert st['rate_limited_until'] >= t0 + 7200 and 'no new attempt before' in said[-1]
    # a 418 without Retry-After: a day; an absurd value is capped at a week; the archive host's 429 (futures_data.RateLimited) is handled the same way
    for exc, lo, hi in ((SD.RateLimited('x', status=418), 86400, 86400 + 60), (SD.RateLimited('x', status=429, retry_after=10 ** 9), 7 * 86400, 7 * 86400 + 60), (FD.RateLimited('HTTP 429'), 3600, 3660)):
        def raiser(*a, _e=exc, **k):
            raise _e
        c2 = cfg_for(tmp_path / f'r{lo}', champion_dir=str(world['cdir']))
        t1 = time.time()
        M.run_monthly(c2, loader=raiser, s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
        wait = json.load(open(os.path.join(c2['workdir'], 'state.json')))['rate_limited_until'] - t1
        assert lo <= wait <= hi


def test_retry_after_is_parsed_from_the_response_header():
    class R:
        status_code, headers = 418, {'Retry-After': '5400'}

    class S:
        def get(self, *a, **k):
            return R()
    with pytest.raises(SD.RateLimited) as ei:
        SD.rest_tail('X', 0, 3_600_000, SD.RestBudget(), session=S())
    assert ei.value.retry_after == 5400 and ei.value.status == 418


def test_a_coin_with_a_gap_or_too_few_bars_is_skipped_visibly_btc_is_not_optional_and_too_many_skips_stop_the_job(world, tmp_path):
    raw = world['raw']
    holey = np.delete(raw['XRPUSDT'].copy(), np.arange(1000, 1200), axis=0)                  # 200 missing hours = 2.4 % of ~8.4k bars
    base = loader_for(raw)
    extra = [f'X{i}USDT' for i in range(60)]                                                  # a 66-coin list: two skips stay under 5 %

    def loader(s, cache, start, end, budget):
        if s == 'ETHUSDT':
            raise SD.DataGap('ETHUSDT: 9.0 days missing from the archive (more than 3)')
        if s == 'XRPUSDT':
            return holey
        return base('SOLUSDT' if s in extra else s, cache, start, end, budget)
    cfg = cfg_for(tmp_path)
    log = []
    raw_, grid0, skipped = M.fetch_all(cfg, COINS + extra, loader, SD.RestBudget(), log.append)
    assert set(skipped) == {'ETHUSDT', 'XRPUSDT'} and 'data gap' in skipped['ETHUSDT'] and 'missing' in skipped['XRPUSDT'] and 'ETHUSDT' not in raw_ and len(raw_) == 64
    assert any('skip XRPUSDT' in l for l in log)                                                # visible in the log (and in the provenance)
    with pytest.raises(M.JobError, match='coins skipped'):
        M.fetch_all(cfg, COINS, loader, SD.RestBudget(), log.append)                            # 2 of 6 = 33 % > 5 %: the population would no longer be the live one

    def no_btc(s, *a):
        if s == 'BTCUSDT':
            raise SD.DataGap('gap')
        return base(s, *a)
    with pytest.raises(M.JobError, match='BTCUSDT'):
        M.fetch_all(cfg, COINS, no_btc, SD.RestBudget(), log.append)
    assert SD.missing_share(raw['BTCUSDT']) == 0.0 and 0.02 < SD.missing_share(holey) < 0.03


def test_the_module_entry_point_runs_the_same_environment_guard_as_the_trainer(monkeypatch, tmp_path):
    monkeypatch.setenv('JOB_ENABLED', 'true')
    monkeypatch.setenv('TELEGRAM_BOT_' + 'TOKEN', 'x')
    with pytest.raises(SystemExit, match='refusing to start'):
        M.main(str(tmp_path))


def test_gate_b_checks_the_live_cross_sectional_function_and_reports_the_2500_bar_window(world):
    gb = M.gate_b(world['D'], world['xs_in'], world['xs'], world['feats'], 20 * 24, world['raw'])
    assert gb['ok'] and gb['xs_vs_reference_mismatches'] == 0 and gb['xs_coins_checked'] >= 3
    w = gb['windowed_2500_report_only']
    assert 'max_rel_diff' in w and 'features_over_1e-3' in w                                # reported, never a gate


def test_gate_c_checks_the_walk_forward_purge_of_every_fold(world, monkeypatch):
    D = world['D']
    end = int(D['tms'].max())
    idx = M.fit_window_idx(D, end, 0.9)
    folds = [(int(D['hidx'].min()) + 24 * 120, int(D['hidx'].min()) + 24 * 180), (int(D['hidx'].min()) + 24 * 180, int(D['hidx'].min()) + 24 * 240)]
    g = M.gate_c(D, idx, end, folds, 0)
    assert g['ok'] and g['wf_purge_ok'] and g['folds_checked'] == 2 and g['min_hours_train_end_to_test_start'] > 48
    monkeypatch.setattr(T, 'purged_train_mask', lambda h, lo, hi: np.ones(len(h), bool))        # a poisoned mask: train rows right up to the test start
    bad = M.gate_c(D, idx, end, folds, 0)
    assert not bad['ok'] and not bad['wf_purge_ok']


def test_gate_d_scores_the_newest_unlabelled_bars_out_of_sample(world):
    D = world['D']
    assert len(D['Xt']) > 0 and D['Xt'].shape[1] == 65 and len(D['Xt']) == len(D['Vt'])
    assert D['Xt'].shape[0] <= len(COINS) * M.TAIL_HOURS
    gd = M.gate_d(dict(D, Vt=np.full(len(D['Vt']), 1e9, np.float32)), world['fit'], M.load_champion(str(world['cdir'])), int(D['tms'].max()))
    assert 'newest' in gd['signal_rate_source'] and gd['rows_tail'] == len(D['Xt'])
    gd2 = M.gate_d(dict(D, Vt=np.zeros(len(D['Vt']), np.float32)), world['fit'], None, int(D['tms'].max()))              # too few tail rows over the tier: the 30-day fallback
    assert 'in sample' in gd2['signal_rate_source']


def test_an_empty_half_year_is_not_positive_and_the_reference_is_an_anchor(world, tmp_path, monkeypatch):
    def summ(halves):
        return {'mean_R': 0.1, 'max_dd_mtm_pct': -10.0, 'by_half': {f'20{24 + i // 2}H{i % 2 + 1}': ({'n': 5, 'mean_R': m} if m is not None else {'n': 0, 'mean_R': None}) for i, m in enumerate(halves)}}
    ok = {'a': {'ok': True}}
    r = M.recipe_ok(summ([0.1, None, 0.2, 0.1]), ok, {'max_dd_mtm_pct': -10.0})                    # 4 expected half-years, one empty -> 3 positive, need 3 (all but one)
    assert r['criteria']['half_years_positive'] == {'n_pos': 3, 'n_total': 4, 'need': 3, 'ok': True}
    assert M.recipe_ok(summ([0.1, None, None, 0.1]), ok, None)['verdict'] == 'fail'                 # two empty halves of four: only 2 of the needed 3
    # anchor: the first published run's numbers stay the reference of every later run
    monkeypatch.setattr(M, 'recipe_ok', _ok_block)
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), publish=True)
    M.run_monthly(cfg, loader=loader_for(world['raw']), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
    st1 = json.load(open(os.path.join(cfg['workdir'], 'state.json')))
    st1['last_published']['max_dd_mtm_pct'] = -99.0                                                  # the "last published" moves, the anchor must not
    json.dump(st1, open(os.path.join(cfg['workdir'], 'state.json'), 'w'))
    seen = {}
    monkeypatch.setattr(M, 'recipe_ok', lambda summary, gates, reference: seen.setdefault('ref', reference) and _ok_block())
    M.run_monthly(cfg, loader=loader_for(world['raw']), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
    assert seen['ref']['source'].startswith('first published run') and seen['ref']['max_dd_mtm_pct'] == st1['reference']['max_dd_mtm_pct'] != -99.0
    cfg['ref_mtm_dd_pct'] = -7.5                                                                       # Ahmed's explicit override (RECIPE_REF_MTM_DD_PCT)
    seen.clear()
    M.run_monthly(cfg, loader=loader_for(world['raw']), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
    assert seen['ref'] == {'max_dd_mtm_pct': -7.5, 'source': 'RECIPE_REF_MTM_DD_PCT'}


def test_gate_a_compares_the_coin_population_with_the_champions(world):
    champ = M.load_champion(str(world['cdir']))
    g = M.gate_a(world['D'], dict(champ, meta=dict(champ['meta'], coins=len(world['D']['coins']))))
    assert g['ok'] and g['coins_ok']
    g2 = M.gate_a(world['D'], dict(champ, meta=dict(champ['meta'], coins=len(world['D']['coins']) + 10)))
    assert not g2['ok'] and not g2['coins_ok']


def test_the_models_carry_named_columns_and_a_state_write_failure_after_the_commit_is_reported(world, tmp_path, monkeypatch):
    names = world['fit']['L'][0].feature_name()
    assert names == world['feats'] and len(names) == 65
    monkeypatch.setattr(M, 'recipe_ok', _ok_block)
    real = M._atomic

    def flaky(path, data):
        if path.endswith('state.json'):
            raise OSError('disk full')
        return real(path, data)
    monkeypatch.setattr(M, '_atomic', flaky)
    said = []
    s3 = FakeS3()
    r = M.run_monthly(cfg_for(tmp_path, champion_dir=str(world['cdir']), publish=True), loader=loader_for(world['raw']), s3=s3, notify=said.append, log=lambda *a: None)
    assert r['status'] == 'published' and r['warning'] == 'state not saved' and s3.puts[-1][0] == 'spot/latest.json' and 'state.json could not be written' in said[-1]


def test_the_s3_client_checks_the_etag_of_a_put():
    import hashlib

    class Resp:
        def __init__(self, etag):
            self.status_code, self.content, self.headers = 200, b'', {'ETag': etag} if etag is not None else {}

    class Sess:
        def __init__(self, etag):
            self.etag = etag

        def request(self, *a, **k):
            return Resp(self.etag)
    c = lambda etag: s3sigv4.S3Client('https://e.example', 'b', 'AK', 'SK', session=Sess(etag), clock=lambda: 1)       # noqa: E731
    assert c('"' + hashlib.md5(b'abc').hexdigest() + '"').put('k', b'abc')
    assert c(None).put('k', b'abc') and c('"abcdef-3"').put('k', b'abc')                         # no ETag / a multipart-style ETag: nothing to compare
    with pytest.raises(s3sigv4.S3Error, match='ETag mismatch'):
        c('"' + hashlib.md5(b'other').hexdigest() + '"').put('k', b'abc')
