// Smart Bot - iPhone widget for Scriptable (A70, design v2, English). Read-only. No secret is stored in this file:
// run the script once inside Scriptable and it asks for the Cloudflare Access service token, then keeps it in the iOS Keychain.
const URL_API = 'https://smartbot-dash.pages.dev/api/widget';
const K_ID = 'smartbot_cf_id';
const K_SECRET = 'smartbot_cf_secret';

const C = {
  bgTop: new Color('#131c2e'), bgBottom: new Color('#07090f'),
  card: new Color('#ffffff', 0.06), line: new Color('#ffffff', 0.08),
  text: Color.white(), dim: new Color('#8a96a8'), faint: new Color('#5c6678'),
  green: new Color('#34d399'), red: new Color('#f87171'), amber: new Color('#fbbf24'), blue: new Color('#60a5fa'),
};

const hasToken = () => Keychain.contains(K_ID) && Keychain.contains(K_SECRET);

async function askToken() {
  const a = new Alert();
  a.title = 'Smart Bot';
  a.message = 'Cloudflare Access service token';
  a.addTextField('Client ID', '');
  a.addSecureTextField('Client Secret', '');
  a.addAction('Save');
  a.addCancelAction('Cancel');
  if ((await a.presentAlert()) === -1) return false;
  const id = a.textFieldValue(0).trim();
  const sec = a.textFieldValue(1).trim();
  if (!id || !sec) return false;
  Keychain.set(K_ID, id);
  Keychain.set(K_SECRET, sec);
  return true;
}

async function load() {
  if (!hasToken()) return { error: 'Open in Scriptable and enter the token' };
  const r = new Request(URL_API);
  r.headers = { 'CF-Access-Client-Id': Keychain.get(K_ID), 'CF-Access-Client-Secret': Keychain.get(K_SECRET) };
  r.timeoutInterval = 15;
  r.onRedirect = () => null; // never follow the token to another address
  try {
    const d = await r.loadJSON();
    if (d && d.widget) return d;
    return { error: (d && d.error) || 'Unexpected reply' };
  } catch (e) {
    const code = r.response && r.response.statusCode;
    if (code === 401 || code === 403 || code === 302) return { error: 'Token rejected', rejected: true };
    return { error: 'No connection' };
  }
}

