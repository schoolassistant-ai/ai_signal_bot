"""futarchive (R-model v3 data, download-only stage MONTHLY_FUTARCHIVE_FETCH). Fake HTTP, no network."""
import hashlib
import os

import futarchive as FA
import futures_data as FD
import monthly_job as M
from test_monthly_job import (cfg_for, FakeS3, loader_for, small_leaves, world)  # noqa: F401

DAY = 86_400_000
T0 = 1_788_220_800_000          # 2026-09-01 00:00 UTC
T1 = 1_796_083_200_000          # 2026-12-01 00:00 UTC


def fake_archive(published, corrupt=()):
    calls = []

    def get(url, **k):
        calls.append(url)
        key = url.split('data.binance.vision/')[1]
        base = key[:-len('.CHECKSUM')] if key.endswith('.CHECKSUM') else key
        if base not in published:
            return None
        z = published[base]
        if key.endswith('.CHECKSUM'):
            h = hashlib.sha256(z).hexdigest() if base not in corrupt else '0' * 64
            return f'{h}  {base.rsplit("/", 1)[1]}'.encode()
        return z
    return get, calls


def test_plan_months_days_and_the_daily_fallback_only_for_recent_months():
    assert FA.months(T0, T1) == ['2026-09', '2026-10', '2026-11']
    assert len(FA.days_of('2026-11', T0, T1)) == 30 and FA.days_of('2026-11', T0, T1)[0] == '2026-11-01'
    it = FA.plan(['SOLUSDT'], ['BTCUSDT'], T0, T1)
    prem = [x for x in it if x[0] == 'premium']
    assert [len(x[2]) for x in prem] == [0, 31, 30]                     # 2026-09 is older than ~2 months before the end: no daily fallback
    assert sum(1 for x in it if x[0] == 'funding') == 3 and sum(1 for x in it if x[0] == 'metrics') == 30 + 31 + 30
    assert prem[2][1] == 'data/futures/um/monthly/premiumIndexKlines/SOLUSDT/1h/SOLUSDT-1h-2026-11.zip'
    assert prem[2][2][0] == 'data/futures/um/daily/premiumIndexKlines/SOLUSDT/1h/SOLUSDT-1h-2026-11-01.zip'


def _pub_for(it):
    pub = {k: b'zip-' + k.encode() for ds, k, fb in it if not k.endswith('2026-11.zip')}       # the November monthly premium + funding are not published yet
    pub.update({d: b'zip-' + d.encode() for d in it[[x[1] for x in it].index('data/futures/um/monthly/premiumIndexKlines/SOLUSDT/1h/SOLUSDT-1h-2026-11.zip')][2][:5]})
    return pub


def test_fetch_verifies_checksums_and_falls_back_to_daily_caches(tmp_path):
    it = FA.plan(['SOLUSDT'], [], T0, T1)
    pub = _pub_for(it)
    get, calls = fake_archive(pub)
    st = FA.fetch(it, str(tmp_path), workers=2, get=get, log=lambda *a: None)
    assert st['bad'] == 0 and st['per_ds']['premium']['ok'] == 2 + 5 and st['per_ds']['premium']['missing'] == 1 + 25           # 2 monthly + 5 daily fallbacks
    assert 'COMPLETE' in FA.report(st, 1, 0, T0, T1)[0]
    st2 = FA.fetch(it, str(tmp_path), workers=2, get=fake_archive(pub)[0], log=lambda *a: None)
    assert st2['cached'] == st['ok'] and st2['ok'] == 0 and st2['bad'] == 0


