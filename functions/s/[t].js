// דף שיתוף: /s/<סימול> מחזיר HTML קטן עם תגיות Open Graph/Twitter (שם, סגירה, שווי הוגן ודירוג) ומעביר גולשים לעמוד המניה (#co-/#il-).
// סורקי תצוגה מקדימה (וואטסאפ, טלגרם, לינקדאין) מתעלמים מהחלק שאחרי #, לכן זה דף נפרד. הנתונים נשלפים מהאתר שפורס, באותו מקור.
const esc = s => String(s).replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const num = (v, sym) => { const a = Math.abs(v), d = a >= 100 ? 0 : a >= 10 ? 1 : 2; return (+v.toFixed(d)).toLocaleString("en-US") + sym; };
const getJson = async (origin, p) => { try { const r = await fetch(origin + p); return r.ok ? await r.json() : null; } catch (e) { return null; } };
export async function buildMeta(origin, tk, fetchJson = getJson) {
  const T0 = String(tk || "").toUpperCase(), T = T0 === "000660" ? "SKHY" : T0; // קישורי שיתוף ישנים של SK hynix
  const out = { title: "F4U · Finance for You", desc: "ניתוחים מעודכנים של מניות: שווי הוגן, דירוג ופוטנציאל", dest: "/", path: "/" };
  if (!/^[A-Z0-9]{1,10}$/.test(T)) return out;
  const val = await fetchJson(origin, "/data/valuation.json"), v = val && val.items && val.items[T];
  const il = v ? v.market === "il" : false;
  let name = null, date = null;
  if (il) { const d = await fetchJson(origin, "/data/israel.json"), s = d && d.tickers && d.tickers[T]; if (s) { name = s.he; date = s.pxDate; } }
  else { const [c, d] = await Promise.all([fetchJson(origin, `/content/companies/${T}.json`), fetchJson(origin, "/data/stocks.json")]); name = c && c.he; date = d && d.tickers && d.tickers[T] && d.tickers[T].pxDate; }
  if (!v && !name) return out;
  out.dest = `/#${il ? "il" : "co"}-${T.toLowerCase()}`; out.path = `/s/${T}`;
  out.title = `${name ? name + " (" + T + ")" : T} · F4U`;
  const sym = (v && v.sym) || (il ? "₪" : "$"), ok = x => typeof x === "number" && isFinite(x), parts = [];
  if (v && ok(v.price)) parts.push(`סגירה ${num(v.price, sym)}` + (date ? ` (${String(date).split(".").slice(0, 2).join(".")})` : ""));
  if (v && ok(v.fair)) parts.push(`שווי הוגן ${num(v.fair, sym)}` + (ok(v.upside) ? ` (${v.upside >= 0 ? "+" : "-"}${Math.round(Math.abs(v.upside))}%)` : ""));
  if (v && v.score && v.score.rating) parts.push(v.score.rating);
  if (parts.length) out.desc = parts.join(" · ");
  return out;
}
export function render(origin, m) {
  const url = origin + m.path, img = origin + "/og.png";
  return `<!doctype html><html lang="he" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>${esc(m.title)}</title><meta name="description" content="${esc(m.desc)}">
<meta property="og:type" content="website"><meta property="og:site_name" content="F4U"><meta property="og:locale" content="he_IL">
<meta property="og:title" content="${esc(m.title)}"><meta property="og:description" content="${esc(m.desc)}"><meta property="og:url" content="${esc(url)}">
<meta property="og:image" content="${img}"><meta property="og:image:width" content="1200"><meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image"><meta name="twitter:title" content="${esc(m.title)}"><meta name="twitter:description" content="${esc(m.desc)}"><meta name="twitter:image" content="${img}">
<link rel="canonical" href="${esc(url)}"><meta http-equiv="refresh" content="0;url=${esc(m.dest)}"></head>
<body><script>location.replace(${JSON.stringify(m.dest).replace(/</g, "\\u003c")});</script><p><a href="${esc(m.dest)}">מעבר לעמוד המניה</a></p></body></html>`;
}
export async function onRequest(ctx) {
  const origin = new URL(ctx.request.url).origin;
  const m = await buildMeta(origin, ctx.params && ctx.params.t);
  return new Response(render(origin, m), { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "public, max-age=300" } });
}
