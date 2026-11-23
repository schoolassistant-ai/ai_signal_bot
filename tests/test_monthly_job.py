"""T1.5 monthly job (trainer side): the pipeline on a small synthetic spot world (random-walk coins, ~0.9 y), the four gates, recipe_ok, the all-or-nothing publication order,
every failure path (rate limit, memory guard, worse retrain, no champion), the job mode and the bot-service refusal. No network, no real keys."""
import json
import os

import numpy as np
import pandas as pd
import pytest

import features as F
import monthly_job as M
import s3sigv4
import spot_data as SD
import spot_pack as SP
import train_futures as T

HOUR_MS = 3_600_000
COINS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'XRPUSDT', 'ADAUSDT', 'DOGEUSDT']
END_MS = (1_780_000_000_000 // (24 * HOUR_MS)) * 24 * HOUR_MS


def make_raw(years=0.9, warmup=20, seed=3):
    n = int((years * 365 + warmup) * 24)
    t0 = END_MS - n * HOUR_MS
    out = {}
    for j, s in enumerate(COINS):
        rng = np.random.default_rng(seed + j)
        c = 100 * np.exp(np.cumsum(rng.normal(0, 0.006, n)))
        o = np.r_[c[0], c[:-1]]
        h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.002, n)))
        l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.002, n)))
        base = rng.uniform(900, 1100, n)
        out[s] = np.column_stack([t0 + np.arange(n) * HOUR_MS, o, h, l, c, base, base * c * 2.0]).astype(np.float64)   # quote volume ~ 2e5/h -> vol24 ~ 5M
    return out


def cfg_for(tmp, **kw):
    c = dict(workdir=str(tmp), years=0.9, warmup_days=20, wf_min_train_days=120, wf_test_days=60, threads=2, max_rss_mb=0, end_ms=END_MS, publish=False,
             champion_dir=str(tmp / 'no_champion'), coins=COINS)
    c.update(kw)
    return c


@pytest.fixture(scope='module', autouse=True)
def small_leaves():
    """The recipe's min_data_in_leaf=5000 needs real data; the synthetic world has ~15k fit rows, so only this leaf size is lowered for the tests (the production value is untouched)."""
    old = T.PARAMS
    T.PARAMS = dict(old, min_data_in_leaf=50)
    yield
    T.PARAMS = old


@pytest.fixture(scope='module')
def world(tmp_path_factory, small_leaves):
    import config
    root = tmp_path_factory.mktemp('monthly')
    raw = make_raw()
    bundled = json.load(open(os.path.join(config.BUNDLED_MODEL_DIR, 'meta.json')))
    feats = M.base_features(bundled['features']) + list(F.XS_FEATURES)
    grid0 = int(END_MS - (0.9 * 365 + 20) * 24 * HOUR_MS) // HOUR_MS * HOUR_MS
    D, xs_in, xs = M.build_dataset(raw, feats, grid0)
    D['feats'] = feats
    # a CHAMPION built with the job's own recipe on an earlier cut (what research/champion/xs1-ref would hold)
    end_c = int(D['tms'].max()) - 12 * 24 * HOUR_MS
    idx = M.fit_window_idx(D, end_c, 0.9, upto_ms=end_c)
    fit = M.fit_models(D, idx, feats, M.GATE_THREADS)
    cdir = root / 'champion'
    cdir.mkdir()
    for s in 'LS':
        (cdir / f'model_{s}.txt').write_bytes(fit[s][0].model_to_string().encode())          # bytes: LightGBM text models are line-ending sensitive
    meta = dict(bundled, trained_at=str(pd.Timestamp(end_c, unit='ms')), train_rows=int(len(idx)), features=feats, feature_set='xs1-ref', thr_L=fit['L'][1], thr_S=fit['S'][1])
    (cdir / 'meta.json').write_text(json.dumps(meta))
    return dict(raw=raw, D=D, xs_in=xs_in, xs=xs, feats=feats, grid0=grid0, cdir=cdir, fit=fit, meta=meta, root=root)


