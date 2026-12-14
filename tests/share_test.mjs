// functions/s/[t].js בלי רשת: תגיות Open Graph/Twitter, הפניה לעמוד המניה, מניה ישראלית, וסימול לא מוכר.
import { buildMeta, render, onRequest } from "../functions/s/[t].js";
let bad = 0; const ok = (c, m) => { if (!c) { bad++; console.log("FAIL", m); } };
const O = "https://kie1.pages.dev";
const files = {
  "/data/valuation.json": { items: { NVDA: { market: "us", sym: "$", price: 127.53, fair: 207.25, upside: 62.5, score: { rating: "אטרקטיבית" } }, ESLT: { market: "il", sym: "₪", price: 2697, fair: 2171.32, upside: -19.5, score: { rating: "פחות אטרקטיבית" } }, NOFAIR: { market: "us", sym: "$", price: 5 } } },
  "/content/companies/NVDA.json": { he: "אנבידיה" }, "/data/stocks.json": { tickers: { NVDA: { pxDate: "11.12.2026" } } },
  "/data/israel.json": { tickers: { ESLT: { he: "אלביט מערכות", pxDate: "14.12.2026" } } },
};
globalThis.fetch = async u => { const p = u.replace(O, ""); return files[p] ? { ok: true, json: async () => files[p] } : { ok: false }; };
const old = await buildMeta(O, "000660"); ok(old.dest === "/", "קישור שיתוף ישן 000660 מופנה לסימול החדש (כאן אין נתוני דמה → ברירת מחדל) " + old.dest);
files["/data/valuation.json"].items.SKHY = { market: "us", sym: "$", price: 131.45, fair: 221.49, upside: 68.5, score: { rating: "אטרקטיבית" } }; files["/content/companies/SKHY.json"] = { he: "אס-קיי הייניקס" };
const sk = await buildMeta(O, "000660"); ok(sk.dest === "/#co-skhy" && sk.path === "/s/SKHY", "000660 → SKHY " + sk.dest);
const nv = await buildMeta(O, "nvda"), h = render(O, nv);
ok(nv.title === "אנבידיה (NVDA) · F4U", "כותרת " + nv.title);
ok(nv.desc === "סגירה 128$ (11.12) · שווי הוגן 207$ (+63%) · אטרקטיבית", "תיאור " + nv.desc);
ok(h.includes('property="og:url" content="https://kie1.pages.dev/s/NVDA"') && h.includes('property="og:locale" content="he_IL"') && h.includes('twitter:card') && h.includes('og:site_name') && h.includes("/og.png"), "תגיות");
ok(h.includes('http-equiv="refresh" content="0;url=/#co-nvda"') && h.includes('location.replace("/#co-nvda")'), "הפניה");
const el = await buildMeta(O, "ESLT");
ok(el.title === "אלביט מערכות (ESLT) · F4U" && el.desc === "סגירה 2,697₪ (14.12) · שווי הוגן 2,171₪ (-20%) · פחות אטרקטיבית" && el.dest === "/#il-eslt", "ישראל " + el.desc);
const nf = await buildMeta(O, "NOFAIR"); ok(nf.desc === "סגירה 5$" && nf.dest === "/#co-nofair", "נתונים חסרים " + nf.desc);
const un = await buildMeta(O, "ZZZZ"); ok(un.dest === "/" && un.title === "F4U · Finance for You", "סימול לא מוכר");
const bad2 = await buildMeta(O, '"><script>'); ok(bad2.dest === "/", "סימול זדוני");
globalThis.fetch = async () => { throw new Error("down"); };
ok((await buildMeta(O, "NVDA")).dest === "/", "שרת נפל");
const r = await onRequest({ request: { url: O + "/s/NVDA" }, params: { t: "NVDA" } });
ok(r.headers.get("content-type").startsWith("text/html") && r.status === 200, "תגובה");
if (bad) { console.log("SHARE FAIL", bad); process.exit(1); } console.log("SHARE OK"); console.log(nv.title + "\n" + nv.desc + "\n" + el.title + "\n" + el.desc);
