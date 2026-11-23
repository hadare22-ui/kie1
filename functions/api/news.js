// Cloudflare Pages Function: מבזק חדשות ממקורות מוכרים (RSS), מסונן למניות התיק ולשווקים. מטמון 5 דקות.
const FEEDS = [
  ["יאהו פייננס", t => `https://feeds.finance.yahoo.com/rss/2.0/headline?s=${t}&region=US&lang=en-US`],
  ["CNBC", () => "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664"],
  ["מרקטוואץ'", () => "https://feeds.content.dowjones.io/public/rss/mw_topstories"],
  ["גלובס", () => "https://www.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=585"],
];
const dec = s => s.replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, "$1").replace(/&amp;/g, "&").replace(/&quot;/g, '"').replace(/&#39;|&apos;/g, "'").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/<[^>]+>/g, "").trim();
function parse(xml, src) {
  const items = [];
  for (const m of xml.matchAll(/<item[\s>][\s\S]*?<\/item>/g)) {
    const g = tag => { const x = m[0].match(new RegExp(`<${tag}[^>]*>([\\s\\S]*?)</${tag}>`)); return x ? dec(x[1]) : ""; };
    const title = g("title"), link = g("link"), d = Date.parse(g("pubDate"));
    if (title && /^https?:\/\//.test(link)) items.push({ title, link, src, t: isFinite(d) ? d : 0 });
  }
  return items;
}
export async function onRequest(ctx) {
  const cache = caches.default, key = new Request(new URL(ctx.request.url).origin + "/api/news?v1");
  const hit = await cache.match(key); if (hit) return hit;
  const tick = (new URL(ctx.request.url).searchParams.get("t") || "").split(",").filter(x => /^[A-Z]{1,6}$/.test(x)).slice(0, 30).join(",");
  const all = [];
  await Promise.all(FEEDS.map(async ([src, url]) => { try { const r = await fetch(url(tick), { headers: { "User-Agent": "Mozilla/5.0" } }); if (r.ok) all.push(...parse(await r.text(), src)); } catch (e) {} }));
  const seen = new Set(), items = all.filter(i => i.t > Date.now() - 48 * 3600e3).sort((a, b) => b.t - a.t).filter(i => !seen.has(i.title) && seen.add(i.title)).slice(0, 40);
  const resp = new Response(JSON.stringify({ at: Date.now(), items }), { headers: { "content-type": "application/json; charset=utf-8", "cache-control": "public, max-age=300" } });
  if (items.length) ctx.waitUntil(cache.put(key, resp.clone()));
  return resp;
}
