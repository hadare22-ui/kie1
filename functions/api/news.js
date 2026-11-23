// 10 החדשות הכלכליות החמות: כותרות מאתרי כלכלה מוכרים בעברית (RSS), דירוג לפי מספר המקורות שמדווחים על אותו נושא,
// טריות, וקשר למניות התיק. מטמון 10 דקות. ?debug=1 מחזיר כמה כותרות הגיעו מכל מקור.
const FEEDS = [
  ["גלובס", "https://www.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=2"],
  ["גלובס", "https://www.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=585"],
  ["כלכליסט", "https://www.calcalist.co.il/GeneralRSS/0,16335,L-8,00.xml"],
  ["ynet כלכלה", "https://www.ynet.co.il/Integration/StoryRss6.xml"],
  ["דה-מרקר", "https://www.themarker.com/srv/tm-rss"],
  ["ביזפורטל", "https://www.bizportal.co.il/rss/news"],
  ["מעריב עסקים", "https://www.maariv.co.il/Rss/RssFeedsKalkalaUmamon"],
  ["וואלה ביזנס", "https://rss.walla.co.il/feed/2"],
  ["CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114"],
  ["CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258"],
  ["MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_topstories"],
  ["MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_marketpulse"],
  ["Yahoo Finance", "https://finance.yahoo.com/news/rssindex"],
  ["Investing.com", "https://www.investing.com/rss/news_25.rss"],
];
const PORT_EN = ["Microsoft","Nvidia","Broadcom","TSMC","Taiwan Semi","Qualcomm","Constellation","Bloom Energy","Vertiv","SoFi","Robinhood","Ondas","SanDisk","SK Hynix","Micron","Alphabet","Google","Amazon","Palantir","Marvell","IBM","Anthropic","CoreWeave","Nebius","Fed ","Nasdaq","S&P 500"];
const PORT = ["מיקרוסופט","אנבידיה","ברודקום","TSMC","טייוואן סמיקונדקטור","קוואלקום","קונסטליישן","בלום","ורטיב","סופיי","רובינהוד","אונדס","סנדיסק","SK הייניקס","הייניקס","מיקרון","אלפבית","גוגל","אמזון","פלנטיר","מרוול","IBM","אנתרופיק","קורוויב","נביוס","בינה מלאכותית","שבבים","וול סטריט","נאסד\"ק","הפד"];
const STOP = new Set("של את על עם זה זו גם כי לא אם או הוא היא הם הן אל כל עוד אחרי לפני בין יותר פחות מה מי איך למה כך רק כבר היום אתמול מחר אך אבל".split(" "));
const dec = s => s.replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, "$1").replace(/&amp;/g, "&").replace(/&quot;/g, '"').replace(/&#39;|&apos;/g, "'").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/<[^>]+>/g, "").replace(/\s+/g, " ").trim();
function parse(xml, src) {
  const out = [];
  for (const m of xml.matchAll(/<item[\s>][\s\S]*?<\/item>/g)) {
    const g = tag => { const x = m[0].match(new RegExp(`<${tag}[^>]*>([\\s\\S]*?)</${tag}>`)); return x ? dec(x[1]) : ""; };
    const title = g("title"), link = g("link") || g("guid"), d = Date.parse(g("pubDate"));
    if (title && /^https?:\/\//.test(link)) out.push({ title, link, src, t: isFinite(d) ? d : Date.now() });
  }
  return out;
}
const words = s => new Set(s.replace(/[^֐-׿A-Za-z0-9 ]/g, " ").split(" ").map(w => w.replace(/^[הובלמש](?=[֐-׿]{3})/, "")).filter(w => w.length > 2 && !STOP.has(w)));
const sim = (a, b) => { let n = 0; for (const w of a) if (b.has(w)) n++; return n / Math.max(1, Math.min(a.size, b.size)); };
export async function onRequest(ctx) {
  const url = new URL(ctx.request.url), debug = url.searchParams.has("debug");
  const cache = caches.default, key = new Request(url.origin + "/api/news?v4");
  if (!debug) { const hit = await cache.match(key); if (hit) return hit; }
  const all = [], stat = {};
  await Promise.all(FEEDS.map(async ([src, u]) => { try { const r = await fetch(u, { headers: { "User-Agent": "Mozilla/5.0" } }); const it = r.ok ? parse(await r.text(), src) : []; stat[u] = r.status + ":" + it.length; all.push(...it); } catch (e) { stat[u] = "err"; } }));
  const now = Date.now(), fresh = all.filter(i => i.t > now - 24 * 3600e3 && i.t < now + 3600e3);
  const clusters = [];
  for (const it of fresh.sort((a, b) => b.t - a.t)) {
    const w = words(it.title), c = clusters.find(c => sim(c.w, w) >= 0.5);
    if (c) { c.srcs.add(it.src); c.n++; } else clusters.push({ lead: it, w, srcs: new Set([it.src]), n: 1 });
  }
  const scored = clusters.map(c => {
    const age = (now - c.lead.t) / 3600e3, port = PORT.some(p => c.lead.title.includes(p)) || PORT_EN.some(p => c.lead.title.includes(p)) ? 1 : 0;
    const he = /[\u0590-\u05FF]/.test(c.lead.title);
    return { title: c.lead.title, he, tr: he ? null : "https://translate.google.com/translate?sl=auto&tl=iw&u=" + encodeURIComponent(c.lead.link), link: c.lead.link, src: c.lead.src, t: c.lead.t, sources: [...c.srcs], score: c.srcs.size * 2 + c.n * 0.5 + port * 1.5 - age * 0.25 };
  }).sort((a, b) => b.score - a.score).slice(0, 10);
  const body = { at: now, items: scored }; if (debug) body.feeds = stat;
  const resp = new Response(JSON.stringify(body), { headers: { "content-type": "application/json; charset=utf-8", "cache-control": "public, max-age=600" } });
  if (scored.length && !debug) ctx.waitUntil(cache.put(key, resp.clone()));
  return resp;
}
