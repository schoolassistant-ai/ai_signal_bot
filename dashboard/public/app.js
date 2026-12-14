// A35 dashboard page. Fetches /api/status (same origin, behind Cloudflare Access) every 60 s and renders the panels.
// Every value is written with textContent (never innerHTML): CSV text from the repo can never become markup.
'use strict';

const $ = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = String(text);
  return e;
};
const fmt = (v, nd = 2, suffix = '') => (v === null || v === undefined ? '–' : (typeof v === 'number' ? v.toFixed(nd) : String(v)) + suffix);
const signed = (v, nd = 2, suffix = '') => (v === null || v === undefined ? '–' : (v > 0 ? '+' : '') + v.toFixed(nd) + suffix);
const age = (s) => (s === null || s === undefined ? '–' : s < 120 ? `${Math.round(s)} s` : s < 7200 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`);
const tone = (v) => (v === null || v === undefined ? 'muted' : v > 0 ? 'ok' : v < 0 ? 'bad' : '');

function panel(title, note) {
  const s = $('section');
  const h = $('h2', null, title);
  if (note) h.appendChild($('small', null, note));
  s.appendChild(h);
  return s;
}

function kv(rows) {
  const d = $('div', 'kv');
  for (const [k, v, cls] of rows) {
    d.appendChild($('span', null, k));
    d.appendChild($('span', cls || '', v));
  }
  return d;
}

// A52: status colours. Status first (dropped/parked/paused = grey), then the verdict words, then queued / done.
// A55: the VERDICT decides first (no evidence / not passed / worse = red, pass = green); only without a verdict word does the status (dropped / parked = grey, running / queued = yellow) decide.
function classify(status, verdict, needs) {
  const st = String(status || '').toUpperCase();
  const vd = String(verdict || '').toUpperCase();
  if (needs === 'yes' || st === 'WAITING_AHMED') return 'blue';
  if (/NO EVIDENCE|NOT READ|NOT PASSED|NO PASS|FAILED|STOP|WORSE|REJECT|NOT PROMOTABLE/.test(vd)) return 'red';
  if (/PASS(ED)?|IMPROVEMENT|ACCEPTED|CLEARLY BETTER/.test(vd)) return 'green';
  if (/DROPPED|PARKED|PAUSED|FROZEN/.test(st)) return 'grey';
  if (/QUEUED|RUNNING|WAITING|DRAFT|OPEN|PROPOSED/.test(st)) return 'yellow';
  if (/REJECT/.test(st)) return 'red';
  return 'plain';
}
const BADGE_WORDS = { green: 'pass / done', red: 'no evidence / failed', grey: 'dropped / parked', yellow: 'queued / waiting result', blue: 'needs Ahmed' };
function badge(cls, text) {
  return $('span', `badge ${cls}`, text);
}
function summaryLine(rows, classOf) {
  const n = {};
  for (const r of rows) n[classOf(r)] = (n[classOf(r)] || 0) + 1;
  const parts = Object.keys(BADGE_WORDS).filter((k) => n[k]).map((k) => `${n[k]} ${BADGE_WORDS[k]}`);
  return $('div', 'summary', `${rows.length} total: ${parts.length ? parts.join(' · ') : 'none classified'}`);
}

function table(cols, rows, cellClass) {
  const t = $('table');
  const hr = $('tr');
  cols.forEach((c) => hr.appendChild($('th', null, c[1])));
  t.appendChild(hr);
  for (const r of rows) {
    const tr = $('tr');
    cols.forEach((c) => {
      const v = typeof c[2] === 'function' ? c[2](r) : r[c[0]];
      const td = $('td', (cellClass && cellClass(c[0], r)) || (c[3] || ''), v instanceof Node || v === null || v === undefined || v === '' ? null : v);
      if (v instanceof Node) td.appendChild(v);
      else if (v === null || v === undefined || v === '') td.textContent = '–';
      tr.appendChild(td);
    });
    t.appendChild(tr);
  }
  if (!rows.length) {
    const tr = $('tr');
    const td = $('td', 'muted', 'none');
    td.colSpan = cols.length;
    tr.appendChild(td);
    t.appendChild(tr);
  }
  return t;
}

function unavailable(s, errors, key) {
  if (errors && errors[key]) s.appendChild($('div', 'err', `unavailable (${errors[key]})`));
}

function render(data) {
  const snap = data.snap;
  const E = snap.errors || {};
  const main = document.getElementById('panels');
  main.replaceChildren();
  const banner = document.getElementById('banner');
  const crit = (snap.services.reconciler || {}).crit > 0 || snap.positions.some((p) => p.sl_on_exchange === 'no');
  if (data.stale) {
    banner.className = 'banner bad';
    banner.textContent = `STALE: last snapshot ${age(data.age_s)} ago. The numbers below are old.`;
  } else if (crit) {
    banner.className = 'banner bad';
    banner.textContent = 'ATTENTION: a position without an SL on the exchange, or a reconciler crit finding.';
  } else {
    banner.className = 'banner ok';
    banner.textContent = `OK, snapshot ${age(data.age_s)} old (${snap.generated_at})`;
  }

  // 1 account
  const a = snap.account;
  let s = panel('Account', a.as_of);
  const rows = [['mode', a.mode], ['equity vs baseline', signed(a.equity_pct_vs_baseline, 2, ' %'), tone(a.equity_pct_vs_baseline)],
    ['distance to equity floor', fmt(a.floor_distance_pct, 2, ' %'), a.floor_distance_pct !== null && a.floor_distance_pct < 3 ? 'bad' : ''],
    ['equity stop', fmt(a.equity_stop_pct, 0, ' %')], ['balance-read fail streak', a.balance_fail_streak, a.balance_fail_streak ? 'warn' : '']];
  if (a.dollars) rows.push(['equity / baseline / floor $', `${fmt(a.dollars.equity)} / ${fmt(a.dollars.baseline)} / ${fmt(a.dollars.floor)}`]);
  s.appendChild(kv(rows));
  unavailable(s, E, 'account');
  main.appendChild(s);

  // 2 positions
  s = panel('Positions + SL', `${snap.limits.open_live} / ${snap.limits.max_open_live}`);
  s.appendChild(table([['symbol', 'symbol'], ['side', 'side'], ['age_h', 'age', (r) => fmt(r.age_h, 1, ' h')], ['sl', 'SL dist', (r) => fmt(r.sl_distance_pct, 2, ' %')],
    ['sl_on_exchange', 'SL on exch.'], ['unrealised_R', 'uR', (r) => signed(r.unrealised_R)]], snap.positions,
  (k, r) => (k === 'sl_on_exchange' ? (r.sl_on_exchange === 'yes' ? 'ok' : r.sl_on_exchange === 'no' ? 'bad' : 'warn') : k === 'unrealised_R' ? tone(r.unrealised_R) : '')));
  main.appendChild(s);

  // 3 pnl
  const p = snap.pnl;
  s = panel('P&L and R');
  s.appendChild(kv([['today', `${signed(p.today_R)} R of -${fmt(p.daily_limit_R, 1)} R (${p.trades_today} trades)`, tone(p.today_R)],
    [`rolling ${p.rolling_window}`, p.rolling_R === null ? `n/a (${p.rolling_n} closed)` : `${signed(p.rolling_R, 3)} R (threshold ${fmt(p.rolling_threshold, 2)})`,
      p.rolling_R !== null && p.rolling_R < p.rolling_threshold ? 'bad' : '']]));
  s.appendChild($('h2', null, 'last 10'));
  s.appendChild(table([['symbol', 'symbol'], ['side', 'side'], ['R', 'R', (r) => signed(r.R)], ['exit', 'exit'], ['closed_at', 'closed']], p.recent,
    (k, r) => (k === 'R' ? tone(r.R) : '')));
  s.appendChild($('h2', null, 'by week'));
  s.appendChild(table([['week', 'week'], ['R', 'R', (r) => signed(r.R)], ['n', 'n']], p.weekly, (k, r) => (k === 'R' ? tone(r.R) : '')));
  main.appendChild(s);

  // 3b BTC (A50: only when the bot exports it)
  if (snap.market) {
    const b = snap.market.btc;
    s = panel('BTC', b ? `${b.as_of}, daily closes from ${b.daily_source === '1d' ? 'daily candles' : 'hourly candles'}` : '');
    if (b) {
      const ema = (span) => (b[`ema${span}`] === null
        ? `not enough history (${b.days} of ${b[`ema${span}_needs_days`]} days)`
        : `${fmt(b[`ema${span}`], 0)} (${b[`ema${span}_dist_pct`] >= 0 ? 'above' : 'below'}, ${signed(b[`ema${span}_dist_pct`], 2, ' %')})`);
      s.appendChild(kv([['price', fmt(b.price, 0)], ['1 h', signed(b.ret_1h, 2, ' %'), tone(b.ret_1h)], ['2 h', signed(b.ret_2h, 2, ' %'), tone(b.ret_2h)],
        ['6 h', signed(b.ret_6h, 2, ' %'), tone(b.ret_6h)], ['24 h', signed(b.ret_24h, 2, ' %'), tone(b.ret_24h)], ['7 d', signed(b.ret_7d, 2, ' %'), tone(b.ret_7d)],
        ['daily EMA50', ema(50), b.ema50 === null ? 'muted' : tone(b.ema50_dist_pct)], ['daily EMA200', ema(200), b.ema200 === null ? 'muted' : tone(b.ema200_dist_pct)]]));
    }
    unavailable(s, E, 'market');
    main.appendChild(s);
  }

  // 4 limits
  const l = snap.limits;
  s = panel('Limits');
  s.appendChild(kv([['daily limit blocked', l.daily_blocked ? 'YES (no new entries until 00:00 UTC)' : 'no', l.daily_blocked ? 'bad' : 'ok'],
    ['open / max', `${l.open_live} / ${l.max_open_live}`], ['risk per trade', fmt(l.risk_pct, 2, ' %')], ['leverage', fmt(l.max_leverage, 0, 'x')]]));
  main.appendChild(s);

  // 6 services
  const sv = snap.services;
  s = panel('Services');
  s.appendChild(kv([['bot: hourly cycle', age(sv.bot.cycle_age_s), sv.bot.cycle_age_s > 4500 ? 'bad' : ''],
    ['bot: SL watchdog tick', age(sv.bot.sl_tick_age_s), sv.bot.sl_tick_age_s > 120 ? 'bad' : ''], ['bot: uptime', age(sv.bot.uptime_s)]]));
  if (sv.checks) {
    s.appendChild(table([['name', 'check'], ['status', 'status'], ['last_ping_age_s', 'last ping', (r) => age(r.last_ping_age_s)]], sv.checks,
      (k, r) => (k === 'status' ? (r.status === 'up' ? 'ok' : r.status === 'down' ? 'bad' : 'warn') : '')));
  }
  unavailable(s, E, 'healthchecks');
  const rc = sv.reconciler;
  s.appendChild(kv([['reconciler', rc ? `${rc.at} UTC: crit ${rc.crit}, warn ${rc.warn}, info ${rc.info}, weight ${rc.weight}${rc.ok ? '' : ' (read failed)'}` : 'no run yet',
    rc && rc.crit ? 'bad' : rc && rc.warn ? 'warn' : '']]));
  main.appendChild(s);

  // 7 models
  const m = snap.models;
  s = panel('Models', m.live_version || '');
  const prog = (v, min, unit) => (r) => (r.role === 'live' || v(r) === null || v(r) === undefined ? '–' : `${v(r)} / ${min(r)} ${unit}`);
  const met = (r) => r.role === 'shadow' && r.days !== null && r.days >= r.min_days && r.trades_window !== null && r.trades_window >= r.min_trades;
  s.appendChild(table([['id', 'book'], ['role', 'role', (r) => badge(r.role === 'live' ? 'green' : 'yellow', r.role === 'live' ? 'LIVE: trades real money' : 'SHADOW: paper only')],
    ['days', 'days in shadow (min)', prog((r) => r.days, (r) => r.min_days, 'days')], ['trades_window', 'trades in shadow (min)', prog((r) => r.trades_window, (r) => r.min_trades, 'trades')],
    ['feed', 'feed'], ['n', 'n'], ['mean_R', 'mean R', (r) => signed(r.mean_R, 3)],
    ['win', 'win', (r) => (r.win === null ? '–' : `${Math.round(r.win * 100)} %`)], ['rate', 'rate', (r) => (r.rate === null ? '–' : `${(r.rate * 100).toFixed(1)} %`)],
    ['open', 'open'], ['agree', 'members agree (24h)', (r) => (r.agree === null || r.agree === undefined ? '–' : `${Math.round(r.agree * 100)} % (${r.agree24 === null || r.agree24 === undefined ? '–' : Math.round(r.agree24 * 100) + ' %'})`)],
    ['gaps', 'gaps'], ['drift', 'drift', (r) => (r.drift ? 'DRIFT' : '')]], m.books,
  (k, r) => (k === 'mean_R' ? tone(r.mean_R) : k === 'drift' && r.drift ? 'bad' : (k === 'days' || k === 'trades_window') && met(r) ? 'ok' : '')));
  main.appendChild(s);

  // 5 flags
  s = panel('Flags', `${snap.flags.filter((f) => f.value === 'true').length} on`);
  s.appendChild(table([['name', 'flag'], ['value', 'value'], ['source', 'source']], snap.flags, (k, r) => (k === 'value' && r.value === 'true' ? 'ok' : '')));
  main.appendChild(s);

  // 9 research
  const r = snap.research;
  s = panel('Research', `N_trials ${r.n_trials}`);
  const sCls = (x) => classify(x.status, x.verdict);
  s.appendChild(summaryLine(r.studies, sCls));
  s.appendChild(table([['id', 'id'], ['title', 'title', null, 'wrap'], ['status', 'status', (x) => badge(sCls(x), x.status)], ['verdict', 'verdict', null, 'wrap'], ['decided', 'decided'],
    ['next_step', 'next', null, 'wrap']], r.studies));
  unavailable(s, E, 'studies');
  s.appendChild($('h2', null, 'trial ledger'));
  const lCls = (x) => classify(x.status, x.status);                       // the ledger's status text IS its verdict
  s.appendChild(summaryLine(r.ledger, lCls));
  s.appendChild(table([['id', 'id'], ['family', 'family'], ['date', 'date'], ['status', 'status', (x) => badge(lCls(x), x.status), 'wrap']], r.ledger));
  unavailable(s, E, 'ledger');
  main.appendChild(s);

  // 10 brain
  s = panel('Brain: queue and proposals');
  const bCls = (x) => classify(x.status, '', x.needs_ahmed);
  s.appendChild(summaryLine(snap.brain, bCls));
  s.appendChild(table([['id', 'id'], ['kind', 'kind'], ['title', 'title', null, 'wrap'], ['priority', 'prio'], ['status', 'status', (x) => badge(bCls(x), x.status)], ['eta', 'eta'],
    ['needs_ahmed', 'Ahmed?']], snap.brain, (k, row) => (k === 'needs_ahmed' && row.needs_ahmed === 'yes' ? 'warn' : '')));
  unavailable(s, E, 'brain');
  main.appendChild(s);

  // 11 calendar
  const today = (snap.generated_at || '').slice(0, 10);
  s = panel('Decisions + calendar');
  s.appendChild(table([['date', 'date'], ['item', 'item', null, 'wrap'], ['owner', 'owner'], ['status', 'status']], snap.calendar,
    (k, row) => (row.status !== 'DONE' && row.date < today ? 'bad' : row.status === 'DONE' ? 'muted' : '')));
  unavailable(s, E, 'calendar');
  main.appendChild(s);

  // 12 cost
  s = panel('Cost (USD / month)');
  s.appendChild(table([['month', 'month'], ['service', 'service'], ['usd', 'USD'], ['source', 'source', null, 'wrap']], snap.costs));
  unavailable(s, E, 'costs');
  main.appendChild(s);
}

async function load() {
  const banner = document.getElementById('banner');
  try {
    const r = await fetch('/api/status', { cache: 'no-store', credentials: 'same-origin' });
    if (!r.ok) {
      banner.className = 'banner bad';
      banner.textContent = `Cannot load the snapshot (HTTP ${r.status}).`;
      return;
    }
    render(await r.json());
  } catch (e) {
    banner.className = 'banner bad';
    banner.textContent = 'Cannot load the snapshot (network).';
  }
}

load();
setInterval(load, 60_000);
