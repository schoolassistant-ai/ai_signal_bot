"""MONTHLY_SEEDVARIANTS (trainer only, default off): seed variants of the champion recipe as SHADOW-ONLY artefacts for the seed committee (PREREG_FORWARD_COMMITTEE, I-019).

Two uses, one switch:
  * standalone (MONTHLY_SEEDVARIANTS=true + MONTHLY_REPORT_ONLY=true, by hand with MONTHLY_FORCE_RUN): re-creates the live champion's fit window (the champion's own trained_at, the
    same rows rule as gate a), checks the recreation like gate a does (rows, thresholds, rank correlation of a seed-7 refit with the champion), then fits seeds 11 and 13 of
    the SAME recipe on the SAME rows and ships two packages to the research chat (Telegram document, like the monthly package). NOTHING is uploaded to the bucket and
    spot/latest.json is never touched: the bot imports them with /import_model as challengers, for the shadow committee only.
  * monthly (MONTHLY_SEEDVARIANTS=true without report only): after a SUCCESSFUL publish the run also fits seeds 11 and 13 on the refit's own fit rows and ships them the same way
    (generation 2 of the committee). A failure here is reported and never changes the publish, the state file or the exit code.

Same recipe means: train_futures.PARAMS (only `seed` changes), ROUNDS, stride 3, the 65 features of the champion's meta, thr = q95 of the model's own train predictions.
Nothing here reads a row after the fit window for the fit: fit_window_idx purges 48 h before trained_at (the same function the champion's recipe control uses).
"""
import json
import os
import time

import numpy as np
import pandas as pd

import monthly_job as MJ
import spot_pack as SP

SEEDS = (11, 13)
HOUR_MS, DAY_MS = MJ.HOUR_MS, MJ.DAY_MS
TAIL_DAYS = 30                                    # rank correlation / agreement window inside the fit window (gate a's tail)
LABEL = 'SHADOW ONLY'


# ------------------------------------------------------------------------------------------------ fits and packages
def fit_variants(D, idx, feats, threads, seeds=SEEDS, guard_fn=None):
    """{seed: fit} - MJ.fit_models with only the LightGBM seed changed. guard_fn (the job's memory guard) is called before each fit."""
    out = {}
    for s in seeds:
        if guard_fn:
            guard_fn(f'seed {int(s)} fit')
        out[int(s)] = MJ.fit_models(D, idx, feats, threads, seed=int(s))
    return out


def _champion_anchor(champion_dir):
    meta = MJ._json(os.path.join(champion_dir, 'meta.json'), {}) or {}
    try:
        with open(os.path.join(champion_dir, 'model_L.txt'), 'rb') as f:
            mh = SP.sha(f.read())
    except OSError:
        mh = None
    return {'trained_at': str(meta.get('trained_at', '')), 'thr_L': meta.get('thr_L'), 'thr_S': meta.get('thr_S'), 'model_L_sha256': mh}


def make_blobs(fit, seed, base_meta, n_fit_rows, anchor, note):
    """The package files of one seed variant. meta = the base model's meta with this seed's own thresholds; wf.json states the purge (the fit window ends 48 h before trained_at) and
    that the artefact has NO walk-forward of its own (its recipe's walk-forward is the I-018 study)."""
    meta = dict(base_meta, train_rows=int(n_fit_rows), thr_L=float(fit['L'][1]), thr_S=float(fit['S'][1]), seed=int(seed), shadow_only=True, seed_variant_of=anchor)
    wf = {'embargo_hours': 48, 'purged': True, 'policy': 'train_q95', 'shadow_only': True, 'seed': int(seed), 'seed_variant_of': anchor,
          'walk_forward': 'none of its own: the same recipe as the champion; the recipe walk-forward and the seed committee study are in RESULTS_COMMITTEE_20261214.md (I-018)'}
    report = (f'{LABEL}: seed {int(seed)} variant of the champion recipe (feature set {meta.get("feature_set")}, trained_at {meta.get("trained_at")}, {int(n_fit_rows)} fit rows, '
              f'thr_L {meta["thr_L"]:.6f}, thr_S {meta["thr_S"]:.6f}).\n{note}\nNo walk-forward of its own; purge>=48h between the last fit row and trained_at (fit_window_idx). '
              f'Never a promotion candidate: it exists for the seed committee books (PREREG_FORWARD_COMMITTEE, I-019).\n')
    return {'model_L.txt': fit['L'][0].model_to_string().encode(), 'model_S.txt': fit['S'][0].model_to_string().encode(), 'meta.json': SP.dumps(meta), 'wf.json': SP.dumps(wf),
            'wf_report.txt': report.encode('utf-8')}


