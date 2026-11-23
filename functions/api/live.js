// Cloudflare Pages Function: מחירים חיים (כולל מסחר מוקדם/מאוחר וחוזים עתידיים) מיאהו פייננס. מטמון 60 שניות.
const SYM = { "000660": "000660.KS" };
const EXTRA = { "ES=F": "S&P 500 חוזים", "NQ=F": "נאסד״ק 100 חוזים", "YM=F": "דאו חוזים", "^VIX": "מדד הפחד", "CL=F": "נפט", "BTC-USD": "ביטקוין", "ILS=X": "דולר-שקל" };
async function quote(sym) {
  const u = `https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(sym)}?range=1d&interval=1m&includePrePost=true`;
  const r = await fetch(u, { headers: { "User-Agent": "Mozilla/5.0" }, cf: { cacheTtl: 30 } });
  if (!r.ok) return null;
  const j = await r.json(), res = j && j.chart && j.chart.result && j.chart.result[0];
  if (!res) return null;
  const m = res.meta, q = (res.indicators && res.indicators.quote && res.indicators.quote[0]) || {}, ts = res.timestamp || [];
  let last = m.regularMarketPrice, t = m.regularMarketTime;
  for (let i = ts.length - 1; i >= 0; i--) { const c = q.close && q.close[i]; if (typeof c === "number" && isFinite(c)) { if (ts[i] > t) { last = c; t = ts[i]; } break; } }
  const prev = m.chartPreviousClose || m.previousClose;
  if (!(typeof last === "number" && isFinite(last) && prev)) return null;
  const now = Date.now() / 1000, p = m.currentTradingPeriod || {};
  const session = p.regular && now >= p.regular.start && now < p.regular.end ? "מסחר" : p.pre && now >= p.pre.start && now < p.pre.end ? "טרום מסחר" : p.post && now >= p.post.start && now < p.post.end ? "אחרי מסחר" : "סגור";
  return { last: +last.toFixed(4), chg: +((last / prev - 1) * 100).toFixed(2), prev, t, session, cur: m.currency };
}
export async function onRequest(ctx) {
  const cache = caches.default, key = new Request(new URL(ctx.request.url).origin + "/api/live?v1");
  const hit = await cache.match(key); if (hit) return hit;
  const tick = (new URL(ctx.request.url).searchParams.get("t") || "").split(",").filter(x => /^[A-Z0-9.]{1,10}$/.test(x)).slice(0, 40);
  const out = { at: Math.floor(Date.now() / 1000), stocks: {}, markets: {} };
  await Promise.all([
    ...tick.map(async t => { try { const q = await quote(SYM[t] || t); if (q) out.stocks[t] = q; } catch (e) {} }),
    ...Object.keys(EXTRA).map(async s => { try { const q = await quote(s); if (q) out.markets[s] = Object.assign({ name: EXTRA[s] }, q); } catch (e) {} }),
  ]);
  const resp = new Response(JSON.stringify(out), { headers: { "content-type": "application/json; charset=utf-8", "cache-control": "public, max-age=60" } });
  if (Object.keys(out.stocks).length) ctx.waitUntil(cache.put(key, resp.clone()));
  return resp;
}