def loader_for(raw):
    return lambda s, cache, start, end, budget: raw[s][(raw[s][:, 0] >= start) & (raw[s][:, 0] + HOUR_MS <= end)]


class FakeS3:
    def __init__(self, fail_on=None):
        self.puts, self.fail_on = [], fail_on

    def put(self, key, data):
        if self.fail_on and self.fail_on in key:
            raise s3sigv4.S3Error(f'PUT {key}: HTTP 500')
        self.puts.append((key, data))
        return SP.sha(data)


# ------------------------------------------------------------------------------------------------ pure pieces
def test_the_fit_window_is_trains_py_window_stride_3_over_the_coin_ordered_rows():
    tms = np.arange(0, 400) * HOUR_MS
    D = {'tms': tms}
    end = int(tms[-1])
    idx = M.fit_window_idx(D, end, years=1.0)
    assert np.all(np.diff(idx) == 3) and tms[idx].max() < end - 48 * HOUR_MS and idx[0] == 0
    cut = M.fit_window_idx(D, end, years=1.0, upto_ms=int(tms[200]))
    assert tms[cut].max() <= tms[200]


def test_the_dataset_has_the_live_feature_layout_and_no_future_in_the_cross_section(world):
    D = world['D']
    assert D['X'].shape[1] == 65 and D['X'].dtype == np.float32 and len(D['coins']) == len(COINS)
    assert np.all(np.diff(D['hidx'][D['cid'] == 0]) >= 1) and D['V'].dtype == np.float32
    assert np.isfinite(D['RL']).all() and np.isfinite(D['RS']).all()                         # rows without labels were dropped, as train.py does


def test_recipe_ok_each_criterion_decides():
    def summ(mean=0.1, dd=-10.0, halves=((0.1, 5), (0.2, 5), (0.1, 5), (-0.1, 5), (0.3, 5))):
        return {'mean_R': mean, 'max_dd_mtm_pct': dd, 'by_half': {f'20{24 + i // 2}H{i % 2 + 1}': {'n': n, 'mean_R': m} for i, (m, n) in enumerate(halves)}}
    ok = {'a': {'ok': True}, 'b': {'ok': True}}
    ref = {'max_dd_mtm_pct': -10.0}
    assert M.recipe_ok(summ(), ok, ref)['verdict'] == 'pass'
    assert M.recipe_ok(summ(), ok, None)['first_run'] is True and M.recipe_ok(summ(), ok, None)['criteria']['mtm_maxdd_vs_reference'] is None
    assert M.recipe_ok(summ(), {'a': {'ok': True}, 'b': {'ok': False}}, ref)['verdict'] == 'fail'            # a gate failed
    assert M.recipe_ok(summ(mean=-0.01), ok, ref)['verdict'] == 'fail'                                       # mean R not positive
    assert M.recipe_ok(summ(dd=-11.5), ok, ref)['verdict'] == 'fail'                                         # MTM maxDD worse than reference + 1 pt
    assert M.recipe_ok(summ(dd=-10.9), ok, ref)['verdict'] == 'pass'
    assert M.recipe_ok(summ(halves=((0.1, 5), (-0.1, 5), (0.1, 5), (-0.2, 5), (0.3, 5))), ok, ref)['verdict'] == 'fail'     # only 3 of 5 half-years positive
    assert M.recipe_ok(summ(halves=((0.1, 5), (0.1, 5), (-0.1, 5))), ok, ref)['criteria']['half_years_positive']['need'] == 2     # fewer than 5: all but one


def test_the_evidence_block_has_the_agreed_fields(world):
    b = M.evidence_block({'mean_R': 0.1}, {}, M.recipe_ok({'mean_R': 0.1, 'max_dd_mtm_pct': -5, 'by_half': {}}, {}, None), {'code_commit': 'x'})
    assert b['embargo_hours'] == 48 and b['purged'] is True and b['evidence_kind'] == 'refit'
    assert b['superiority']['verdict'] == 'n/a' and set(b['recipe_ok']) == {'verdict', 'criteria', 'reference', 'first_run'} and b['provenance']['code_commit'] == 'x'


