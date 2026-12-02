// בדיקת השכבה החיה: האתר המלא (dist/) מול שרת מקומי עם api/live מדומה.
// מקרים: מחיר תקין (מוצג), קפיצה של 100% (נפסל — נשארת הסגירה), מניה חסרה (נשארת הסגירה), שאיבה שנכשלה (נשארת הסגירה),
// הפס העליון מהשאיבה החיה, ואין שגיאות JS. שימוש: node tests/live_test.js dist   → "LIVE OK" או "LIVE FAIL n"
const { chromium } = require('playwright');
const http = require('http'), fs = require('fs'), path = require('path');
const ROOT = path.resolve(process.argv[2] || 'dist');
const stocks = JSON.parse(fs.readFileSync(path.join(ROOT, 'data/stocks.json'), 'utf8')).tickers;
const T = Object.keys(stocks), OK_T = T.find(t => t === 'NVDA') || T[0], JUMP = T.find(t => t !== OK_T), GONE = T.find(t => t !== OK_T && t !== JUMP);
const now = Math.floor(Date.now() / 1000);
function feed() {
  const s = {};
  for (const t of T) {
    if (t === GONE) continue;
    const c = stocks[t].px.last, reg = t === JUMP ? c * 2 : +(c * 1.0123).toFixed(4);
    s[t] = { last: reg, chg: +((reg / c - 1) * 100).toFixed(2), reg, rchg: +((reg / c - 1) * 100).toFixed(2), prev: c, t: now, rt: now, session: 'מסחר', cur: t === '000660' ? 'KRW' : 'USD' };
  }
  return { at: now, stocks: s,
    indices: [{ reg: 'ארה״ב', s: '^GSPC', name: 'S&P 500', last: 7512.34, chg: 1.46, prev: 7404.2, t: now, cur: 'USD' }],
    extra: { '^TNX': { name: 'תשואה 10 שנים', last: 5.1, chg: 0.99, prev: 5.05, t: now }, 'ILS=X': { name: 'דולר-שקל', last: 3.2611, chg: 0.1, prev: 3.258, t: now } } };
}
let MODE = 'ok';
const TYPES = { '.html': 'text/html; charset=utf-8', '.json': 'application/json', '.js': 'text/javascript', '.png': 'image/png', '.webmanifest': 'application/manifest+json' };
const srv = http.createServer((req, res) => {
  const u = new URL(req.url, 'http://x');
  if (u.pathname === '/api/live') {
    if (MODE === 'down') { res.writeHead(500); return res.end('down'); }
    res.writeHead(200, { 'content-type': 'application/json' }); return res.end(JSON.stringify(feed()));
  }
  if (u.pathname.startsWith('/api/')) { res.writeHead(200, { 'content-type': 'application/json' }); return res.end('{"error":"test"}'); }
  const f = path.join(ROOT, u.pathname === '/' ? 'index.html' : decodeURIComponent(u.pathname));
  if (!f.startsWith(ROOT) || !fs.existsSync(f) || fs.statSync(f).isDirectory()) { res.writeHead(404); return res.end(); }
  res.writeHead(200, { 'content-type': TYPES[path.extname(f)] || 'application/octet-stream' }); fs.createReadStream(f).pipe(res);
});
const fmt = v => v.toFixed(2);
(async () => {
  await new Promise(r => srv.listen(0, r));
  const base = `http://127.0.0.1:${srv.address().port}/`;
  const b = await chromium.launch(process.env.CHROME ? { executablePath: process.env.CHROME } : {});
  let bad = 0; const fail = m => { bad++; console.log('FAIL', m); };
  async function open(hash) {
    const p = await b.newPage({ viewport: { width: 1300, height: 900 } }); const errs = [];
    p.on('pageerror', e => errs.push(e.message));
    await p.route(/fonts\.(googleapis|gstatic)/, r => r.abort());
    await p.goto(base + hash);
    await p.waitForFunction(() => window.CHARTS && document.getElementById('tape'), null, { timeout: 20000 });
    return { p, errs };
  }
  // 1. שאיבה תקינה — דף הבית
  MODE = 'ok';
  let { p, errs } = await open('#home');
  await p.waitForFunction(() => document.documentElement.getAttribute('data-live'), null, { timeout: 15000 }).catch(() => fail('השכבה החיה לא רצה'));
  const live = +(stocks[OK_T].px.last * 1.0123).toFixed(4);
  const st = await p.$eval('#status', e => e.innerText);
  if (!st.includes('7,512.34')) fail('הפס העליון לא מציג את ה-S&P החי: ' + st.slice(0, 120));
  if (!st.includes('5.10%') || !st.includes('+5 נ״ב')) fail('תשואת 10 שנים חיה חסרה בפס');
  const tape = await p.$eval(`#tape a.tk[href="#co-${OK_T.toLowerCase()}"]`, e => e.innerText).catch(() => '');
  if (!tape.includes(String(+live.toFixed(2)))) fail(`פס המניות לא מציג מחיר חי ל-${OK_T}: ${tape}`);
  const row = t => p.$$eval('#pf table.rt tbody tr', (rs, t) => (rs.find(r => r.innerText.startsWith(t)) || {}).innerText || '', t);
  if (!(await row(OK_T)).includes(fmt(live))) fail(`טבלת התיק לא מציגה מחיר חי ל-${OK_T}`);
  const rj = await row(JUMP);
  if (rj.includes(fmt(stocks[JUMP].px.last * 2))) fail(`קפיצה של 100% ב-${JUMP} הוצגה`);
  if (!rj.includes(fmt(stocks[JUMP].px.last))) fail(`${JUMP}: לא נשארה הסגירה אחרי פסילה`);
  if (!(await row(GONE)).includes(fmt(stocks[GONE].px.last))) fail(`${GONE}: חסר בשאיבה ולא נשארה הסגירה`);
  const th = await p.$eval('#pf table.rt thead', e => e.innerText);
  if (!th.includes('מחיר')) fail('כותרת העמודה לא התחלפה ל"מחיר"');
  if (errs.length) fail('JS: ' + errs.slice(0, 3).join(' | '));
  await p.close();
  // 2. עמוד חברה
  ({ p, errs } = await open('#co-' + OK_T.toLowerCase()));
  await p.waitForFunction(() => document.documentElement.getAttribute('data-live'), null, { timeout: 15000 }).catch(() => fail('השכבה החיה לא רצה בעמוד חברה'));
  await p.waitForTimeout(300);
  const pb = await p.$eval('.pbox', e => e.innerText).catch(() => '');
  if (!pb.includes(fmt(live).replace(/\.?0+$/, '').slice(0, 5)) || !pb.includes('מסחר')) fail('ראש עמוד החברה לא מציג מחיר חי: ' + pb);
  if ((await p.$$('.pbox')).length !== 1) fail('כפילות בראש עמוד החברה');
  if (errs.length) fail('JS: ' + errs.slice(0, 3).join(' | '));
  await p.close();
  // 3. השאיבה נכשלה — הכול נשאר על הסגירה, בלי שגיאות
  MODE = 'down';
  ({ p, errs } = await open('#home'));
  await p.waitForTimeout(2500);
  if (!(await row(OK_T)).includes(fmt(stocks[OK_T].px.last))) fail('בכשל שאיבה לא מוצגת הסגירה');
  const th2 = await p.$eval('#pf table.rt thead', e => e.innerText);
  if (!th2.includes('סגירה')) fail('בכשל שאיבה הכותרת אינה "סגירה"');
  if (errs.length) fail('JS: ' + errs.slice(0, 3).join(' | '));
  await p.close();
  await b.close(); srv.close();
  console.log(bad ? 'LIVE FAIL ' + bad : 'LIVE OK');
  process.exit(bad ? 1 : 0);
})().catch(e => { console.log('LIVE FAIL', e.message); process.exit(1); });