def build_variant_package(blobs, seed, trained_at, prov):
    """-> dict(version, package, manifest_bytes, sha256). The package is verified with spot_pack.verify_package before anyone gets it."""
    h8 = SP.sha(b''.join(blobs[n] for n in SP.FILES))
    version = f'spot-{pd.Timestamp(trained_at).strftime("%Y%m%d")}-{MJ.FEATURE_SET}-s{int(seed)}-{h8[:8]}'
    package, manifest_bytes, _ = SP.build_package(blobs, version, evidence_summary={'kind': 'seed_variant', 'shadow_only': True, 'seed': int(seed), 'recipe_ok': 'n/a', 'superiority': 'n/a'},
                                                  provenance=prov)
    SP.verify_package(package)
    return dict(version=version, package=package, manifest_bytes=manifest_bytes, sha256=SP.sha(package))


def write_out(wd, item, blobs):
    out_dir = os.path.join(wd, 'seedvariants', item['version'])
    for n, b in blobs.items():
        MJ._atomic(os.path.join(out_dir, n), b)
    MJ._atomic(os.path.join(out_dir, 'package.tar.gz'), item['package'])
    MJ._atomic(os.path.join(out_dir, 'manifest.json'), item['manifest_bytes'])
    item['path'] = os.path.join(out_dir, 'package.tar.gz')
    return item['path']


def default_send():
    import challenger_pack as CP
    import train_futures as T
    auth, chat = os.getenv(T.RESEARCH_AUTH_VAR, ''), os.getenv('RESEARCH_CHAT_ID', '')
    if not (auth and chat):
        return None
    return lambda pth, cap: CP.send_document(pth, auth, chat, cap)


def send_items(items, send, log=print):
    """Each verified package to the research chat. Returns how many were sent (a problem is logged by class only and never stops the others)."""
    n = 0
    if send is None:
        log('seed variants: research chat not configured - the packages stay on the job volume')
        return 0
    for it in items:
        try:
            if os.path.getsize(it['path']) > MJ.SEND_MAX_BYTES:
                log(f'seed variants: {it["version"]} too large to send')
                continue
            send(it['path'], f"{it['version']}\nsha256 {it['sha256']}\n{LABEL}: seed {it['seed']} variant for the seed committee - do NOT promote")
            n += 1
        except Exception as e:  # noqa: BLE001
            log(f'seed variants: sending {it["version"]} failed ({e.__class__.__name__})')
    return n


# ------------------------------------------------------------------------------------------------ numbers
def _predict(model, X):
    return np.asarray(model.predict(X), dtype=np.float64)


def rank_corr(ref, fits, X):
    """Spearman rank correlation of each variant's prediction with the reference's, per side. ref = {'L': model, 'S': model}."""
    out = {}
    for s, f in fits.items():
        out[s] = {side: MJ._spearman(_predict(f[side][0], X), _predict(ref[side], X)) for side in 'LS'}
    return out


def agreement(preds, thrs):
    """preds[k][side] = predictions of member k (member 0 = the champion), thrs[k][side] = its threshold, same rows. Counts the champion's signals per side and how many C1 (all
    members at or above their own threshold) and C2 (mean prediction at or above the mean threshold) keep. (Per side, no ranking, no cap: a mechanics number.)"""
    out = {}
    for side in 'LS':
        p = np.array([np.asarray(preds[k][side], np.float64) for k in range(len(preds))])
        t = np.array([float(thrs[k][side]) for k in range(len(preds))])[:, None]
        champ = p[0] >= t[0]
        c1 = (p >= t).all(axis=0)
        c2 = p.mean(axis=0) >= t.mean(axis=0)
        n = int(champ.sum())
        out[side] = dict(rows=int(p.shape[1]), champion=n, c1=int((champ & c1).sum()), c2=int((champ & c2).sum()), c2_only=int((~champ & c2).sum()),
                         c1_share=(float((champ & c1).sum()) / n) if n else None, c2_share=(float((champ & c2).sum()) / n) if n else None)
    return out


