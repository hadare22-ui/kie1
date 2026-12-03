// עזר משותף: נתוני יאהו פייננס (גרף תוך-יומי כולל טרום/אחרי מסחר).
export const SYM = { "000660": "SKHY" };  // SK hynix — תעודת הסל בנאסד״ק, בדולרים (03.12.2026, לבקשת המשתמש)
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
