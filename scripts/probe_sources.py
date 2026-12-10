"""בדיקת מקורות מתוך שרתי GitHub: נגישות, עדכניות ודוגמת ערך. לא כותב קבצים."""
import json, os, re, urllib.request, sys
sys.path.insert(0, os.path.dirname(__file__))
SEC = {"User-Agent": f"kie1 personal research {os.environ.get('SEC_CONTACT') or 'hadare22-ui@users.noreply.github.com'}", "Accept-Encoding": "identity"}
WEB = {"User-Agent": "Mozilla/5.0 (kie1 research collector)"}
def get(u, h):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers=h), timeout=30) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except Exception as e:
        return getattr(e, "code", "ERR"), str(e)[:120]
def latest(t):
    d = re.findall(r"<(?:pubDate|updated|dc:date)>([^<]+)<", t)
    return d[:1]
def nvda_eps(t):
    f = json.loads(t)["facts"]["us-gaap"]
    out = {}
    for k in ("EarningsPerShareDiluted", "Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"):
        u = f.get(k, {}).get("units", {})
        rows = [r for v in u.values() for r in v if r.get("fp", "").startswith("Q") or r.get("form") == "10-Q"]
        if rows:
            r = max(rows, key=lambda r: r["end"]); out[k] = (r["end"], r["val"], r.get("form"))
    return out
cfg = json.load(open("config/regulation.json"))
P = [("EDGAR companyfacts NVDA", "https://data.sec.gov/api/xbrl/companyfacts/CIK0001045810.json", SEC, nvda_eps),
     ("EDGAR submissions NVDA", "https://data.sec.gov/submissions/CIK0001045810.json", SEC, lambda t: json.loads(t)["filings"]["recent"]["filingDate"][:3]),
     ("Fed press RSS", "https://www.federalreserve.gov/feeds/press_all.xml", WEB, latest),
     ("SEC press RSS", "https://www.sec.gov/news/pressreleases.rss", SEC, latest),
     ("CBS CPI", "https://api.cbs.gov.il/index/data/price?id=120010&format=json&last=1", WEB, lambda t: json.loads(t)["month"][0]["date"][0]),
     ("MoF JGB", "https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/jgbcme.csv", WEB, lambda t: [l for l in t.splitlines() if l[:2] == "20"][-1:]),
     ("e-Stat (no key)", "https://api.e-stat.go.jp/rest/3.0/app/json/getStatsList?limit=1", WEB, lambda t: t[:120]),
     ("Maya robots", "https://maya.tase.co.il/robots.txt", WEB, lambda t: [l for l in t.splitlines() if "Disallow" in l or "require" in l]),
     ("gov.il capital market", "https://www.gov.il/he/departments/capital_market_insurance_and_savings_authority", WEB, lambda t: len(t)),
     ("BOI press", "https://www.boi.org.il/en/communication-and-publications/press-releases/", WEB, lambda t: len(t)),
     ("ISA", "https://www.new.isa.gov.il/", WEB, lambda t: len(t))]
for m in cfg["markets"].values():
    for r in m.get("rss", []):
        P.append((r["name"] + " RSS", r["url"], SEC, latest))
for name, u, h, fn in P:
    st, t = get(u, h)
    try: s = fn(t) if st == 200 else t[:120]
    except Exception as e: s = f"parse: {e}"
    print(f"{name} | {st} | {json.dumps(s, ensure_ascii=False)[:300]}")
