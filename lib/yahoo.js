// עזר משותף: נתוני יאהו פייננס (גרף תוך-יומי כולל טרום/אחרי מסחר).
export const SYM = {};  // SK hynix נסחרת בנאסד״ק בסימול SKHY, בדולרים — אין עוד מיפוי סימול מיוחד
export async function chart(sym) {
  const u = `https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(sym)}?range=1d&interval=1m&includePrePost=true`;
  const r = await fetch(u, { headers: { "User-Agent": "Mozilla/5.0" } });
  if (!r.ok) return null;
  const j = await r.json(), res = j && j.chart && j.chart.result && j.chart.result[0];
  if (!res) return null;
  const m = res.meta, q = (res.indicators && res.indicators.quote && res.indicators.quote[0]) || {}, ts = res.timestamp || [];
  const pts = [];
  for (let i = 0; i < ts.length; i++) { const c = q.close && q.close[i]; if (typeof c === "number" && isFinite(c)) pts.push([ts[i], +c.toFixed(4)]); }
  let last = m.regularMarketPrice, t = m.regularMarketTime;
  if (pts.length && pts[pts.length - 1][0] > t) { last = pts[pts.length - 1][1]; t = pts[pts.length - 1][0]; }
  const prev = m.chartPreviousClose || m.previousClose;
  if (!(typeof last === "number" && isFinite(last) && prev)) return null;
  const now = Date.now() / 1000, p = m.currentTradingPeriod || {};
  const inP = x => x && now >= x.start && now < x.end;
  const session = inP(p.regular) ? "מסחר" : inP(p.pre) ? "טרום מסחר" : inP(p.post) ? "אחרי מסחר" : "סגור";
  const reg = m.regularMarketPrice, regT = m.regularMarketTime;
  // טרום/אחרי מסחר: השינוי נמדד מול סגירת המסחר הרגיל האחרונה (reg), לא מול הסגירה שלפניה (prev).
  // 02.12.2026: בלום הוצגה +9.94% בטרום מסחר במקום ‎−6.9%, כי הושוותה לסגירה של יומיים קודם.
  const ext = (session === "טרום מסחר" || session === "אחרי מסחר") && ok(reg) && pts.length && pts[pts.length - 1][0] > regT
    ? { last: pts[pts.length - 1][1], chg: +((pts[pts.length - 1][1] / reg - 1) * 100).toFixed(2), t: pts[pts.length - 1][0], session } : null;
  return { ext, last: +last.toFixed(4), chg: +((last / prev - 1) * 100).toFixed(2), prev, t, session, cur: m.currency, pts, open: p.regular && p.regular.start, close: p.regular && p.regular.end,
    // מחיר המסחר הרגיל והשינוי היומי מולו — זה מה שמוזן לכל המספרים באתר (טרום/אחרי מסחר מוצג רק בגרף החי ובטבלת "שוק חי")
    reg: ok(reg) ? +reg.toFixed(4) : null, rchg: ok(reg) ? +((reg / prev - 1) * 100).toFixed(2) : null, rt: m.regularMarketTime };
}
const ok = v => typeof v === "number" && isFinite(v) && v > 0;

// נרות לגרף לפי טווח זמן: [זמן (שניות), פתיחה, גבוה, נמוך, סגירה, מחזור]. המסחר הרגיל בלבד.
// ליאהו אין נר של 4 שעות — בונים אותו מנרות שעה, בתוך כל יום מסחר, מפתיחת המסחר.
const IV = { "1m": ["1m", "5d"], "5m": ["5m", "5d"], "15m": ["15m", "1mo"], "1h": ["60m", "3mo"], "4h": ["60m", "1y"], "1d": ["1d", "1y"], "1w": ["1wk", "5y"], "1mo": ["1mo", "10y"],
  // 23.12 (המשתמש): טווחים ארוכים — נרות יומיים/שבועיים עם היסטוריה מספיקה לממוצע 200 (הגרף מציג את הטווח, הממוצעים מחושבים על הכול)
  "6mo": ["1d", "2y"], "1y": ["1d", "2y"], "3y": ["1wk", "10y"], "ytd": ["1d", "2y"] };