# ------------------------------------------------------------------------------------------------ the gates
def test_gate_a_passes_on_the_champions_own_window_pins_the_threads_and_catches_a_different_model(world):
    champ = M.load_champion(str(world['cdir']))
    g = M.gate_a(world['D'], champ)
    assert g['ok'] and g['threads'] == 2 and g['rows_diff'] == 0 and max(g['thr_diff'].values()) < 1e-9 and min(g['rank_corr'].values()) > 0.999
    bad = dict(champ, meta=dict(champ['meta'], thr_L=champ['meta']['thr_L'] * 1.1))
    assert not M.gate_a(world['D'], bad)['ok']                                                # thresholds differ by 10 %
    bad2 = dict(champ, meta=dict(champ['meta'], train_rows=champ['meta']['train_rows'] + 5000))
    assert not M.gate_a(world['D'], bad2)['ok']                                               # the row count differs
    other = dict(world['D'], feats=world['D']['feats'][:-1])
    assert not M.gate_a(other, champ)['ok']                                                   # a different feature list


def test_gates_b_c_d(world):
    D = world['D']
    gb = M.gate_b(D, world['xs_in'], world['xs'], world['feats'], 20 * 24)
    assert gb['ok'], gb
    assert gb['xs_coins_checked'] >= 3 and gb['xs_mismatches'] == 0 and not gb['has_inf']
    end = int(D['tms'].max())
    idx = M.fit_window_idx(D, end, 0.9)
    assert M.gate_c(D, idx, end)['ok'] and not M.gate_c(D, np.array([len(D['tms']) - 1]), end)['ok']      # a training row inside the last 48 h = lookahead
    champ = M.load_champion(str(world['cdir']))
    gd = M.gate_d(D, world['fit'], champ, end)
    assert 'signal_rate' in gd and gd['rank_corr_champion']['L'] > 0.8
    broken = dict(world['fit'])
    broken['L'] = (world['fit']['L'][0], float('nan'))
    assert not M.gate_d(D, broken, champ, end)['ok']                                          # non-finite threshold


def test_a_corrupt_champion_model_is_caught_in_a_child_process_not_by_aborting_the_job(world, tmp_path):
    d = tmp_path / 'c'
    d.mkdir()
    (d / 'meta.json').write_text(json.dumps(world['meta']))
    for s in 'LS':
        (d / f'model_{s}.txt').write_bytes(world['fit'][s][0].model_to_string().encode().replace(bytes([10]), bytes([13, 10])))        # CRLF-damaged: LightGBM aborts the whole process on it
    assert M.load_champion(str(d)) is None


def test_load_champion_refuses_a_missing_or_foreign_artifact(world, tmp_path):
    assert M.load_champion(str(tmp_path)) is None
    d = tmp_path / 'c'
    d.mkdir()
    (d / 'meta.json').write_text(json.dumps({'feature_set': 'fut1', 'features': ['a'], 'trained_at': '2026-01-01'}))
    assert M.load_champion(str(d)) is None


# ------------------------------------------------------------------------------------------------ the whole job
def _ok_block(*a, **k):
    return {'verdict': 'pass', 'criteria': {'gates_pass': True, 'mean_R_positive': True, 'mtm_maxdd_vs_reference': None, 'half_years_positive': {'n_pos': 5, 'n_total': 5, 'need': 4, 'ok': True}},
            'reference': None, 'first_run': True}


