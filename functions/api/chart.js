// גרף תוך-יומי חי למניה אחת (נקודה לכל דקה, כולל טרום/אחרי מסחר). מטמון 30 שניות.
import { SYM, chart, json } from "../../lib/yahoo.js";
export async function onRequest(ctx) {
  const url = new URL(ctx.request.url), s = url.searchParams.get("s") || "";
  if (!/^[A-Z0-9.^=-]{1,12}$/.test(s)) return json({ error: "bad symbol" }, 60);
  const cache = caches.default, key = new Request(url.origin + "/api/chart?s=" + s);
  const hit = await cache.match(key); if (hit) return hit;
  let q = null; try { q = await chart(SYM[s] || s); } catch (e) {}
  const resp = json(q || { error: "no data" }, 30);
  if (q) ctx.waitUntil(cache.put(key, resp.clone()));
  return resp;
}