def rows_between(D, lo_ms, hi_ms, tier_usd=MJ.TIER_USD):
    return np.nonzero((D['tms'] > lo_ms) & (D['tms'] <= hi_ms) & (D['V'] >= tier_usd))[0]


def format_report(res):
    L = [f'SEED VARIANTS OF THE CHAMPION RECIPE ({LABEL}; PREREG_FORWARD_COMMITTEE, I-019): champion trained_at {res["trained_at"]}, {res["fit_rows"]} fit rows (champion: {res["champion_rows"]}), '
         f'seeds {list(res["seeds"])}, threads {res["threads"]}']
    c = res['control']
    L.append(f'  recipe control (seed 7 refit vs the champion): {"OK" if c.get("ok") else "FAILED"} - rows_diff {c.get("rows_diff")}, thr_diff {c.get("thr_diff")}, rank_corr {c.get("rank_corr")}, '
             f'coins {c.get("coins")} vs {c.get("champion_coins")}')
    for s in res['seeds']:
        v = res['variants'][s]
        L.append(f'  seed {s}: thr_L {v["thr_L"]:.5f} thr_S {v["thr_S"]:.5f} (champion {res["champion_thr"]["L"]:.5f} / {res["champion_thr"]["S"]:.5f}); rank corr with the champion on the last '
                 f'{TAIL_DAYS} days of the fit window (in sample except the last 48 h) L {v["corr_tail"]["L"]:.4f} S {v["corr_tail"]["S"]:.4f}; on the rows after trained_at (out of sample, {res["oos_rows"]} rows) '
                 f'{"L %.4f S %.4f" % (v["corr_oos"]["L"], v["corr_oos"]["S"]) if v.get("corr_oos") else "n/a"}')
    for name, ag in (('after trained_at (OUT of sample)', res.get('agree_oos')), (f'last {TAIL_DAYS} days of the fit window (in sample except the last 48 h, not evidence)', res.get('agree_tail'))):
        if not ag:
            L.append(f'  agreement {name}: no rows')
            continue
        for side, a in ag.items():
            sh = lambda x: 'n/a' if x is None else f'{x * 100:.1f} %'     # noqa: E731
            L.append(f'  agreement {name}, {"long" if side == "L" else "short"}: rows {a["rows"]}, champion signals {a["champion"]}, C1 keeps {a["c1"]} ({sh(a["c1_share"])}), '
                     f'C2 keeps {a["c2"]} ({sh(a["c2_share"])}); signals only C2 has (the champion is below its own threshold): {a["c2_only"]}')
    for it in res['items']:
        L.append(f'  package {it["version"]} sha256 {it["sha256"]}')
    L.append(f'  sent to the research chat: {res.get("sent", 0)} of {len(res["items"])}; nothing uploaded to the bucket; spot/latest.json untouched. Import with /import_model as a shadow challenger; never promote.')
    return '\n'.join(L)


def _numbers(D, champion, fits, end_c, threads, log):
    X_tail = lambda ix: D['X'][ix]                                       # noqa: E731
    meta = champion['meta']
    thrs0 = {'L': float(meta['thr_L']), 'S': float(meta['thr_S'])}
    res = dict(variants={}, oos_rows=0)
    tail = rows_between(D, end_c - TAIL_DAYS * DAY_MS, end_c)
    oos = rows_between(D, end_c, int(D['tms'].max()))
    res['oos_rows'] = int(len(oos))
    ref = {'L': champion['L'], 'S': champion['S']}
    for s, f in fits.items():
        v = dict(thr_L=f['L'][1], thr_S=f['S'][1], corr_tail=rank_corr(ref, {s: f}, X_tail(tail))[s], corr_oos=rank_corr(ref, {s: f}, X_tail(oos))[s] if len(oos) else None)
        res['variants'][s] = v
    for key, rows in (('agree_tail', tail), ('agree_oos', oos)):
        if not len(rows):
            res[key] = None
            continue
        X = X_tail(rows)
        preds = [{'L': _predict(champion['L'], X), 'S': _predict(champion['S'], X)}] + [{'L': _predict(f['L'][0], X), 'S': _predict(f['S'][0], X)} for f in fits.values()]
        thrs = [thrs0] + [{'L': f['L'][1], 'S': f['S'][1]} for f in fits.values()]
        res[key] = agreement(preds, thrs)
    return res


