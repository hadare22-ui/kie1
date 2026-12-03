// בדיקת השכבה החיה: האתר המלא (dist/) מול שרת מקומי עם api/live מדומה.
// מקרים: מחיר תקין (מוצג), קפיצה של 100% (נפסל — נשארת הסגירה), מניה חסרה (נשארת הסגירה), שאיבה שנכשלה (נשארת הסגירה),
// הפס העליון מהשאיבה החיה, ואין שגיאות JS. שימוש: node tests/live_test.js dist   → "LIVE OK" או "LIVE FAIL n"
const { chromium } = require('playwright');
const http = require('http'), fs = require('fs'), path = require('path');
const ROOT = path.resolve(process.argv[2] || 'dist');
const stocks = JSON.parse(fs.readFileSync(path.join(ROOT, 'data/stocks.json'), 'utf8')).tickers;
const T = Object.keys(stocks), OK_T = T.find(t => t === 'NVDA') || T[0], JUMP = T.find(t => t !== OK_T), GONE = T.find(t => t !== OK_T && t !== JUMP);
const now = Math.floor(Date.now() / 1000);
// מניות ישראל (data/israel.json, בשקלים): IL_OK מתעדכנת חי, IL_JUMP קופצת 100% — נפסלת ונשארת הסגירה
const ilPath = path.join(ROOT, 'data/israel.json'), IL = fs.existsSync(ilPath) ? JSON.parse(fs.readFileSync(ilPath, 'utf8')).tickers : {};
const IL_OK = IL.LUMI ? 'LUMI' : Object.keys(IL)[0], IL_JUMP = Object.keys(IL).find(t => t !== IL_OK);
function ilFeed() { const o = {}; for (const t of [IL_OK, IL_JUMP]) { if (!t) continue; const c = IL[t].px.last, l = t === IL_JUMP ? c * 2 : +(c * 1.0123).toFixed(4); o[t] = { last: l, chg: +((l / c - 1) * 100).toFixed(2), prev: c, t: now, cur: 'ILS' }; } return o; }
function feed() {
  const s = {};
  for (const t of T) {
    if (t === GONE) continue;
    const c = stocks[t].px.last, reg = t === JUMP ? c * 2 : +(c * 1.0123).toFixed(4);
    s[t] = { last: reg, chg: +((reg / c - 1) * 100).toFixed(2), reg, rchg: +((reg / c - 1) * 100).toFixed(2), prev: c, t: now, rt: now, session: 'מסחר', cur: t === '000660' ? 'KRW' : 'USD' };
    if (t === OK_T) Object.assign(s[t], { session: 'טרום מסחר', ext: { last: +(reg * 0.97).toFixed(2), chg: -3, t: now, session: 'טרום מסחר' } });
  }
  return { at: now, stocks: s, il: ilFeed(),
    indices: [{ reg: 'ארה״ב', s: '^GSPC', name: 'S&P 500', last: 7512.34, chg: 1.46, prev: 7404.2, t: now, cur: 'USD' },
      { reg: 'ארה״ב', s: 'ES=F', name: 'S&P 500 חוזים', last: TICK ? 7530 : 7520, chg: 0.5, prev: 7482.6, t: now, cur: 'USD' }],
    extra: { '^TNX': { name: 'תשואה 10 שנים', last: 5.1, chg: 0.99, prev: 5.05, t: now }, 'ILS=X': { name: 'דולר-שקל', last: 3.2611, chg: 0.1, prev: 3.258, t: now } } };
}
let MODE = 'ok', TICK = 0;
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
  const shown = await p.evaluate(v => f2(v), live); // אותה פונקציית עיצוב של האתר (מעל 100$ — ספרה עשרונית אחת)
  if (!tape.includes(shown)) fail(`פס המניות לא מציג מחיר חי ל-${OK_T}: ${tape}`);
  const row = t => p.$$eval('#pf table.rt tbody tr', (rs, t) => (rs.find(r => r.innerText.startsWith(t)) || {}).innerText || '', t);
  if (!(await row(OK_T)).includes(fmt(live))) fail(`טבלת התיק לא מציגה מחיר חי ל-${OK_T}`);
  const rj = await row(JUMP);
  if (rj.includes(fmt(stocks[JUMP].px.last * 2))) fail(`קפיצה של 100% ב-${JUMP} הוצגה`);
  if (!rj.includes(fmt(stocks[JUMP].px.last))) fail(`${JUMP}: לא נשארה הסגירה אחרי פסילה`);
  if (!(await row(GONE)).includes(fmt(stocks[GONE].px.last))) fail(`${GONE}: חסר בשאיבה ולא נשארה הסגירה`);
  const th = await p.$eval('#pf table.rt thead', e => e.innerText);
  if (!th.includes('מחיר')) fail('כותרת העמודה לא התחלפה ל"מחיר"');
  // פס עליון: נע (שני עותקים + אנימציה), כולל חוזים, ומתעדכן במקום בלי לבנות מחדש
  const bar = await p.evaluate(() => { const i = document.querySelector('#status .st-in'); return i ? { n: i.querySelectorAll('span[data-k="חוזי S&P 500"]').length, anim: getComputedStyle(i).animationName } : null; });
  if (!bar || bar.n !== 2) fail('הפס העליון אינו פס נע עם החוזים: ' + JSON.stringify(bar));
  else if (bar.anim === 'none') fail('הפס העליון לא זז');
  const el0 = await p.evaluateHandle(() => document.querySelector('#status .st-in'));
  TICK = 1; await p.evaluate(() => { window.LIVE_DATA = null; return window.LIVE_PULL(); }); await p.waitForTimeout(400);
  const upd = await p.evaluate(e => ({ same: document.querySelector('#status .st-in') === e, txt: document.getElementById('status').innerText }), el0);
  if (!upd.txt.includes('7,530.00')) fail('הפס העליון לא התעדכן אחרי שאיבה נוספת');
  if (!upd.same) fail('הפס העליון נבנה מחדש (הגלילה מתחילה מההתחלה)');
  // טבלת "שוק חי": המחיר הראשי הוא המסחר הרגיל; טרום מסחר בנפרד, מול סגירת המסחר הרגיל
  await p.waitForSelector('#lv-board table', { timeout: 10000 }).catch(() => fail('טבלת שוק חי לא נטענה'));
  const brd = await p.$$eval('#lv-board tr', (rs, t) => (rs.find(r => r.innerText.startsWith(t)) || {}).innerText || '', OK_T);
  if (!brd.includes(fmt(live))) fail('שוק חי: המחיר הראשי אינו מחיר המסחר הרגיל: ' + brd.replace(/\s+/g, ' '));
  if (!brd.includes('טרום מסחר') || !brd.includes('-3.00%')) fail('שוק חי: מחיר טרום המסחר והשינוי שלו חסרים: ' + brd.replace(/\s+/g, ' '));
  if (errs.length) fail('JS: ' + errs.slice(0, 3).join(' | '));
  await p.close();
  // 2. עמוד חברה
  ({ p, errs } = await open('#co-' + OK_T.toLowerCase()));
  await p.waitForFunction(() => document.documentElement.getAttribute('data-live'), null, { timeout: 15000 }).catch(() => fail('השכבה החיה לא רצה בעמוד חברה'));
  await p.waitForTimeout(300);
  const pb = await p.$eval('.pbox', e => e.innerText).catch(() => '');
  const pbShown = await p.evaluate(v => f2(v), live); // אותה פונקציית עיצוב של האתר
  if (!pb.includes(pbShown) || !pb.includes('מסחר')) fail('ראש עמוד החברה לא מציג מחיר חי: ' + pb);
  if ((await p.$$('.pbox')).length !== 1) fail('כפילות בראש עמוד החברה');
  if (errs.length) fail('JS: ' + errs.slice(0, 3).join(' | '));
  await p.close();
  // אפליקציה: כרום מוצא את קובץ האפליקציה ואת הלוגו (02.12.2026: הקישורים היו ב-body — האפליקציה הותקנה עם "F" במקום הלוגו)
  ({ p, errs } = await open('#home'));
  const cdp = await p.context().newCDPSession(p);
  const man = await cdp.send('Page.getAppManifest');
  const icons = (JSON.parse(man.data || '{}').icons || []).map(i => i.src);
  if (!man.url) fail('כרום לא מוצא את קובץ האפליקציה (manifest)');
  if (!icons.some(s => /512/.test(s)) || !icons.some(s => /maskable/.test(s))) fail('אין לוגו 512 / maskable בקובץ האפליקציה: ' + icons.join(','));
  for (const s of icons) { const st = await p.evaluate(u => fetch(u).then(r => r.status + ' ' + r.headers.get('content-type')), new URL(s, man.url).href); if (!st.startsWith('200 image/png')) fail('לוגו לא נטען: ' + s + ' ' + st); }
  const inHead = await p.evaluate(() => ['link[rel=manifest]', 'link[rel=apple-touch-icon]', 'link[rel=icon]'].every(q => { const e = document.querySelector(q); return e && e.parentNode === document.head; }));
  if (!inHead) fail('קישורי האפליקציה והלוגו אינם ב-head (ספארי וכרום מתעלמים מהם)');
  await p.close();
  // כרטיס "מחיר מניה" בסקירה: מהנתונים החיים, לא מהטקסט השבועי (02.12.2026: סאנדיסק 79.27$ מ-20.11, מיקרוסופט 490.82$ מ-30.11)
  for (const [t, ok] of [['SNDK', true], [JUMP, false]]) {
    if (!stocks[t]) continue;
    ({ p, errs } = await open('#co-' + t.toLowerCase()));
    await p.waitForFunction(() => document.documentElement.getAttribute('data-live'), null, { timeout: 15000 }).catch(() => {});
    await p.waitForTimeout(400);
    const tile = await p.$eval('.kpi-px', e => e.innerText).catch(() => null);
    if (tile !== null) {
      const want = await p.evaluate(v => f2(v), ok ? +(stocks[t].px.last * 1.0123).toFixed(4) : stocks[t].px.last);
      if (!tile.includes(want)) fail(`כרטיס מחיר המניה של ${t} אינו המחיר ${ok ? 'החי' : 'האחרון התקין'} (${want}): ${tile.replace(/\s+/g, ' ')}`);
    } else if (t === 'SNDK') fail('אין כרטיס מחיר מניה בעמוד של סאנדיסק');
    if (errs.length) fail('JS: ' + errs.slice(0, 3).join(' | '));
    await p.close();
  }
  // עמוד ישראל: מחיר חי של מניה ישראלית בטבלה ובעמוד המניה (בשקלים); קפיצה של 100% נפסלת
  if (IL_OK) {
    ({ p, errs } = await open('#israel'));
    await p.waitForFunction(() => document.documentElement.getAttribute('data-live'), null, { timeout: 15000 }).catch(() => fail('השכבה החיה לא רצה בעמוד ישראל'));
    await p.waitForTimeout(400);
    const ilRow = t => p.$$eval('#il-st tbody tr', (rs, t) => (rs.find(r => r.innerText.trim().startsWith(t)) || {}).innerText || '', t);
    const want = await p.evaluate(v => f2(v), +(IL[IL_OK].px.last * 1.0123).toFixed(4));
    const r1 = await ilRow(IL_OK);
    if (!r1.includes(want + '\u00a0₪') && !r1.includes(want + ' ₪')) fail(`עמוד ישראל: ${IL_OK} לא מציגה מחיר חי בשקלים (${want}): ${r1.replace(/\s+/g, ' ')}`);
    if (IL_JUMP) { const r2 = await ilRow(IL_JUMP), keep = await p.evaluate(v => f2(v), IL[IL_JUMP].px.last); if (!r2.includes(keep)) fail(`עמוד ישראל: ${IL_JUMP} — קפיצה של 100% לא נפסלה: ${r2.replace(/\s+/g, ' ')}`); }
    if (errs.length) fail('JS: ' + errs.slice(0, 3).join(' | '));
    await p.close();
    ({ p, errs } = await open('#il-' + IL_OK.toLowerCase()));
    await p.waitForFunction(() => document.documentElement.getAttribute('data-live'), null, { timeout: 15000 }).catch(() => {});
    await p.waitForTimeout(400);
    const pbI = await p.$eval('.pbox', e => e.innerText).catch(() => '');
    if (!pbI.includes(want) || !pbI.includes('מסחר')) fail('עמוד מניה ישראלית: תיבת המחיר אינה חיה: ' + pbI.replace(/\s+/g, ' '));
    if (errs.length) fail('JS: ' + errs.slice(0, 3).join(' | '));
    await p.close();
  }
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