def test_publication_order_latest_last_state_and_a_verifiable_package(world, tmp_path, monkeypatch):
    monkeypatch.setattr(M, 'recipe_ok', _ok_block)                                           # synthetic random walks have no edge: force the verdict, everything else is real
    s3, said = FakeS3(), []
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), publish=True)
    r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=s3, notify=said.append, log=lambda *a: None)
    assert r['status'] == 'published', r
    keys = [k for k, _ in s3.puts]
    assert keys[-1] == 'spot/latest.json' and keys[:2] == [f"spot/{r['version']}/package.tar.gz", f"spot/{r['version']}/manifest.json"]
    blob = dict(s3.puts)
    latest = SP.read_latest(blob['spot/latest.json'])
    assert latest['version'] == r['version'] and latest['package_sha256'] == SP.sha(blob[latest['package_key']]) and latest['manifest_sha256'] == SP.sha(blob[latest['manifest_key']])
    pkg = SP.verify_package(blob[latest['package_key']], expect_sha256=latest['package_sha256'])
    assert pkg['wf']['recipe_ok']['verdict'] == 'pass' and pkg['wf']['superiority']['verdict'] == 'n/a' and pkg['wf']['evidence_kind'] == 'refit'
    assert pkg['wf']['provenance']['threads'] == 2 and pkg['wf']['provenance']['gate_a_threads'] == 2 and pkg['wf']['gates']['a_recipe_control']['threads'] == 2
    assert pkg['meta']['feature_set'] == 'xs1-ref' and len(pkg['meta']['features']) == 65 and pkg['wf']['embargo_hours'] == 48
    assert 'PUBLISHED' in said[-1] and 'secret' not in said[-1].lower()
    assert [g['stage'] for g in r['g5']][:5] == ['fetch', 'build', 'wf', 'live_setup', 'fit']
    # the second run records the first as `previous` and uses it as the recipe reference
    s3b = FakeS3()
    r2 = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=s3b, notify=said.append, log=lambda *a: None)
    assert r2['status'] == 'published' and r2['version'] == r['version']                     # identical inputs: the same version id (idempotent)
    assert SP.read_latest(dict(s3b.puts)['spot/latest.json'])['previous']['version'] == r['version']


def test_a_failed_upload_never_writes_latest_and_leaves_the_state_alone(world, tmp_path, monkeypatch):
    monkeypatch.setattr(M, 'recipe_ok', _ok_block)
    said = []
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), publish=True)
    for fail in ('package.tar.gz', 'manifest.json'):
        s3 = FakeS3(fail_on=fail)
        r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=s3, notify=said.append, log=lambda *a: None)
        assert r['status'] == 'failed' and r['stage'] == 'upload' and 'spot/latest.json' not in [k for k, _ in s3.puts]
        assert 'FAILED at upload' in said[-1] and 'Champion unchanged' in said[-1]
    assert not os.path.exists(os.path.join(cfg['workdir'], 'state.json'))


def test_a_worse_retrain_is_not_published_but_kept_and_reported(world, tmp_path):
    said, s3 = [], FakeS3()
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), publish=True)
    r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=s3, notify=said.append, log=lambda *a: None)       # random walks: mean R is not positive / a gate fails
    assert r['status'] == 'unpublished_worse' and s3.puts == []
    assert 'NOT published' in said[-1] and r['version'] in said[-1]
    out = os.path.join(cfg['workdir'], 'out', r['version'])
    assert os.path.isfile(os.path.join(out, 'package.tar.gz')) and os.path.isfile(os.path.join(out, 'wf_report.txt')) and os.path.isfile(os.path.join(out, 'manifest.json'))
    assert not os.path.exists(os.path.join(cfg['workdir'], 'state.json'))


def test_dry_run_and_no_champion_never_upload(world, tmp_path, monkeypatch):
    monkeypatch.setattr(M, 'recipe_ok', _ok_block)
    s3, said = FakeS3(), []
    r = M.run_monthly(cfg_for(tmp_path / 'a', champion_dir=str(world['cdir']), publish=False), loader=loader_for(world['raw']), s3=s3, notify=said.append, log=lambda *a: None)
    assert r['status'] == 'dry_run_ok' and s3.puts == [] and 'DRY RUN' in said[-1]
    r = M.run_monthly(cfg_for(tmp_path / 'b', publish=True), loader=loader_for(world['raw']), s3=s3, notify=said.append, log=lambda *a: None)
    assert r['status'] == 'no_champion' and s3.puts == [] and 'WITHOUT a champion' in said[-1]


