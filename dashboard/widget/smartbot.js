// Smart Bot - iPhone widget for Scriptable (A70). Read-only. No secret is stored in this file:
// run the script once inside Scriptable and it asks for the Cloudflare Access service token, then keeps it in the iOS Keychain.
const URL_API = 'https://smartbot-dash.pages.dev/api/widget';
const K_ID = 'smartbot_cf_id';
const K_SECRET = 'smartbot_cf_secret';

const C = { bg: new Color('#0f1720'), text: Color.white(), dim: new Color('#8b98a5'), green: new Color('#3ddc84'), red: new Color('#ff6b6b'), amber: new Color('#ffb020') };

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
  if (!hasToken()) return { error: 'افتح السكريبت في Scriptable وادخل التوكن' };
  const r = new Request(URL_API);
  r.headers = { 'CF-Access-Client-Id': Keychain.get(K_ID), 'CF-Access-Client-Secret': Keychain.get(K_SECRET) };
  r.timeoutInterval = 15;
  r.onRedirect = () => null; // never follow the token to another address
  try {
    const d = await r.loadJSON();
    if (d && d.widget) return d;
    return { error: (d && d.error) || 'رد غير متوقع' };
  } catch (e) {
    const code = r.response && r.response.statusCode;
    if (code === 401 || code === 403 || code === 302) return { error: 'التوكن مرفوض', rejected: true };
    return { error: 'مفيش اتصال' };
  }
}

const has = (x) => x !== null && x !== undefined;
const money = (x) => (has(x) ? `${x.toFixed(2)}$` : '؟');
const signed = (x, unit) => (has(x) ? `${x > 0 ? '+' : ''}${x.toFixed(2)}${unit}` : '؟');
const color = (x) => (!has(x) || x === 0 ? C.text : x > 0 ? C.green : C.red);
const short = (s) => s.replace('USDT', '');

function line(w, text, col, size, bold) {
  const t = w.addText(text);
  if (col) t.textColor = col;
  t.font = bold ? Font.boldSystemFont(size) : Font.systemFont(size);
  t.lineLimit = 1;
  t.minimumScaleFactor = 0.6;
  return t;
}

function position(w, p, long) {
  const noSl = p.sl_on_exchange === 'no';
  const sl = p.sl_on_exchange === 'yes' ? 'SL✓' : noSl ? 'SL✗' : 'SL؟';
  const tp = p.tp_of ? `TP ${p.tp_hit}/${p.tp_of}` : 'TP ؟';
  line(w, `${p.side === 'LONG' ? '▲' : '▼'} ${short(p.symbol)}  ${signed(p.upnl_usd, '$')}  ${signed(p.R, 'R')}`, noSl ? C.amber : color(p.upnl_usd), 12, true);
  if (long) line(w, `   ${has(p.age_h) ? Math.round(p.age_h) : '؟'}h · ${sl} · ${tp}`, noSl ? C.amber : C.dim, 10);
}

function build(d, family) {
  const w = new ListWidget();
  w.refreshAfterDate = new Date(Date.now() + 5 * 60 * 1000);
  const lock = family === 'accessoryRectangular';
  if (!lock) w.backgroundColor = C.bg;
  if (d.error) {
    line(w, 'Smart Bot', lock ? null : C.dim, 11, true);
    line(w, d.error, lock ? null : C.amber, 11);
    return w;
  }
  const x = d.widget;
  const pos = x.positions || [];
  const noSl = pos.filter((p) => p.sl_on_exchange === 'no').length;
  const age = has(d.age_s) ? Math.round(d.age_s / 60) : '؟';
  if (lock) {
    line(w, `${money(x.equity)} · ${signed(x.today_R, 'R')}`, null, 14, true);
    line(w, pos.length ? pos.slice(0, 3).map((p) => `${short(p.symbol)} ${signed(p.R, 'R')}`).join(' · ') : 'مفيش صفقات', null, 11);
    line(w, noSl ? `⚠️ ${noSl} بدون SL` : d.stale ? `⚠️ بيانات قديمة ${age}د` : `مفتوحة ${pos.length}`, null, 11);
    return w;
  }
  line(w, `الرصيد ${money(x.balance)}`, C.text, family === 'small' ? 15 : 17, true);
  line(w, `البداية ${money(x.baseline)} · النهارده ${signed(x.today_R, 'R')}`, color(x.today_R), 11);
  w.addSpacer(4);
  const max = family === 'large' ? 8 : 3;
  if (!pos.length) line(w, 'مفيش صفقات مفتوحة', C.dim, 12);
  pos.slice(0, max).forEach((p) => position(w, p, family === 'large'));
  if (pos.length > max) line(w, `+${pos.length - max} كمان`, C.dim, 10);
  w.addSpacer();
  line(w, noSl ? `⚠️ ${noSl} صفقة بدون SL على المنصة` : d.stale ? `⚠️ بيانات قديمة (${age} د)` : `من ${age} د`, noSl || d.stale ? C.amber : C.dim, 10);
  return w;
}

const inWidget = config.runsInWidget || config.runsInAccessoryWidget;
if (!inWidget && !hasToken()) await askToken();
let data = await load();
if (!inWidget && data.rejected && (await askToken())) data = await load(); // a wrong or rotated token can be entered again
const widget = build(data, config.widgetFamily || 'large');
if (inWidget) Script.setWidget(widget);
else await widget.presentLarge();
Script.complete();