def test_a_checksum_failure_stops_the_download_and_is_never_kept(tmp_path):
    it = FA.plan(['SOLUSDT'], [], T0, T1)
    pub = _pub_for(it)
    bad = 'data/futures/um/monthly/fundingRate/SOLUSDT/SOLUSDT-fundingRate-2026-10.zip'
    get, calls = fake_archive(pub, corrupt={bad})
    st = FA.fetch(it, str(tmp_path), workers=2, get=get, log=lambda *a: None)
    assert st['bad'] == 1 and st['failures'] == [bad] and sum(1 for c in calls if c.endswith(bad)) == 2        # refetched once, then counted
    assert st['stopped_by_bad'] and st['ok'] + st['cached'] + st['missing'] + st['bad'] < len(it) + 40            # R-0g: nothing more is fetched after it (the rest stays for the next run)
    assert not os.path.exists(os.path.join(str(tmp_path), *bad.split('/')))                                  # never kept unverified
    assert 'STOP (NEEDS DECISION)' in FA.report(st, 1, 0, T0, T1)[0]


def test_the_job_stops_on_a_checksum_failure_instead_of_carrying_on(world, tmp_path):
    raw = world['raw']
    listing = [c for c in raw] + ['BTCUSDT']

    def get(url, **k):                                                              # every funding file is published with a WRONG checksum
        if url.endswith('.CHECKSUM'):
            return b'0' * 64 + b'  x.zip'
        return b'zip-' + url.encode()
    (tmp_path / 'a').mkdir()
    cfg = cfg_for(tmp_path / 'a', champion_dir=str(world['cdir']), report_only=True, futarchive=True, futarchive_get=get, futarchive_dir=str(tmp_path / 'fa'),
                  pseries_fut_source=(listing, lambda s: None), batch2=False, stability_windows=0)
    msgs = []
    r = M.run_monthly(cfg, loader=loader_for(raw), s3=FakeS3(), notify=msgs.append, log=lambda *a: None)
    assert r['status'] == 'failed' and r['stage'] == 'futarchive' and 'NEEDS DECISION' in r['error']
    assert any('FAILED at futarchive' in m for m in msgs)


def test_the_cache_is_rehashed_on_read_and_a_corrupt_file_is_refetched(tmp_path):
    it = FA.plan(['SOLUSDT'], [], T0, T1)
    pub = _pub_for(it)
    FA.fetch(it, str(tmp_path), workers=2, get=fake_archive(pub)[0], log=lambda *a: None)
    victim = 'data/futures/um/monthly/fundingRate/SOLUSDT/SOLUSDT-fundingRate-2026-10.zip'
    p = os.path.join(str(tmp_path), *victim.split('/'))
    with open(p, 'wb') as f:
        f.write(b'bit rot')
    other = 'data/futures/um/monthly/fundingRate/SOLUSDT/SOLUSDT-fundingRate-2026-09.zip'
    with open(os.path.join(str(tmp_path), *other.split('/')), 'ab') as f:
        f.write(b'x')
    assert FA._cached(str(tmp_path), other) == 'corrupt' and not os.path.exists(os.path.join(str(tmp_path), *other.split('/'))) and FA._cached(str(tmp_path), other) is None
    get, calls = fake_archive(pub)
    st = FA.fetch(it, str(tmp_path), workers=2, get=get, log=lambda *a: None)
    assert st['repaired'] == 1 and st['ok'] == 1 and st['bad'] == 0 and any(c.endswith(victim) for c in calls)
    assert open(p, 'rb').read() == pub[victim] and 'COMPLETE' in FA.report(st, 1, 0, T0, T1)[0] and 're-fetched after a failed re-hash 1' in FA.report(st, 1, 0, T0, T1)[0]


def test_holes_are_only_gaps_inside_a_symbols_coverage():
    b = 'data/futures/um/monthly/fundingRate/AAAUSDT/AAAUSDT-fundingRate-'
    pm = 'data/futures/um/monthly/premiumIndexKlines/AAAUSDT/1h/AAAUSDT-1h-'
    pd_ = 'data/futures/um/daily/premiumIndexKlines/AAAUSDT/1h/AAAUSDT-1h-'
    by = {b + '2025-01.zip': 'missing',                                           # not listed yet: the start of the series is not a hole
          b + '2025-02.zip': 'ok', b + '2025-03.zip': 'missing', b + '2025-04.zip': 'cached', b + '2025-05.zip': 'missing',   # 03 is a hole, 05 (the end) is not
          pm + '2025-02.zip': 'ok', pm + '2025-03.zip': 'missing', pd_ + '2025-03-05.zip': 'ok', pm + '2025-04.zip': 'ok'}      # 03 premium has daily files: not a hole
    assert FA.holes(by) == [('funding', 'AAAUSDT', '2025-03')]
    st = dict(ok=3, cached=0, repaired=0, missing=4, bad=0, mb=0.1, per_ds={}, failures=[], stopped_by_time=False, planned=9, seconds=1.0, files_per_s=9.0, by_key=by)
    out = FA.report(st, 1, 0, T0, T1)
    assert 'HOLE(S)' in out[0] and any('holes: funding/AAAUSDT/2025-03' in x for x in out)