# ------------------------------------------------------------------------------------------------ the standalone job
def grid_years(cfg, anchor_end_ms, end_ms):
    """The `years` value for fetch_all so that its grid0 for end_ms equals the grid0 for anchor_end_ms with the recipe's 3 years (MJ.YEARS, the value fit_window_idx and gate a use): the data
    start is the champion's APPROXIMATE one (the champion's own end_ms is not recorded, so the anchor is the day of its trained_at); the fit rows are chosen by time, so only the feature
    warm-up can differ, and gate a (the recipe control) decides whether the recreation is good enough. The data runs on to end_ms: the rows after trained_at are the out-of-sample check.
    A hair is subtracted so the hour floor lands on the target."""
    target = int(anchor_end_ms - (MJ.YEARS * 365 + cfg['warmup_days']) * DAY_MS) // HOUR_MS * HOUR_MS
    return ((end_ms - target) / DAY_MS - cfg['warmup_days']) / 365 - 1e-9, target


def standalone(cfg, notify=None, log=print, loader=None, send=None, budget=None):
    """Returns dict(status = 'shipped' | 'stopped' | 'failed', ...). Never uploads to the bucket."""
    import spot_data as SD
    import train_futures as T
    notify = notify or (lambda text: None)
    st = MJ.Stages(log)
    guard_fn = lambda w: T.guard(cfg['max_rss_mb'], w)                    # noqa: E731
    stage = 'start'
    try:
        champion = MJ.load_champion(cfg['champion_dir'])
        if not champion:
            notify('seed variants NOT run: no champion artifact (research/champion/xs1-ref or CHAMPION_DIR)')
            return dict(status='stopped', reason='no champion')
        meta = champion['meta']
        feats = meta['features']
        end_c = MJ.ts_ms(meta['trained_at'])
        end_ms = int(cfg['end_ms'])
        if end_ms <= end_c:
            raise MJ.JobError('start', f'MONTHLY_END_MS {end_ms} is not after the champion trained_at')
        anchor_day = end_c // DAY_MS * DAY_MS
        years_eff, target = grid_years(cfg, anchor_day, end_ms)
        c = dict(cfg, years=years_eff, end_ms=end_ms)
        stage = 'fetch'
        raw, grid0, skipped = st.run('fetch', MJ.fetch_all, c, MJ.coin_list(c), loader or SD.load_symbol, budget or SD.RestBudget(), log, guard_fn)
        stage = 'build'
        D, _xi, _xs = st.run('build', MJ.build_dataset, raw, feats, grid0, guard_fn)
        D['feats'] = feats
        log(f'  rows {len(D["tms"])}, coins {len(raw)}, features {len(feats)}')
        stage = 'control'
        control = st.run('control', MJ.gate_a, D, champion)
        if not control.get('ok'):
            text = f'seed variants STOPPED: the recreated champion window differs from the champion (recipe control failed): {json.dumps(control, default=str)[:600]}. Nothing shipped.'
            log(text)
            notify(text)
            return dict(status='stopped', reason='control failed', control=control)
        stage = 'fit'
        idx = MJ.fit_window_idx(D, end_c, upto_ms=end_c)
        fits = st.run('fit', fit_variants, D, idx, feats, cfg['threads'], SEEDS, guard_fn)
        stage = 'package'
        anchor = _champion_anchor(cfg['champion_dir'])
        prov = {'code_commit': MJ.code_commit(), 'threads': cfg['threads'], 'window': {'end_c_ms': end_c, 'years': MJ.YEARS, 'purge_h': MJ.PURGE_H, 'grid_start_ms': int(grid0)},
                'coins': list(raw), 'skipped_coins': skipped, 'train_rows': int(len(idx)), 'control': control}
        items, blobs_by = [], {}
        for s, f in fits.items():
            b = make_blobs(f, s, meta, len(idx), anchor, 'Re-fit of the champion window with the job code (recipe control ok).')
            it = build_variant_package(b, s, meta['trained_at'], prov)
            it['seed'] = int(s)
            write_out(cfg['workdir'], it, b)
            items.append(it)
        nums = _numbers(D, champion, fits, end_c, cfg['threads'], log)
        res = dict(nums, trained_at=meta['trained_at'], fit_rows=int(len(idx)), champion_rows=int(meta.get('train_rows', 0)), seeds=tuple(fits), threads=cfg['threads'], control=control,
                   champion_thr={'L': float(meta['thr_L']), 'S': float(meta['thr_S'])}, items=items)
        stage = 'send'
        res['sent'] = send_items(items, send if send is not None else default_send(), log)
        text = format_report(res)
        log(text)
        notify(text)
        return dict(status='shipped', report=text, items=[{k: v for k, v in it.items() if k not in ('package', 'manifest_bytes')} for it in items], g5=st.rows)
    except BaseException as e:  # noqa: BLE001
        if isinstance(e, (KeyboardInterrupt, SystemExit)):
            raise
        msg = f'{e.__class__.__name__}: {e}'
        log(f'seed variants FAILED at {stage}: {msg}')
        notify(f'seed variants FAILED at {stage}: {msg[:300]}. Nothing shipped; the champion and the bucket are untouched.')
        return dict(status='failed', stage=stage, error=msg)