def test_a_rate_limit_stops_the_run_and_blocks_the_next_one_for_an_hour(world, tmp_path):
    def limited(*a, **k):
        raise SD.RateLimited('HTTP 429 from the spot REST API, Retry-After 120s: stopping the run (no retry)')
    said = []
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), publish=True)
    r = M.run_monthly(cfg, loader=limited, s3=FakeS3(), notify=said.append, log=lambda *a: None)
    assert r['status'] == 'failed' and r['stage'] == 'fetch' and 'Retry-After 120s' in said[-1]
    st = json.load(open(os.path.join(cfg['workdir'], 'state.json')))
    assert st['rate_limited_until'] > 0
    called = []
    r2 = M.run_monthly(cfg, loader=lambda *a, **k: called.append(1), s3=FakeS3(), notify=said.append, log=lambda *a: None)
    assert r2['status'] == 'failed' and called == [] and 'NOT started' in said[-1]


def test_the_memory_guard_aborts_without_publishing(world, tmp_path):
    said, s3 = [], FakeS3()
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), publish=True, max_rss_mb=1)         # 1 MB: the very first guard trips
    r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=s3, notify=said.append, log=lambda *a: None)
    assert r['status'] == 'failed' and s3.puts == [] and 'MemoryGuard' in said[-1]


def test_a_too_short_btc_history_fails_at_fetch(world, tmp_path):
    said = []
    short = lambda s, cache, start, end, budget: world['raw'][s][:100]            # noqa: E731
    r = M.run_monthly(cfg_for(tmp_path, champion_dir=str(world['cdir'])), loader=short, s3=FakeS3(), notify=said.append, log=lambda *a: None)
    assert r['status'] == 'failed' and r['stage'] == 'fetch' and 'BTCUSDT' in said[-1]


# ------------------------------------------------------------------------------------------------ job mode, guards, secrets
def test_job_mode_monthly_is_one_way_gated_and_never_runs_on_the_bot_service(monkeypatch, tmp_path, capsys):
    import monthly_job
    calls = []
    monkeypatch.setattr(monthly_job, 'main', lambda wd=None: calls.append('monthly') or 0)
    monkeypatch.setattr(T, 'run_all', lambda *a, **k: calls.append('all') or 0)
    monkeypatch.setenv('JOB_MODE', 'monthly')
    assert T.main(['--mode', 'full']) == 0 and calls == ['monthly']                          # the pinned start command cannot start a rebuild
    monkeypatch.setenv('JOB_MODE', 'montly')
    with pytest.raises(SystemExit):
        T.main(['--mode', 'full'])
    monkeypatch.setenv('JOB_MODE', 'monthly')
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', 'x')                                           # the bot service has this variable: the job refuses to start there
    with pytest.raises(SystemExit, match='refusing to start'):
        T.main(['--mode', 'full'])
    monkeypatch.delenv('TELEGRAM_BOT_TOKEN')
    monkeypatch.delenv('JOB_ENABLED', raising=False)
    monkeypatch.undo()
    assert M.main(str(tmp_path)) == 0 and 'JOB_ENABLED is not true' in capsys.readouterr().out


def test_the_module_has_no_bot_trading_or_signed_code_and_prints_no_secret():
    for fn in ('monthly_job.py', 'spot_pack.py', 's3sigv4.py', 'spot_data.py'):
        src = open(os.path.join(os.path.dirname(T.__file__), fn), encoding='utf-8').read()
        for bad in ('import bot', 'import execution', 'import trades', 'import telegram', 'import binance', 'newOrder', 'X-MBX-APIKEY'):
            assert bad not in src, (fn, bad)
    assert 'print(' not in open(os.path.join(os.path.dirname(T.__file__), 's3sigv4.py'), encoding='utf-8').read()


