#!/usr/bin/env python3
"""10 החדשות הכלכליות החמות לכל יום ב-10 הימים האחרונים -> data/hotnews.json.
מקור: Google News RSS (שאילתות לפי יום) + פידים ישירים — ונשארות רק ידיעות מהאתרים המוגדרים (ALLOWED).
"חם" = מספר האתרים השונים שמדווחים על אותו נושא באותו יום (+ בונוס למניות התיק). רץ כל שעה ב-GitHub Actions."""
import datetime as dt, email.utils, html, json, pathlib, re, sys, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

Q_HE = ["בורסה", "כלכלה", "וול סטריט", "ריבית", "מניות", "שוק ההון"]
Q_EN = ["stock market", "Wall Street", "Federal Reserve", "earnings", "Nvidia OR Microsoft OR Amazon OR Alphabet", "oil prices OR treasury yields"]
DIRECT = [("גלובס", "https://www.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=2"),
          ("CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664"),  # Finance
          ("CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258"),  # Economy
          ("MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_topstories")]
# רק האתרים שהוגדרו (claude/stock-research-site.md, כלל 4): סוכנויות ידיעות, אתרי כלכלה מובילים, אתרים רשמיים, ואתרי הכלכלה בעברית.
ALLOWED_EXACT = {"ice", "ice.co.il", "ft", "wsj", "sec", "tase", "maya", "פאנדר", "funder", "ספונסר", "sponser", "מעריב", "maariv"}
ALLOWED_SUB = ["reuters", "רויטרס", "bloomberg", "בלומברג", "cnbc", "yahoo", "marketwatch", "wall street journal", "financial times",
               "barron", "investing.com", "trading economics", "tradingeconomics", "finviz", "macrotrends", "stock analysis", "stockanalysis",
               "tradingview", "tipranks", "seeking alpha", "seekingalpha", "motley fool", "fool.com", "tikr", "whale wisdom", "whalewisdom",
               "globes", "גלובס", "calcalist", "כלכליסט", "themarker", "the marker", "דה מרקר", "דה-מרקר", "bizportal", "ביזפורטל",
               "maariv", "מעריב", "walla", "וואלה", "sponser", "ספונסר", "funder", "פאנדר", "ice.co.il",
               "sec.gov", "federal reserve", "bank of israel", "בנק ישראל", "בורסה לניירות ערך", "tase", "maya.tase"]

def allowed(src):
    s = (src or "").strip().lower()
    return s in ALLOWED_EXACT or any(a in s for a in ALLOWED_SUB)

PORT = ["מיקרוסופט","אנבידיה","ברודקום","TSMC","קוואלקום","ורטיב","רובינהוד","סנדיסק","הייניקס","מיקרון","אלפבית","גוגל","אמזון","פלנטיר","מרוול","IBM","אנתרופיק","קורוויב","נביוס",
        "Microsoft","Nvidia","Broadcom","Qualcomm","Constellation","Bloom Energy","Vertiv","SoFi","Robinhood","Ondas","SanDisk","Hynix","Micron","Alphabet","Google","Amazon","Palantir","Marvell","Anthropic","CoreWeave","Nebius"]
STOP = set("של את על עם זה זו גם כי לא אם או הוא היא הם כל עוד אחרי לפני בין יותר מה מי איך כך רק כבר היום אך אבל the a an of to in on for and or with as at by from is are be after its new says".split())
TZ = dt.timezone(dt.timedelta(hours=2))  # שעון ישראל (חורף)

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")

def tag(block, t):
    m = re.search(rf"<{t}[^>]*>([\s\S]*?)</{t}>", block)
    if not m: return ""
    s = re.sub(r"<!\[CDATA\[([\s\S]*?)\]\]>", r"\1", m.group(1))
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html.unescape(s))).strip()

def parse(xml, fallback_src):
    out = []
    for b in re.findall(r"<item[\s>][\s\S]*?</item>", xml):
        title, link, src = tag(b, "title"), tag(b, "link"), tag(b, "source") or fallback_src
        if src and title.endswith(" - " + src): title = title[: -len(src) - 3]
        try: t = email.utils.parsedate_to_datetime(tag(b, "pubDate")).astimezone(TZ)
        except Exception: continue
        if title and link.startswith("http"): out.append({"title": title, "link": link, "src": src, "t": t})
    return out

def gnews(q, day, he):
    nxt = day + dt.timedelta(days=1)
    loc = "hl=he&gl=IL&ceid=IL:he" if he else "hl=en-US&gl=US&ceid=US:en"
    url = f"https://news.google.com/rss/search?q={urllib.parse.quote(q)}+after:{day.isoformat()}+before:{nxt.isoformat()}&{loc}"
    return parse(get(url), "")

def words(s):
    ws = set()
    for w in re.sub(r"[^֐-׿A-Za-z0-9 ]", " ", s).lower().split():
        w = re.sub(r"^[הובלמש](?=[֐-׿]{3})", "", w)
        if len(w) > 2 and w not in STOP: ws.add(w)
    return ws

def top10(items):
    clusters = []
    items = [i for i in items if allowed(i["src"])]
    for it in sorted(items, key=lambda i: i["t"]):
        w = words(it["title"])
        for c in clusters:
            if len(w & c["w"]) / max(1, min(len(w), len(c["w"]))) >= 0.5:
                c["srcs"].add(it["src"]); c["n"] += 1; break
        else:
            clusters.append({"lead": it, "w": w, "srcs": {it["src"]}, "n": 1})
    def score(c):
        port = any(p.lower() in c["lead"]["title"].lower() for p in PORT)
        return len(c["srcs"]) * 2 + c["n"] * 0.3 + (1.5 if port else 0)
    best = sorted(clusters, key=score, reverse=True)[:10]
    res = []
    for c in best:
        L = c["lead"]; he = bool(re.search(r"[֐-׿]", L["title"]))
        res.append({"title": L["title"], "link": L["link"], "src": L["src"], "sources": sorted(c["srcs"])[:6], "n": len(c["srcs"]),
                    "time": L["t"].strftime("%H:%M"), "he": he,
                    **({} if he else {"tr": "https://translate.google.com/translate?sl=auto&tl=iw&u=" + urllib.parse.quote(L["link"], safe="")})})
    return res

def main(out="data/hotnews.json"):
    today = dt.datetime.now(TZ).date()
    days = [today - dt.timedelta(days=i) for i in range(10)]
    jobs = [(q, d, True) for d in days for q in Q_HE] + [(q, d, False) for d in days for q in Q_EN]
    by_day = {d: [] for d in days}; fails = 0
    with ThreadPoolExecutor(8) as ex:
        for (q, d, he), res in zip(jobs, ex.map(lambda j: (lambda: gnews(*j)), jobs)):
            try: items = res()
            except Exception: fails += 1; continue
            by_day[d] += [i for i in items if i["t"].date() == d]
    for src, url in DIRECT:
        try:
            for i in parse(get(url), src):
                if i["t"].date() in by_day: by_day[i["t"].date()].append(i)
        except Exception: fails += 1
    result = {"generated": dt.datetime.now(TZ).isoformat(timespec="minutes"),
              "days": [{"date": d.strftime("%d.%m.%Y"), "items": top10(by_day[d])} for d in days if by_day[d]]}
    if not result["days"] or not result["days"][0]["items"] and len(result["days"]) < 3:
        print("FAIL: no news collected", fails, file=sys.stderr); return 1
    pathlib.Path(out).write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print({r["date"]: len(r["items"]) for r in result["days"]}, "fails:", fails)
    return 0

if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
