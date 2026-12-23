// גרף למניה או למדד אחד. בלי i: תוך-יומי חי (נקודה לכל דקה, כולל טרום/אחרי מסחר), מטמון 30 שניות.
// עם i (1m 5m 15m 1h 4h 1d 1w 1mo): נרות של המסחר הרגיל, עד 140 אחרונים (120 בגרף ועוד 20 לממוצע הנע).
import { SYM, chart, candles, CANDLE_IV, json } from "../../lib/yahoo.js";
const TTL = { "1m": 30, "5m": 60, "15m": 120, "1h": 300, "4h": 600, "1d": 600, "1w": 3600, "1mo": 3600, "6mo": 900, "1y": 900, "3y": 3600, "ytd": 900 };
export async function onRequest(ctx) {
  const url = new URL(ctx.request.url), s = url.searchParams.get("s") || "", i = url.searchParams.get("i") || "";
  if (!/^[A-Z0-9.^=-]{1,12}$/.test(s)) return json({ error: "bad symbol" }, 60);
  if (i && !CANDLE_IV.includes(i)) return json({ error: "bad interval" }, 60);
  const cache = caches.default, key = new Request(url.origin + "/api/chart?s=" + s + (i ? "&i=" + i : ""));
  const hit = await cache.match(key); if (hit) return hit;
  let q = null; try { q = i ? await candles(SYM[s] || s, i) : await chart(SYM[s] || s); } catch (e) {}
  const resp = json(q || { error: "no data" }, i ? TTL[i] : 30);
  if (q) ctx.waitUntil(cache.put(key, resp.clone()));
  return resp;
}