def test_make_cfg_reads_the_documented_variables_and_defaults_to_dry_run():
    c = M.make_cfg({'DATA_DIR': '/data', 'MONTHLY_PUBLISH': 'true', 'MAX_RSS_MB': '2500', 'NUM_THREADS': '2'})
    assert c['publish'] is True and c['workdir'].replace('\\', '/') == '/data/spot' and c['max_rss_mb'] == 2500 and c['years'] == 3 and c['wf_min_train_days'] == 365
    assert M.make_cfg({})['publish'] is False
    assert M.make_cfg({'MONTHLY_PUBLISH': 'yes'})['publish'] is False                         # only the literal 'true' publishes


def test_a_gate_d_warning_is_published_with_sanity_warn_in_wf_and_latest_and_the_digest_says_so(world, tmp_path, monkeypatch):
    warn = {'ok': False, 'hard_ok': True, 'sanity_warn': True, 'warning_only': True, 'signal_rate': 0.3355, 'champion_signal_rate_same_rows': 0.0683, 'rate_ratio_to_champion': 4.91,
            'rank_corr_champion': {'L': 0.844, 'S': 0.7955}, 'rank_corr_floor': 0.8, 'rate_check': 'ratio to the champion on the same rows 4.91x', 'signal_rate_30d_in_sample': 0.1}
    monkeypatch.setattr(M, 'gate_d', lambda *a, **k: warn)
    monkeypatch.setattr(M, 'recipe_ok', lambda summary, gates, reference: dict(_ok_block(), criteria=dict(_ok_block()['criteria'], sanity_warn=gates['d_sanity']['sanity_warn'])))
    s3, said = FakeS3(), []
    cfg = cfg_for(tmp_path, champion_dir=str(world['cdir']), publish=True)
    r = M.run_monthly(cfg, loader=loader_for(world['raw']), s3=s3, notify=said.append, log=lambda *a: None)
    assert r['status'] == 'published', r
    blob = dict(s3.puts)
    latest = SP.read_latest(blob['spot/latest.json'])
    assert json.loads(blob['spot/latest.json'])['evidence']['sanity_warn'] is True and json.loads(blob['spot/latest.json'])['evidence']['sanity']['rate_ratio_to_champion'] == 4.91
    pkg = SP.verify_package(blob[latest['package_key']], expect_sha256=latest['package_sha256'])
    assert pkg['wf']['sanity_warn'] is True and pkg['wf']['sanity']['rank_corr_champion']['L'] == 0.844 and pkg['wf']['gates']['d_sanity']['sanity_warn'] is True
    assert pkg['manifest']['evidence']['sanity_warn'] is True
    assert 'PUBLISHED' in said[-1] and 'SANITY WARNING' in said[-1] and '4.91' in said[-1]
    s3b, said2 = FakeS3(), []                                                                    # a dry run says so too
    r2 = M.run_monthly(cfg_for(tmp_path / 'dry', champion_dir=str(world['cdir']), publish=False), loader=loader_for(world['raw']), s3=s3b, notify=said2.append, log=lambda *a: None)
    assert r2['status'] == 'dry_run_ok' and s3b.puts == [] and 'SANITY WARNING' in said2[-1]


def test_without_a_warning_the_package_says_sanity_warn_false_and_the_digest_has_no_warning(world, tmp_path, monkeypatch):
    ok = {'ok': True, 'hard_ok': True, 'sanity_warn': False}
    monkeypatch.setattr(M, 'gate_d', lambda *a, **k: ok)
    monkeypatch.setattr(M, 'recipe_ok', lambda summary, gates, reference: dict(_ok_block(), criteria=dict(_ok_block()['criteria'], sanity_warn=False)))
    s3, said = FakeS3(), []
    r = M.run_monthly(cfg_for(tmp_path, champion_dir=str(world['cdir']), publish=True), loader=loader_for(world['raw']), s3=s3, notify=said.append, log=lambda *a: None)
    assert r['status'] == 'published' and json.loads(dict(s3.puts)['spot/latest.json'])['evidence']['sanity_warn'] is False and 'SANITY WARNING' not in said[-1]