def test_fetch_stops_cleanly_at_the_time_limit(tmp_path):
    it = FA.plan(['SOLUSDT', 'ETHUSDT'], ['BTCUSDT'], T0, T1)
    t = iter(range(0, 10_000, 50))
    st = FA.fetch(it, str(tmp_path), workers=2, time_limit_s=60, get=fake_archive({})[0], log=lambda *a: None, clock=lambda: next(t))
    assert st['stopped_by_time'] and 'PARTIAL' in FA.report(st, 2, 1, T0, T1)[0]


def test_the_download_stage_is_opt_in_and_report_only(world, tmp_path):
    assert M.make_cfg({})['futarchive'] is False and M.make_cfg({'MONTHLY_FUTARCHIVE_FETCH': 'true'})['futarchive'] is True
    raw = world['raw']
    listing = [c for c in raw] + ['BTCUSDT']
    get, calls = fake_archive({})
    (tmp_path / 'a').mkdir()
    cfg = cfg_for(tmp_path / 'a', champion_dir=str(world['cdir']), report_only=True, futarchive=True, futarchive_get=get, futarchive_dir=str(tmp_path / 'fa'),
                  pseries_fut_source=(listing, lambda s: None), batch2=False, stability_windows=0)
    r = M.run_monthly(cfg, loader=loader_for(raw), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
    assert 'FUTARCHIVE (R-model v3 data, report only)' in r['digest'] and 'futarchive' in [g['stage'] for g in r['g5']] and calls
    assert all('data.binance.vision/data/futures/um/' in c for c in calls)
    (tmp_path / 'b').mkdir()
    r2 = M.run_monthly(cfg_for(tmp_path / 'b', champion_dir=str(world['cdir']), report_only=True, batch2=False, stability_windows=0), loader=loader_for(raw), s3=FakeS3(),
                       notify=lambda t: None, log=lambda *a: None)
    assert 'FUTARCHIVE' not in r2['digest'] and 'futarchive' not in [g['stage'] for g in r2['g5']]


def test_metrics_for_every_member_is_a_separate_opt_in(world, tmp_path):
    assert M.make_cfg({})['futarchive_metrics_all'] is False and M.make_cfg({'MONTHLY_FUTARCHIVE_METRICS': 'all'})['futarchive_metrics_all'] is True
    assert M.make_cfg({'MONTHLY_FUTARCHIVE_METRICS': 'btceth'})['futarchive_metrics_all'] is False
    raw = world['raw']
    listing = [c for c in raw] + ['BTCUSDT']

    def run(sub, **kw):
        get, calls = fake_archive({})
        (tmp_path / sub).mkdir()
        cfg = cfg_for(tmp_path / sub, champion_dir=str(world['cdir']), report_only=True, futarchive=True, futarchive_get=get, futarchive_dir=str(tmp_path / ('fa' + sub)),
                      pseries_fut_source=(listing, lambda s: None), batch2=False, stability_windows=0, **kw)
        M.run_monthly(cfg, loader=loader_for(raw), s3=FakeS3(), notify=lambda t: None, log=lambda *a: None)
        return {c.split('/metrics/')[1].split('/')[0] for c in calls if '/metrics/' in c}
    assert run('a') <= {'BTCUSDT', 'ETHUSDT'}                                        # default: BTC / ETH only
    assert len(run('b', futarchive_metrics_all=True)) > 2                 # every futures-listed member
