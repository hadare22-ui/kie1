// מחירים חיים: מניות התיק + מדדים מרכזיים (ארה"ב, ישראל, אירופה, אסיה). מטמון 30 שניות. 22 מניות + 23 מדדים = 45 בקשות (מגבלת Cloudflare: 50).
import { SYM, chart, json } from "../../lib/yahoo.js";
export const INDICES = [
  ["ארה״ב", "^GSPC", "S&P 500"], ["ארה״ב", "^IXIC", "נאסד״ק"], ["ארה״ב", "^DJI", "דאו ג׳ונס"], ["ארה״ב", "^RUT", "ראסל 2000"],
  ["ארה״ב", "^SOX", "מדד השבבים"], ["ארה״ב", "^VIX", "מדד הפחד"], ["ארה״ב", "^TNX", "אג״ח 10 שנים"], ["ארה״ב", "BTC-USD", "ביטקוין"], ["ארה״ב", "ES=F", "S&P 500 חוזים"], ["ארה״ב", "NQ=F", "נאסד״ק 100 חוזים"],
  ["ישראל", "TA35.TA", "ת״א 35"], ["ישראל", "^TA125.TA", "ת״א 125"],
  ["אירופה", "^STOXX50E", "יורו סטוקס 50"], ["אירופה", "^GDAXI", "דאקס (גרמניה)"], ["אירופה", "^FCHI", "קאק 40 (צרפת)"], ["אירופה", "^FTSE", "פוטסי 100 (בריטניה)"], ["אירופה", "WIG20.WA", "WIG20 (פולין)"],
  ["אסיה", "^N225", "ניקיי (יפן)"], ["אסיה", "^KS11", "קוספי (קוריאה)"], ["אסיה", "^TWII", "טייווקס (טייוואן)"], ["אסיה", "000001.SS", "שנגחאי (סין)"], ["אסיה", "^HSI", "האנג סנג (הונג קונג)"], ["אסיה", "^NSEI", "ניפטי 50 (הודו)"],
];
const slim = q => q && { last: q.last, chg: q.chg, t: q.t, session: q.session, cur: q.cur };
export async function onRequest(ctx) {
  const url = new URL(ctx.request.url), cache = caches.default, key = new Request(url.origin + "/api/live?v2");
  const hit = await cache.match(key); if (hit) return hit;
  const tick = (url.searchParams.get("t") || "").split(",").filter(x => /^[A-Z0-9.]{1,10}$/.test(x)).slice(0, 24);
  const out = { at: Math.floor(Date.now() / 1000), stocks: {}, indices: [] };
  await Promise.all([
    ...tick.map(async t => { try { const q = slim(await chart(SYM[t] || t)); if (q) out.stocks[t] = q; } catch (e) {} }),
    ...INDICES.map(async ([reg, s, name], i) => { try { const q = slim(await chart(s)); if (q) out.indices[i] = Object.assign({ reg, s, name }, q); } catch (e) {} }),
  ]);
  out.indices = out.indices.filter(Boolean);
  const resp = json(out, 30);
  if (Object.keys(out.stocks).length) ctx.waitUntil(cache.put(key, resp.clone()));
  return resp;
}
