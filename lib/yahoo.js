// עזר משותף: נתוני יאהו פייננס (גרף תוך-יומי כולל טרום/אחרי מסחר).
export const SYM = { "000660": "000660.KS" };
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
  return { last: +last.toFixed(4), chg: +((last / prev - 1) * 100).toFixed(2), prev, t, session, cur: m.currency, pts, open: p.regular && p.regular.start, close: p.regular && p.regular.end };
}
export function json(obj, maxAge) {
  return new Response(JSON.stringify(obj), { headers: { "content-type": "application/json; charset=utf-8", "cache-control": `public, max-age=${maxAge}` } });
}