# ------------------------------------------------------------------------------------------------ the monthly hook
def ship_for_refit(D, idx, feats, meta, fit_ref, cfg, notify, log=print, send=None, seeds=SEEDS, version=None, guard_fn=None):
    """Seeds 11 and 13 of the refit's own fit rows. fit_ref = the refit's seed-7 fit (rank correlation reference). Returns the list of shipped items."""
    fits = fit_variants(D, idx, feats, cfg['threads'], seeds, guard_fn=guard_fn)
    anchor = {'trained_at': str(meta.get('trained_at', '')), 'thr_L': meta.get('thr_L'), 'thr_S': meta.get('thr_S'), 'refit_version': version}
    prov = {'code_commit': MJ.code_commit(), 'threads': cfg['threads'], 'train_rows': int(len(idx)), 'refit_version': version}
    items = []
    end_c = MJ.ts_ms(meta['trained_at'])
    tail = rows_between(D, end_c - TAIL_DAYS * DAY_MS, end_c)
    ref = {'L': fit_ref['L'][0], 'S': fit_ref['S'][0]}
    for s, f in fits.items():
        b = make_blobs(f, s, meta, len(idx), anchor, f'Seed variant of the refit {version}: the same fit rows, only the LightGBM seed differs.')
        it = build_variant_package(b, s, meta['trained_at'], prov)
        it['seed'] = int(s)
        write_out(cfg['workdir'], it, b)
        it['corr_tail'] = rank_corr(ref, {s: f}, D['X'][tail])[s] if len(tail) else None
        items.append(it)
    sent = send_items(items, send if send is not None else default_send(), log)
    lines = [f'{LABEL}: seed variants of the refit {version} (generation 2 of the seed committee, report only): ' + '; '.join(
        f'{it["version"]} sha256 {it["sha256"][:12]}' + (f' rank corr with the refit L {it["corr_tail"]["L"]:.4f} S {it["corr_tail"]["S"]:.4f} (in sample)' if it.get('corr_tail') else '') for it in items)
        + f'. Sent to the research chat: {sent} of {len(items)}. Import as shadow challengers; never promote.']
    log(lines[0])
    notify(lines[0])
    return items


def ship_for_refit_safe(D, idx, feats, meta, fit_ref, cfg, notify, log=print, **k):
    """The monthly hook: whatever happens here (an exception, the memory guard) is reported and never reaches the publish that already happened."""
    try:
        return ship_for_refit(D, idx, feats, meta, fit_ref, cfg, notify or (lambda t: None), log=log, **k)
    except BaseException as e:  # noqa: BLE001
        if isinstance(e, (KeyboardInterrupt, SystemExit)):
            raise
        msg = f'seed variants of the refit FAILED ({e.__class__.__name__}: {str(e)[:200]}); the refit itself is published and unaffected'
        try:
            log(msg)
            (notify or (lambda t: None))(msg)
        except Exception:  # noqa: BLE001
            pass
        return []