const LONG = { "6mo": 1, "1y": 1, "3y": 1, "ytd": 1 };
export const CANDLE_IV = Object.keys(IV);
export function aggregate4h(rows, gmt) {
  const out = [], day0 = {};
  let key = null;
  for (const r of rows) {
    const day = Math.floor((r[0] + (gmt || 0)) / 86400);
    if (day0[day] === undefined) day0[day] = r[0];
    const k = day + ":" + Math.floor((r[0] - day0[day]) / 14400);
    if (k !== key) { out.push(r.slice()); key = k; continue; }
    const c = out[out.length - 1];
    c[2] = Math.max(c[2], r[2]); c[3] = Math.min(c[3], r[3]); c[4] = r[4]; c[5] = (c[5] || 0) + (r[5] || 0);
  }
  return out;
}
export async function candles(sym, iv, n = 140) {
  const c = IV[iv]; if (!c) return null;
  if (LONG[iv]) n = 800;
  const u = `https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(sym)}?range=${c[1]}&interval=${c[0]}&includePrePost=false`;
  const r = await fetch(u, { headers: { "User-Agent": "Mozilla/5.0" } });
  if (!r.ok) return null;
  const j = await r.json(), res = j && j.chart && j.chart.result && j.chart.result[0];
  if (!res) return null;
  const m = res.meta || {}, q = (res.indicators && res.indicators.quote && res.indicators.quote[0]) || {}, ts = res.timestamp || [];
  const k = m.currency === "ILA" ? 0.01 : 1;  // מניות תל אביב מתומחרות באגורות — לשקלים, כמו בשאר האתר
  let rows = [];
  for (let i = 0; i < ts.length; i++) {
    const o = q.open && q.open[i], h = q.high && q.high[i], l = q.low && q.low[i], cl = q.close && q.close[i], v = q.volume && q.volume[i];
    if (![o, h, l, cl].every(ok) || h < l) continue;
    rows.push([ts[i], +(o * k).toFixed(4), +(h * k).toFixed(4), +(l * k).toFixed(4), +(cl * k).toFixed(4), typeof v === "number" && isFinite(v) ? v : 0]);
  }
  if (iv === "4h") rows = aggregate4h(rows, m.gmtoffset);
  if (!rows.length) return null;
  return { iv, cur: m.currency === "ILA" ? "ILS" : m.currency, t: m.regularMarketTime, rows: rows.slice(-n) };
}
// בקשה מרוכזת: עד 20 סימולים בבקשה אחת (מחיר המסחר הרגיל וסגירה קודמת). מדדים, מטבעות, תשואות וסחורות.
export async function spark(symbols) {
  const out = {};
  for (let i = 0; i < symbols.length; i += 20) {
    const part = symbols.slice(i, i + 20);
    const u = `https://query1.finance.yahoo.com/v7/finance/spark?symbols=${part.map(encodeURIComponent).join(",")}&range=1d&interval=5m`;
    try {
      const r = await fetch(u, { headers: { "User-Agent": "Mozilla/5.0" } });
      if (!r.ok) continue;
      const j = await r.json();
      for (const x of (j && j.spark && j.spark.result) || []) {
        const m = x && x.response && x.response[0] && x.response[0].meta;
        if (!m) continue;
        const last = m.regularMarketPrice, prev = m.chartPreviousClose || m.previousClose;
        if (ok(last) && ok(prev)) out[x.symbol] = { last: +last.toFixed(4), chg: +((last / prev - 1) * 100).toFixed(2), prev, t: m.regularMarketTime, cur: m.currency };
      }
    } catch (e) {}
  }
  return out;
}
export function json(obj, maxAge) {
  return new Response(JSON.stringify(obj), { headers: { "content-type": "application/json; charset=utf-8", "cache-control": `public, max-age=${maxAge}` } });
}
