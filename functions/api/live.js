// מחירים חיים לכל האתר: מניות התיק, מדדים, מטבעות, תשואות אג"ח וסחורות. מטמון 30 שניות — ליאהו מגיעה לכל היותר בקשה אחת ל-30 שניות.
// מניות: גרף תוך-יומי לכל מניה (22 בקשות; כולל טרום/אחרי מסחר). מדדים ושאר הסימולים: בקשה מרוכזת אחת או שתיים.
// מגבלת Cloudflare: 50 בקשות. גם במקרה הגרוע (הבקשה המרוכזת נכשלת וחוזרים לבקשה לכל מדד) — 22 + 2 + 21 = 45.
import { SYM, chart, spark, json } from "../../lib/yahoo.js";
export const INDICES = [
  ["ארה״ב", "^GSPC", "S&P 500"], ["ארה״ב", "^IXIC", "נאסד״ק"], ["ארה״ב", "^DJI", "דאו ג׳ונס"], ["ארה״ב", "^RUT", "ראסל 2000"],
  ["ארה״ב", "^SOX", "מדד השבבים"], ["ארה״ב", "^VIX", "מדד הפחד"], ["ארה״ב", "ES=F", "S&P 500 חוזים"], ["ארה״ב", "NQ=F", "נאסד״ק 100 חוזים"],
  ["ישראל", "TA35.TA", "ת״א 35"], ["ישראל", "^TA125.TA", "ת״א 125"],
  ["אירופה", "^STOXX50E", "יורו סטוקס 50"], ["אירופה", "^GDAXI", "דאקס (גרמניה)"], ["אירופה", "^FCHI", "קאק 40 (צרפת)"], ["אירופה", "^FTSE", "פוטסי 100 (בריטניה)"], ["אירופה", "WIG20.WA", "WIG20 (פולין)"],
  ["אסיה", "^N225", "ניקיי (יפן)"], ["אסיה", "^KS11", "קוספי (קוריאה)"], ["אסיה", "^TWII", "טייווקס (טייוואן)"], ["אסיה", "000001.SS", "שנגחאי (סין)"], ["אסיה", "^HSI", "האנג סנג (הונג קונג)"], ["אסיה", "^NSEI", "ניפטי 50 (הודו)"],
];
// לא מוצגים בטבלת המדדים — משמשים את הפס העליון ועמודי האג"ח והאזורים
export const EXTRA = [
  ["^IRX", "תשואה 3 חודשים"], ["^FVX", "תשואה 5 שנים"], ["^TNX", "תשואה 10 שנים"], ["^TYX", "תשואה 30 שנה"],
  ["ILS=X", "דולר-שקל"], ["EURUSD=X", "אירו-דולר"], ["JPY=X", "דולר-ין"], ["KRW=X", "דולר-וון"], ["DX-Y.NYB", "מדד הדולר"],
  ["BTC-USD", "ביטקוין"], ["BZ=F", "נפט ברנט"], ["GC=F", "זהב"],
];
const slim = q => q && { ext: q.ext, last: q.last, chg: q.chg, reg: q.reg, rchg: q.rchg, prev: q.prev, t: q.t, rt: q.rt, session: q.session, cur: q.cur };
export async function onRequest(ctx) {
  const url = new URL(ctx.request.url), cache = caches.default, key = new Request(url.origin + "/api/live?v3");
  const hit = await cache.match(key); if (hit) return hit;
  const tick = (url.searchParams.get("t") || "").split(",").filter(x => /^[A-Z0-9.]{1,10}$/.test(x)).slice(0, 24);
  const out = { at: Math.floor(Date.now() / 1000), stocks: {}, indices: [], extra: {} };
  const syms = INDICES.map(x => x[1]).concat(EXTRA.map(x => x[0]));
  let sp = {};
  await Promise.all([
    ...tick.map(async t => { try { const q = slim(await chart(SYM[t] || t)); if (q) out.stocks[t] = q; } catch (e) {} }),
    (async () => { try { sp = await spark(syms); } catch (e) {} })(),
  ]);
  // גיבוי: מדד שלא חזר בבקשה המרוכזת — בקשה נפרדת (רק מדדים, כדי להישאר מתחת ל-50 בקשות)
  await Promise.all(INDICES.filter(x => !sp[x[1]]).map(async ([, s]) => { try { const q = slim(await chart(s)); if (q) sp[s] = q; } catch (e) {} }));
  INDICES.forEach(([reg, s, name]) => { if (sp[s]) out.indices.push(Object.assign({ reg, s, name }, sp[s])); });
  EXTRA.forEach(([s, name]) => { if (sp[s]) out.extra[s] = Object.assign({ name }, sp[s]); });
  const resp = json(out, 30);
  if (Object.keys(out.stocks).length) ctx.waitUntil(cache.put(key, resp.clone()));
  return resp;
}
