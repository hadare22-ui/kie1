// lib/yahoo.js בלי רשת: מחיר המסחר הרגיל, השינוי היומי, וטרום/אחרי מסחר מול הסגירה הנכונה.
// 02.12.2026: בלום הוצגה +9.94% בטרום מסחר (מול הסגירה של 30.11) במקום ‎−6.9% (מול הסגירה של 01.12).
import { chart, spark, candles, aggregate4h } from "../lib/yahoo.js";
let bad = 0; const eq = (a, b, m) => { if (a !== b) { bad++; console.log("FAIL", m, "→", a, "≠", b); } };
const now = Math.floor(Date.now() / 1000);
function meta(o) { return { chart: { result: [{ meta: Object.assign({ currency: "USD", currentTradingPeriod: { pre: { start: now - 3600, end: now + 3600 }, regular: { start: now + 3600, end: now + 27000 }, post: { start: now + 27000, end: now + 40000 } } }, o.meta), timestamp: o.ts, indicators: { quote: [{ close: o.cl }] } }] } }; }
// יום מסחר אמריקאי: 7 נרות שעה מ-9:30 (14:30 UTC) — שני נרות של 4 שעות (9:30–13:30, 13:30–16:00)
const D0 = 1765895400, H = [0, 1, 2, 3, 4, 5, 6].map(i => D0 + i * 3600);
const fixtures = {
  CNDL: { chart: { result: [{ meta: { currency: "USD", gmtoffset: -18000, regularMarketTime: 1765900800 }, timestamp: H, indicators: { quote: [{ open: H.map((_, i) => 100 + i), high: H.map((_, i) => 102 + i), low: H.map((_, i) => 99 + i), close: H.map((_, i) => 101 + i), volume: H.map(() => 10) }] } }] } },
  ILST: { chart: { result: [{ meta: { currency: "ILA", gmtoffset: 7200 }, timestamp: [1765900800, 1765987200], indicators: { quote: [{ open: [7400, null], high: [7500, 7600], low: [7300, 7350], close: [7450, 7550], volume: [5, 6] }] } }] } },
  PRE: meta({ meta: { regularMarketPrice: 227.22, regularMarketTime: now - 50000, chartPreviousClose: 192.42 }, ts: [now - 60000, now - 50000, now - 600], cl: [200, 227.22, 212] }),
  OPEN: meta({ meta: { regularMarketPrice: 230, regularMarketTime: now - 60, chartPreviousClose: 227.22, currentTradingPeriod: { pre: { start: now - 30000, end: now - 9000 }, regular: { start: now - 9000, end: now + 9000 }, post: { start: now + 9000, end: now + 20000 } } }, ts: [now - 120, now - 60], cl: [229, 230] }),
  CLOSED: meta({ meta: { regularMarketPrice: 156.67, regularMarketTime: now - 50000, chartPreviousClose: 152.55, currentTradingPeriod: { pre: { start: now + 1000, end: now + 2000 }, regular: { start: now + 2000, end: now + 3000 }, post: { start: now + 3000, end: now + 4000 } } }, ts: [now - 50000], cl: [156.67] }),
};
globalThis.fetch = async u => {
  if (u.includes("/spark")) return { ok: true, json: async () => ({ spark: { result: [{ symbol: "^GSPC", response: [{ meta: { regularMarketPrice: 7404.2, chartPreviousClose: 7344.73, regularMarketTime: now } }] }, { symbol: "BAD", response: [{ meta: { regularMarketPrice: null } }] }] } }) };
  const s = decodeURIComponent(u.split("/chart/")[1].split("?")[0]);
  return fixtures[s] ? { ok: true, json: async () => fixtures[s] } : { ok: false };
};
const pre = await chart("PRE");
eq(pre.reg, 227.22, "טרום מסחר: מחיר המסחר הרגיל"); eq(pre.rchg, 18.09, "טרום מסחר: שינוי יומי של המסחר הרגיל");
eq(pre.ext && pre.ext.last, 212, "טרום מסחר: מחיר"); eq(pre.ext && pre.ext.chg, -6.7, "טרום מסחר: שינוי מול סגירת המסחר הרגיל");
const op = await chart("OPEN");
eq(op.reg, 230, "מסחר: מחיר"); eq(op.rchg, 1.22, "מסחר: שינוי יומי"); eq(op.ext, null, "מסחר: אין מחיר מחוץ למסחר");
const cl = await chart("CLOSED");
eq(cl.rchg, 2.7, "סגור: שינוי יומי"); eq(cl.ext, null, "סגור: אין מחיר מחוץ למסחר");
eq(await chart("MISSING"), null, "סימול שלא קיים");
const sp = await spark(["^GSPC", "BAD"]);
eq(sp["^GSPC"] && sp["^GSPC"].chg, 0.81, "בקשה מרוכזת: שינוי"); eq(sp.BAD, undefined, "בקשה מרוכזת: מחיר חסר נפסל");
console.log(bad ? "YAHOO FAIL " + bad : "YAHOO OK"); process.exit(bad ? 1 : 0);