// ---------- helpers ----------
const has = (x) => x !== null && x !== undefined && !Number.isNaN(x);
const usd = (x) => (has(x) ? `$${x.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : '—');
const sUsd = (x) => (has(x) ? `${x >= 0 ? '+' : '−'}$${Math.abs(x).toFixed(2)}` : '—');
const sR = (x) => (has(x) ? `${x >= 0 ? '+' : '−'}${Math.abs(x).toFixed(2)}R` : '—');
const sPct = (x) => (has(x) ? `${x >= 0 ? '+' : '−'}${Math.abs(x).toFixed(1)}%` : '—');
const tone = (x) => (!has(x) || Math.abs(x) < 0.005 ? C.dim : x > 0 ? C.green : C.red);
const short = (s) => String(s || '?').replace(/USDT$/, '');
const ageText = (h) => (!has(h) ? '—' : h < 1 ? `${Math.max(1, Math.round(h * 60))}m` : `${Math.round(h)}h`);
const minsText = (s) => (!has(s) ? '?' : s < 90 ? 'just now' : `${Math.round(s / 60)}m ago`);

function txt(st, s, font, col, opts = {}) {
  const t = st.addText(s);
  t.font = font;
  if (col) t.textColor = col;
  t.lineLimit = 1;
  t.minimumScaleFactor = opts.scale || 0.7;
  if (opts.right) t.rightAlignText();
  return t;
}

function row(parent) {
  const s = parent.addStack();
  s.layoutHorizontally();
  s.centerAlignContent();
  return s;
}

function symbol(st, name, size, col) {
  const sf = SFSymbol.named(name);
  if (!sf) return;
  sf.applyFont(Font.systemFont(size));
  const im = st.addImage(sf.image);
  im.imageSize = new Size(size, size);
  im.tintColor = col;
}

function pill(parent, label, col) {
  const p = parent.addStack();
  p.setPadding(2, 6, 2, 6);
  p.cornerRadius = 6;
  p.backgroundColor = new Color(col.hex, 0.18);
  txt(p, label, Font.boldRoundedSystemFont(9), col);
  return p;
}

function dots(st, hit, of) {
  if (!has(of) || !of) return;
  let s = '';
  for (let i = 0; i < of; i++) s += i < (hit || 0) ? '●' : '○';
  txt(st, s, Font.systemFont(9), (hit || 0) > 0 ? C.green : C.faint);
}

// ---------- parts ----------
function header(w, x, d, off) {
  const h = row(w);
  symbol(h, 'chart.line.uptrend.xyaxis', 11, C.blue);
  h.addSpacer(4);
  txt(h, 'SMART BOT', Font.heavyRoundedSystemFont(10), C.dim);
  h.addSpacer();
  if (off) return pill(h, 'OFFLINE', C.amber);
  const warn = d.stale;
  pill(h, warn ? 'STALE' : (x.mode || 'LIVE').toUpperCase(), warn ? C.amber : C.green);
}

function hero(w, x, size) {
  const eq = has(x.equity) ? x.equity : x.balance;
  const chg = has(eq) && has(x.baseline) && x.baseline > 0 ? (eq / x.baseline - 1) * 100 : null;
  txt(w, usd(eq), Font.boldRoundedSystemFont(size), C.text, { scale: 0.5 });
  const r = row(w);
  txt(r, sPct(chg), Font.semiboldRoundedSystemFont(11), tone(chg));
  txt(r, '  since start', Font.mediumSystemFont(10), C.faint);
}

function todayBar(w, x, pos) {
  const r = row(w);
  const a = r.addStack();
  a.layoutVertically();
  txt(a, 'TODAY', Font.boldSystemFont(8), C.faint);
  txt(a, sR(x.today_R), Font.semiboldRoundedSystemFont(13), tone(x.today_R));
  r.addSpacer();
  const b = r.addStack();
  b.layoutVertically();
  txt(b, 'OPEN P/L', Font.boldSystemFont(8), C.faint);
  const sum = pos.reduce((t, p) => (has(p.upnl_usd) ? t + p.upnl_usd : t), 0);
  txt(b, pos.length ? sUsd(sum) : '—', Font.semiboldRoundedSystemFont(13), pos.length ? tone(sum) : C.dim);
  r.addSpacer();
  const c = r.addStack();
  c.layoutVertically();
  txt(c, 'TRADES', Font.boldSystemFont(8), C.faint);
  txt(c, `${pos.length}/5`, Font.semiboldRoundedSystemFont(13), C.text);
}

function position(parent, p, detail) {
  const noSl = p.sl_on_exchange === 'no';
  const card = parent.addStack();
  card.layoutVertically();
  card.setPadding(4, 8, 4, 8);
  card.cornerRadius = 10;
  card.backgroundColor = noSl ? new Color(C.amber.hex, 0.15) : C.card;
  const top = row(card);
  const long = p.side === 'LONG';
  pill(top, long ? 'L' : 'S', long ? C.green : C.red);
  top.addSpacer(6);
  txt(top, short(p.symbol), Font.boldRoundedSystemFont(13), C.text);
  top.addSpacer();
  txt(top, sUsd(p.upnl_usd), Font.semiboldRoundedSystemFont(13), tone(p.upnl_usd), { right: true });
  if (!detail) return;
  card.addSpacer(2);
  const bot = row(card);
  txt(bot, ageText(p.age_h), Font.mediumSystemFont(10), C.dim);
  bot.addSpacer(8);
  symbol(bot, noSl ? 'exclamationmark.shield.fill' : p.sl_on_exchange === 'yes' ? 'checkmark.shield.fill' : 'shield', 10, noSl ? C.amber : p.sl_on_exchange === 'yes' ? C.green : C.faint);
  txt(bot, noSl ? ' NO SL' : ' SL', Font.mediumSystemFont(10), noSl ? C.amber : C.dim);
  bot.addSpacer(8);
  txt(bot, 'TP ', Font.mediumSystemFont(10), C.dim);
  dots(bot, p.tp_hit, p.tp_of);
  bot.addSpacer();
  txt(bot, sR(p.R), Font.mediumRoundedSystemFont(10), tone(p.R), { right: true });
}

function footer(w, d, pos) {
  const noSl = pos.filter((p) => p.sl_on_exchange === 'no').length;
  const f = row(w);
  if (noSl) {
    symbol(f, 'exclamationmark.triangle.fill', 9, C.amber);
    txt(f, ` ${noSl} position(s) without SL`, Font.semiboldSystemFont(9), C.amber);
  } else {
    txt(f, `Updated ${minsText(d.age_s)}`, Font.mediumSystemFont(9), d.stale ? C.amber : C.faint);
  }
  f.addSpacer();
}

function errorView(w, d, lock) {
  if (!lock) header(w, {}, {}, true);
  w.addSpacer();
  txt(w, d.error, Font.semiboldSystemFont(12), lock ? null : C.amber);
  w.addSpacer();
}

// ---------- layouts ----------
function build(d, family) {
  const w = new ListWidget();
  w.refreshAfterDate = new Date(Date.now() + 5 * 60 * 1000);
  const lock = family.startsWith('accessory');
  if (!lock) {
    const g = new LinearGradient();
    g.colors = [C.bgTop, C.bgBottom];
    g.locations = [0, 1];
    g.startPoint = new Point(0, 0);
    g.endPoint = new Point(1, 1);
    w.backgroundGradient = g;
    w.setPadding(14, 14, 12, 14);
  }
  if (d.error) {
    errorView(w, d, lock);
    return w;
  }
  const x = d.widget;
  const pos = x.positions || [];
  const eq = has(x.equity) ? x.equity : x.balance;

  if (family === 'accessoryInline') {
    txt(w, `${usd(eq)} · ${sR(x.today_R)} · ${pos.length} open`, Font.systemFont(12));
    return w;
  }
  if (family === 'accessoryCircular') {
    w.addSpacer();
    txt(w, `${pos.length}`, Font.boldRoundedSystemFont(18), null).centerAlignText();
    txt(w, 'open', Font.systemFont(9), null).centerAlignText();
    w.addSpacer();
    return w;
  }
  if (lock) {
    txt(w, `${usd(eq)}`, Font.boldRoundedSystemFont(15), null);
    txt(w, `Today ${sR(x.today_R)} · ${pos.length}/5 open`, Font.mediumSystemFont(11), null);
    txt(w, pos.length ? pos.slice(0, 3).map((p) => `${short(p.symbol)} ${sR(p.R)}`).join(' · ') : 'No open trades', Font.systemFont(11), null);
    return w;
  }

  header(w, x, d);
  w.addSpacer(family === 'small' ? 6 : 8);

  if (family === 'small') {
    hero(w, x, 24);
    w.addSpacer();
    const r = row(w);
    const a = r.addStack();
    a.layoutVertically();
    txt(a, 'TODAY', Font.boldSystemFont(8), C.faint);
    txt(a, sR(x.today_R), Font.semiboldRoundedSystemFont(13), tone(x.today_R));
    r.addSpacer();
    const b = r.addStack();
    b.layoutVertically();
    txt(b, 'OPEN', Font.boldSystemFont(8), C.faint);
    txt(b, `${pos.length}/5`, Font.semiboldRoundedSystemFont(13), C.text, { right: true });
    return w;
  }

  if (family === 'medium') {
    const body = row(w);
    body.topAlignContent();
    const left = body.addStack();
    left.layoutVertically();
    left.size = new Size(120, 0);
    hero(left, x, 22);
    left.addSpacer(6);
    txt(left, 'TODAY', Font.boldSystemFont(8), C.faint);
    txt(left, sR(x.today_R), Font.semiboldRoundedSystemFont(13), tone(x.today_R));
    body.addSpacer(10);
    const right = body.addStack();
    right.layoutVertically();
    right.spacing = 4;
    if (!pos.length) txt(right, 'No open trades', Font.mediumSystemFont(12), C.dim);
    pos.slice(0, 3).forEach((p) => position(right, p, false));
    if (pos.length > 3) txt(right, `+${pos.length - 3} more`, Font.mediumSystemFont(9), C.dim);
    w.addSpacer();
    return w;
  }

  // large / extraLarge
  hero(w, x, 30);
  w.addSpacer(8);
  todayBar(w, x, pos);
  w.addSpacer(8);
  const list = w.addStack();
  list.layoutVertically();
  list.spacing = 5;
  if (!pos.length) {
    const e = row(list);
    e.addSpacer();
    txt(e, 'No open trades right now', Font.mediumSystemFont(12), C.dim);
    e.addSpacer();
  }
  pos.slice(0, 5).forEach((p) => position(list, p, true));
  if (pos.length > 5) txt(list, `+${pos.length - 5} more`, Font.mediumSystemFont(9), C.dim);
  w.addSpacer();
  footer(w, d, pos);
  return w;
}

const inWidget = config.runsInWidget || config.runsInAccessoryWidget;
if (!inWidget && !hasToken()) await askToken();
let data = await load();
if (!inWidget && data.rejected && (await askToken())) data = await load(); // a wrong or rotated token can be entered again
const fam = config.widgetFamily || 'large';
const widget = build(data, fam);
if (inWidget) Script.setWidget(widget);
else if (fam === 'small') await widget.presentSmall();
else if (fam === 'medium') await widget.presentMedium();
else await widget.presentLarge();
Script.complete();
