#!/usr/bin/env python3
"""10 החדשות הכלכליות החמות לכל יום ב-10 הימים האחרונים -> data/hotnews.json.
מקור: Google News RSS (שאילתות לפי יום) + פידים ישירים — ונשארות רק ידיעות מהאתרים המוגדרים (ALLOWED).
"חם" = מספר האתרים השונים שמדווחים על אותו נושא באותו יום (+ בונוס למניות התיק). רץ כל שעה ב-GitHub Actions."""
import os
import datetime as dt, email.utils, urllib.error, html, json, pathlib, re, sys, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import paywall  # noqa: E402
import linkcheck as lk  # noqa: E402

Q_HE = ["בורסה", "כלכלה", "וול סטריט", "ריבית", "מניות", "שוק ההון"]
Q_EN = ["stock market", "Wall Street", "Federal Reserve", "earnings", "Nvidia OR Microsoft OR Amazon OR Alphabet", "oil prices OR treasury yields"]
# פידים ישירים של אתרים פתוחים (נבדקו 10.12.2026 עם curl). שדה שלישי (אופציונלי): tz — אזור זמן של תאריך בלי אזור; only — רק קישורים שמתאימים (פיד כללי).
# כלכליסט (calcalist) וביזפורטל — 403 לבוטים מה-sandbox ומהשרת: נשארים ברשימה בהגנה (כישלון = מדלגים, לא מפיל את הריצה).
_ILB = r"/(?:finance|economy|business|realestate|kalkala|money)(?:/|$)"
DIRECT = [("גלובס", "https://www.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=2"),
          ("CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664"),  # Finance
          ("CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258"),  # Economy
          ("Investing.com", "https://www.investing.com/rss/news.rss", {"tz": 0}),
          ("Investing.com", "https://www.investing.com/rss/stock.rss", {"tz": 0}),
          ("Yahoo Finance", "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%5EGSPC,NVDA,MSFT,AMZN,GOOGL&region=US&lang=en-US"),
          ("MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_topstories"),
          # 23.12: עוד פידים פתוחים של אתרים שמופיעים הרבה בחמות — קישור ישיר במקום הפניית Google News, כדי לקרוא את הכתבה המלאה
          ("CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114"),  # Top News
          ("CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=19854910"),  # Technology
          ("CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=15839069"),  # Investing
          ("CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=15839135"),  # Earnings
          ("גלובס", "https://www.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=1225"),  # גלובלי ושוקי עולם
          # 23.12 (המשתמש: "תכין פידים פתוחים לכולם"): כל אתר מאושר שיש לו פיד פתוח (נבדק עם curl). port — רק ידיעות שמזכירות מניה מהתיק
          ("Investing.com", "https://www.investing.com/rss/news_25.rss", {"tz": 0}),  # שוק המניות
          ("Federal Reserve", "https://www.federalreserve.gov/feeds/press_all.xml"),
          ("SEC", "https://www.sec.gov/news/pressreleases.rss", {"port": True}),
          ("The Verge", "https://www.theverge.com/rss/index.xml", {"port": True}),
          ("Electrek", "https://electrek.co/feed/", {"port": True})]
# הוסרו 23.12 אחרי שהיומן רשם את הסיבה: יאהו rssindex ‏(HTTP 404 — הכתובת בוטלה); TechCrunch ו-Crunchbase ‏(HTTP 403 לבוטים — לא עוקפים)
# נבדקו ואין פיד פתוח (23.12): רויטרס, AP, Axios, Trading Economics, Times of Israel, מוטלי פול (רק דרך פיד יאהו לכל מניה) — נשארים דרך החיפוש
DIRECT_IL = [("גלובס", "https://www.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=2"),
             ("גלובס", "https://www.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=585"),  # שוק ההון (23.12)
             ("Globes English", "https://en.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=1725"),
             ("ynet", "https://www.ynet.co.il/Integration/StoryRss6.xml"),  # כלכלה
             ("וואלה", "https://rss.walla.co.il/feed/3"),  # וואלה כסף
             ("ice", "https://www.ice.co.il/rss", {"tz": 2, "only": _ILB}),
             # 28.12 (המשתמש: "אמרתי לך להרחיב את המקורות") — הכתובת הישנה של מעריב החזירה חדשות כלליות; פידים שנבדקו 28.12 (XML, חינם, robots מתיר)
             ("מעריב", "https://www.maariv.co.il/rss/rssfeedsasakim"),  # עסקים
             ("מעריב", "https://www.maariv.co.il/rss/rssfeedskalkalabaarez"),  # כלכלה בארץ
             ("מעריב", "https://www.maariv.co.il/rss/rssfeedsasakimbaolam"),  # עסקים בעולם
             ("גלובס", "https://www.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=594"),  # טכנולוגיה (מפרסם גם בסוף שבוע)
             ("גלובס", "https://www.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=607"),  # נדל"ן
             ("N12", "https://rcs.mako.co.il/rss/news-money.xml"),  # כסף וצרכנות
             ("Jerusalem Post", "https://www.jpost.com/rss/rssbusinessandinnovation"),  # עסקים — מפרסם גם בשישי-שבת
             ("JNS", "https://www.jns.org/feed/", {"only": r"/(?:business|economy|israel-news)"}),
             # כלכליסט וביזפורטל — HTTP 403 לבוטים (23.12); נשארים דרך החיפוש במאגר ודרך פידים אחרים, לא עוקפים
             ("גיקטיים", "https://www.geektime.co.il/feed/", {"port": True})]
MAX_PAY_FETCH = 60  # בדיקות חומת תשלום לריצה (דפים של קישורים ישירים בלבד; התוצאה נשמרת לפי כתובת)
# שוק ישראל (--market il): שאילתות על הבורסה בתל אביב; "התיק" = 16 המניות של עמוד ישראל (config/israel.json)
IL_Q_HE = ["בורסת תל אביב", 'ת"א 35', 'ת"א 125', "מדד הבנקים", "בנק ישראל ריבית", "שוק ההון", "שקל דולר"]
IL_Q_EN = ["Tel Aviv Stock Exchange", "TA-35", "Bank of Israel interest rate OR shekel"]
# הון סיכון וסטארטאפים (--market vc): גיוסים, עסקאות, הנפקות וטכנולוגיה חדשה; "התיק" = שלוש קרנות ההון סיכון הנסחרות (content/site/vc.json)
VC_Q_HE = ["הון סיכון", "סטארטאפ גיוס", "גייסה סבב", "אקזיט סטארטאפ", "הנפקה ראשונית הייטק"]
VC_Q_EN = ["venture capital", "startup raises Series funding", "AI startup funding round valuation", "tech IPO filing",
           "startup acquisition billion", "Anthropic OR OpenAI OR SpaceX OR Databricks valuation"]
# TechCrunch ו-Crunchbase — HTTP 403 לבוטים (23.12; ב-28.12 גם robots.txt של TechCrunch חסום — לא משתמשים)
# 28.12 (המשתמש): עוד מקורות חינמיים להון סיכון — נבדקו: XML עם ידיעות עדכניות, חינם, robots מתיר
DIRECT_VC = [("גיקטיים", "https://www.geektime.co.il/feed/"),
             ("גלובס", "https://www.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=594"),  # טכנולוגיה והייטק
             ("Globes English", "https://en.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=1725"),
             ("SiliconANGLE", "https://siliconangle.com/feed/"),
             ("The Next Web", "https://thenextweb.com/feed"),
             ("EU-Startups", "https://www.eu-startups.com/feed/"),
             ("IPOScoop", "https://www.iposcoop.com/feed/"),
             ("PR Newswire", "https://www.prnewswire.com/rss/financial-services-latest-news/venture-capital-list.rss"),
             ("SaaStr", "https://www.saastr.com/feed/")]
VC_CATS = ("גיוס", "עסקה", "הנפקה", "טכנולוגיה", "קרנות", "דוח")
MARKET = "us"
# רק האתרים שהוגדרו — מקור אחד לכל האתר: config/sources.json (כדי להוסיף אתר — משנים שם, לא כאן).
_SRC = json.loads((pathlib.Path(__file__).resolve().parent.parent / "config" / "sources.json").read_text(encoding="utf-8"))
ALLOWED_EXACT = {x.lower() for x in _SRC["exact"]}
ALLOWED_SUB = [x.lower() for x in _SRC["contains"]]
PAYWALL = [x.lower() for x in _SRC.get("paywall", [])]
OPINION_SRC = [x.lower() for x in _SRC.get("opinion_sources", [])]  # אתרי דעה/המלצות — תמיד טור דעה, לא ידיעה

def _sub(a, s):
    # גבולות מילה למילים לועזיות: "globes" לא יתאים ל-"Globest" (אתר אחר)
    return re.search(r"(?<![a-z])" + re.escape(a) + r"(?![a-z])", s) is not None if re.search(r"[a-z]", a) else a in s


def allowed(src, link=""):
    s = (src or "").strip().lower()
    if paywall.host_pay(link):  # חומת תשלום לפי מארח הקישור (לא תת-מחרוזת)
        return False
    if s in PAYWALL or any(_sub(a, s) for a in PAYWALL if len(a) > 3):  # חומת תשלום — הגולש לא יוכל לקרוא
        return False
    if not (s in ALLOWED_EXACT or any(_sub(a, s) for a in ALLOWED_SUB)):
        return False
    # מקור מאגד (יאהו/MSN) עם קישור ישיר לאתר אחר — בודקים גם את האתר עצמו (16.12: 247wallst ו-beincrypto עברו כ"Yahoo Finance")
    h = paywall.host_of(link) if link and is_direct(link) else ""
    if h and re.search(r"yahoo|msn", s) and not re.search(r"yahoo|msn", h):
        flat = h.replace("-", "")
        return any(len(a) > 3 and a.replace(" ", "").replace(".com", "") in flat for a in ALLOWED_SUB + list(ALLOWED_EXACT))
    return True


def family(src):
    """אותו בית מדיה בגרסאות שונות (Yahoo Finance UK / Yahoo! Finance Canada) — משפחה אחת."""
    w = [x for x in re.sub(r"[^a-z\u0590-\u05ff ]", "", (src or "").lower()).split() if x not in ("the", "bnn")]
    return w[0] if w else ""


MAX_PER_SOURCE = 3  # ביום — כדי שמקור אחד לא ישלוט ב-10 החדשות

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

# שם המקור והמדור שנשארים בסוף הכותרת (03.12.2026: "... - שוק ההון - TheMarker", "... מאת Investing.com") — לא חלק מהכותרת
SRC_TAIL = re.compile(r"(?:\s+-\s+[^-]{1,30})?\s+-\s+(?:TheMarker|דה מרקר|Globes|גלובס|כלכליסט|Calcalist|ynet|Bizportal|ביזפורטל)\s*$|\s+(?:by|מאת)\s+Investing\.com\s*$", re.I)


def clean_title(title):
    return SRC_TAIL.sub("", title).strip()


def parse_date(txt, tz=None):
    """RFC822, או "2026/12/10 12:40:00" / "2026-12-10 10:31:13" (בלי אזור — לפי tz בשעות מ-UTC, ברירת מחדל שעון ישראל)."""
    try:
        return email.utils.parsedate_to_datetime(txt).astimezone(TZ)
    except Exception:  # noqa: BLE001
        pass
    m = re.match(r"\s*(\d{4})[/-](\d\d)[/-](\d\d)[ T](\d\d):(\d\d)(?::(\d\d))?", txt or "")
    if not m:
        raise ValueError(txt)
    y, mo, d, h, mi, se = (int(x or 0) for x in m.groups())
    src_tz = TZ if tz is None else dt.timezone(dt.timedelta(hours=tz))
    return dt.datetime(y, mo, d, h, mi, se, tzinfo=src_tz).astimezone(TZ)


def parse(xml, fallback_src, tz=None, only=None):
    out = []
    for b in re.findall(r"<item[\s>][\s\S]*?</item>", xml):
        title, link, src = tag(b, "title"), tag(b, "link"), tag(b, "source") or fallback_src
        if src and title.endswith(" - " + src): title = title[: -len(src) - 3]
        title = clean_title(title)
        desc = tag(b, "description")
        desc = "" if (not desc or title[:40].lower() in desc.lower()) else desc[:500]
        try: t = parse_date(tag(b, "pubDate"), tz)
        except Exception: continue
        if only and not re.search(only, link): continue
        if title and link.startswith("http"): out.append({"title": title, "link": link, "src": src, "t": t, "desc": desc})
    return out

def gnews(q, day, he):
    import feedpool  # 23.12 (המשתמש): מהאתרים עצמם — Google News אוסר על תוכנות (robots.txt)
    if not feedpool.use_google():
        nxt_ = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(), TZ)
        return [x for x in feedpool.search(q, days=(dt.datetime.now(TZ) - nxt_).days + 2, he=he) if x["t"].date() == day]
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

# רלוונטיות (02.12.2026, לבקשת המשתמש): רבע מ-100 החדשות לא היו חדשות — כתבות דעה ותחזית, פריטי שירות וכתבות מילוי.
# דעה/תחזית/שיווק — לא נכנסות לעולם. פריטי שירות (לוח דוחות, שעות מסחר, תמליל שיחה) — רק אם הם על חברה בתיק.
OPINION = re.compile(r"^prediction:|\bmy (prediction|honest take)\b|\bi'?d (buy|put)\b|\bi want the\b|\bshould you buy\b|\bis (it|now)? ?(time|worth)|"
                     r"\bis [\w .&'-]{1,40} a buy\b|\bi'?d buy the dip\b|\bhistory says\b|\bbullish or bearish\b|\bgenerational buying\b|"
                     r"\bstocks? to buy\b|\bwhere i'?d put\b|\bwill be worth this much\b|\bthis will be [\w' ]{1,30} stock price\b|\bmillionaire\b|"
                     r"\bforget the\b|\bincredible ai stock\b|\bhint:|\bcould be worth\b|\bif you(?:'d)? invested\b|\$[\d,.]+ invested in\b|"
                     r"^this [\w -]{0,25}stocks? (is|are|could|has|have|will|just)\b|^\d+ [\w &-]{0,30}stocks (with|to|that could|for)\b|"
                     # טור אישי ("I'll remember the man", "Here's Why I'm Not Worried") ועצות לקראת קריסה
                     r"^if an? (stock[- ]market )?(crash|correction|recession)\b|"
                     r"^(the )?most[\w -]{0,20} stocks\b|"
                     # כותרת-פיתיון שמסתירה את המניה (25.12: "Not Nvidia. Not Broadcom. This Stock Gets Paid Either Way") — אין בה ידיעה
                     r"^not [\w .&'-]{1,30}[.,]\s*not\b|\bthis (?:[\w-]+ ){0,3}stocks? (?:gets?|is|are|could|has|have|will|just|might|may|pays?|keeps?)\b|"
                     r"\b(?:\d+|one|two|three|four|five) (?:[\w-]+ ){0,3}stocks? (?:to|that|for|with|i)\b", re.I)
# 03.12.2026: "Why is Future stock sliding today?" — תנועה של מניה מחוץ לתיק, בלי תוכן; נכנסת רק אם היא על חברה בתיק
MOVER = re.compile(r"^why (is|are|did|does) [\w .&'-]{1,40} (stock|shares)\b", re.I)
SERVICE = re.compile(r"earnings calendar|is the (stock )?market open|trading hours|earnings call (is live|highlights|summary|transcript)|"
                     r"\bcall (highlights|summary|transcript)\b|transcript:|said on its .{0,20}earnings call|since last earnings report|"
                     r"\bnewsletter\b|\bstock price,? news,? quote|\bquote (&|and) history\b", re.I)


# גוף ראשון של הכותב — טור דעה; ציטוט של מישהו אחר במירכאות — חדשות (03.12.2026: נקודתיים לא פוטרות — "Correction: Here's the Plan I'm Following")
FIRST_PERSON = re.compile(r"\bI['’](ll|d|m|ve)\b|\bI (will|would|am|think|bought|sold)\b")


# עברית (שוק ישראל): טורי דעה, שירות ותוכן שיווקי — שמרני
HE_OPINION = re.compile(r"^(פודקאסט|וידאו|צפו)\s*[:\-|]|המלצות השבוע|\bפודקאסט\b|תחזית השבוע", re.I)  # שיווק/מדיה — לא נכנס לעולם
# טור דעה של כותב מוכר במקור מכובד (04.12.2026, לבקשת המשתמש): נכנס, מסומן "טור דעה" ומדורג אחרי החדשות הרשמיות
OPINION_MARK = re.compile(r"^opinion\s*[:|\-–]|\|\s*opinion\b|\bopinion\s*[:|]|\bbreakingviews\b|^(?:טור|דעה)\s*[:\-|]|\|\s*(?:טור|דעה)\b", re.I)
OPINION_URL = re.compile(r"/opinions?/|/breakingviews/|investing\.com/analysis/", re.I)  # טור ניתוח (16.12: "בנק אנבידיה פותח מחלקת קנה עכשיו")
# עמודי תגית/רשימה/קרן — לא ידיעה (16.12: "כיל - כל הכתבות... עמוד 106", "סקירות קרנות נאמנות", "interactive stock chart")
NOT_NEWS = re.compile(r"כל הכתבות|עמוד \d+\s*$|סקירות קרנות|תשואות ביטוח|interactive stock chart|stock price history", re.I)
OPINION_OUTLETS = re.compile(r"wall street journal|\bwsj\b|financial times|\bft\b|bloomberg|reuters|breakingviews|barron|economist|גלובס|globes|כלכליסט|calcalist|דה ?מרקר|themarker", re.I)
MAX_OPINION_PER_DAY = 2
US_CAND = 14
# טור דעה נכנס רק אם הוא על כלכלה/שוק/טכנולוגיה או על חברה בתיק (לא "Last of the Beach Boys")
OP_TOPIC = re.compile(r"\b(fed|stocks?|markets?|rates?|inflation|econom\w*|tariffs?|trade|bank\w*|oil|ai|chip\w*|tech\w*|invest\w*|bonds?|debt|dollar|credit|growth|earnings|ipo|crypto|energy|budget|tax\w*|jobs|bubble|export\w*|semiconductor\w*)\b|"
                      r"בורסה|ריבית|מניות|מניה|שוק|כלכל|אינפלציה|בנק|דולר|שקל|תקציב|מס\b|נדל״ן|אג״ח|טכנולוגי|שבבים|ת״א", re.I)


def is_opinion(title, link="", src=None):
    """טור דעה ממקור מכובד (סימון בכותרת או /opinion/ בכתובת), או כל פריט מאתר דעה/המלצות (OPINION_SRC). src=None — בלי בדיקת מקור."""
    host = paywall.host_of(link) if link and is_direct(link) else ""
    if (src and any(_sub(a, src.lower()) for a in OPINION_SRC)) or (host and any(a.replace(" ", "") in host.replace("-", "") for a in OPINION_SRC if "." in a)):  # גם דרך מאגד (יאהו → fool.com, 25.12)
        return bool(OP_TOPIC.search(title))
    if not (OPINION_MARK.search(title) or OPINION_URL.search(link or "")):
        return False
    return src is None or bool(OPINION_OUTLETS.search(src))
HE_SERVICE = re.compile(r"לוח דוחות|שעות המסחר", re.I)


# גרף ניתוח טכני של ספונסר ("אלביט מערכות/eslt,נסדק,יומי.אם") — לא ידיעה
TA_STUB = re.compile(r"/[A-Za-z0-9.]+,\s*\S+,\s*(יומי|שבועי|חודשי)")


# 22.12.2026: ידיעה בעברית ב-10 החמות של ארה״ב — רק כשהיא על השוק האמריקאי/העולמי (וילנר והכשרת הישוב נכנסו לרשימה האמריקאית)
US_HE = re.compile(r"וול סטריט|ארה[\"״]ב|אמריקא|נאסד|S&P|דאו ג|הפד\b|הפדרלי|טראמפ|ניו יורק|שבבים|בינה מלאכותית|\bAI\b|נפט|אג[\"״]ח ארה|"
                   r"אירופה|סין|יפן|קוריאה|טייוואן|הבורסות בעולם|השווקים בעולם|גלובלי|מטבעות קריפטו|ביטקוין")


def port_hit(text):
    """ידיעה שמזכירה חברה מהתיק (שם או סימול) — לפידים כלליים (טכנולוגיה, SEC)."""
    low = (text or "").lower()
    if MARKET == "il":
        try:
            return any(a.lower() in low for v in il_cfg()["stocks"].values() for a in [v.get("he", "")] + v.get("aliases", []) if a and len(a) > 2)
        except Exception:  # noqa: BLE001
            return False
    return any(p.lower() in low for p in PORT)


def il_local(title):
    """ידיעה בעברית שאינה על השוק האמריקאי/העולמי ולא על מניה מהתיק — מקומה בחדשות ישראל."""
    return bool(re.search(r"[\u05d0-\u05ea]", title or "")) and not US_HE.search(title) and not any(p.lower() in title.lower() for p in PORT)


def relevant(title, link="", src=None):
    """False — שיווק/תחזית/טור שיווקי, או פריט שירות שלא על חברה בתיק. טור דעה מכובד (is_opinion) נשאר — מסומן kind=opinion."""
    if HE_OPINION.search(title) or TA_STUB.search(title) or NOT_NEWS.search(title):
        return False
    if is_opinion(title, link, src):  # שיווק בתוך טור ("Opinion: 5 stocks to buy") עדיין נפסל; גוף ראשון מותר בטור דעה
        topical = OP_TOPIC.search(title) or any(p.lower() in title.lower() for p in PORT)
        return bool(topical) and not OPINION.search(title) and (not (SERVICE.search(title) or MOVER.search(title)) or any(p.lower() in title.lower() for p in PORT))
    if OPINION_MARK.search(title) or OPINION_URL.search(link or ""):
        return False  # סימון טור ממקור שאינו ברשימת המכובדים
    if HE_SERVICE.search(title) and not any(p.lower() in title.lower() for p in PORT):
        return False
    if OPINION.search(title) or (FIRST_PERSON.search(title) and not re.search(r"[\"“”]", title)):
        return False
    if (SERVICE.search(title) or MOVER.search(title)) and not any(p.lower() in title.lower() for p in PORT):
        return False
    return True


def domain(link):
    h = urllib.parse.urlparse(link or "").netloc.lower()
    return re.sub(r"^(www|m|amp|finance|en)\.", "", h)


def is_direct(link):
    """קישור לכתבה באתר המפרסם עצמו (לא הפניה של Google News)."""
    h = domain(link)
    return bool(h) and not h.endswith("google.com")


PAY_JSONLD = re.compile(r"[\"']isAccessibleForFree[\"']\s*:\s*[\"']?false", re.I)
PAY_META = re.compile(r"<meta[^>]+(?:article:content_tier|content[_-]tier)[^>]+content=[\"'](?:locked|metered)[\"']|"
                      r"<meta[^>]+content=[\"'](?:locked|metered)[\"'][^>]+(?:article:content_tier|content[_-]tier)", re.I)
PAY_GLOBES = re.compile(r"למנויים בלבד|כתבה למנויים|תוכן פרימיום|globes[- ]premium|class=[\"'][^\"']*\bpremium[-_]?(?:article|content|lock)", re.I)
PAY_YAHOO = re.compile(r"Yahoo Finance Plus (?:subscriber|member)|Yahoo Finance Premium|[\"']premium[\"']\s*:\s*true|premium-?article|subscribe to (?:read|unlock)", re.I)


def detect_paywall(page, link=""):
    """True — הכתבה נעולה/מוגבלת למנויים: JSON-LD isAccessibleForFree=false, meta article:content_tier, סימוני גלובס ו-Yahoo."""
    if PAY_JSONLD.search(page) or PAY_META.search(page):
        return True
    h = domain(link)
    if "globes" in h and PAY_GLOBES.search(page):
        return True
    if "yahoo" in h and PAY_YAHOO.search(page):
        return True
    return False


def fetch_page(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return r.read(600_000).decode("utf-8", "replace")


def paywall_check(items, cache, limit=None, fetch=None):
    """לכל פריט עם קישור ישיר: pay=True לפי המטמון (לפי כתובת, נשמר בקובץ הפלט) או לפי בדיקת הדף (עד limit בדיקות לריצה, החדשים קודם).
    דף שלא נטען — לא נשמר במטמון ונבדק שוב בריצה הבאה."""
    fetch = fetch or fetch_page
    limit = MAX_PAY_FETCH if limit is None else limit
    direct = [i for i in items if is_direct(i.get("link"))]
    todo, seen = [], set()
    for i in sorted(direct, key=lambda i: i["t"], reverse=True):
        if i["link"] not in cache and i["link"] not in seen and len(todo) < limit:
            seen.add(i["link"]); todo.append(i)
    def one(i):
        try:
            return i["link"], detect_paywall(fetch(i["link"]), i["link"])
        except urllib.error.HTTPError as e:  # האתר חוסם בוטים (403 וכד') — לא ניתן לבדוק; לא מבזבזים בדיקות בכל ריצה
            return i["link"], False if 400 <= e.code < 500 else None
        except Exception:  # noqa: BLE001
            return i["link"], None
    with ThreadPoolExecutor(6) as ex:
        for link, v in ex.map(one, todo):
            if v is not None:
                cache[link] = v
    for i in direct:
        if cache.get(i["link"]):
            i["pay"] = True


def top10(items, n=10):
    clusters = []
    # כתבה למנויים לא נכנסת לחדשות החמות בכלל (המשתמש, 17.12) — גם לא עם תווית
    items = [i for i in items if not i.get("pay") and allowed(i["src"], i.get("link", "")) and relevant(i["title"], i.get("link", ""), i["src"])]
    for it in sorted(items, key=lambda i: i["t"]):
        w = words(it["title"])
        for c in clusters:
            if len(w & c["w"]) / max(1, min(len(w), len(c["w"]))) >= 0.5:
                c["srcs"].add(it["src"]); c["n"] += 1; c["mem"].append(it)
                # הקשר להסבר — רק כותרת שהיא בבירור אותו סיפור (חפיפה גבוהה), כדי שפרטים מסיפור אחר לא ייכנסו להסבר
                if it["title"] != c["lead"]["title"] and len(c["alts"]) < 5 and len(w & c["w"]) / max(1, len(c["w"])) >= 0.6:
                    c["alts"].append(f'{it["title"]} ({it["src"]})')
                if it.get("desc") and len(c["descs"]) < 3: c["descs"].append(it["desc"])
                break
        else:
            clusters.append({"lead": it, "mem": [it], "w": w, "srcs": {it["src"]}, "n": 1, "alts": [], "descs": [it["desc"]] if it.get("desc") else []})
    for c in clusters:
        # אותה ידיעה בכמה מקורות: קישור ישיר שנפתח בחינם קודם; ידיעה שכל המקורות שלה נעולים למנויים — יורדת (בהמשך)
        L0 = c["lead"]
        c["lead"] = min(c["mem"], key=lambda m: (bool(m.get("pay")), not is_direct(m.get("link")), m["t"]))
        if c["lead"] is not L0:
            c["alts"] = [a for a in c["alts"] if not a.startswith(c["lead"]["title"] + " (")]
        c["op"] = is_opinion(c["lead"]["title"], c["lead"].get("link", ""), c["lead"]["src"])
    clusters = [c for c in clusters if not c["lead"].get("pay")]  # 17.12.2026: כתבות למנויים לא מופיעות ב-10 החדשות החמות
    def score(c):
        port = any(p.lower() in c["lead"]["title"].lower() for p in PORT)
        return len(c["srcs"]) * 2 + c["n"] * 0.3 + (1.5 if port else 0)
    best, per, nop = [], {}, 0
    # טורי דעה אחרי כל החדשות; עד MAX_OPINION_PER_DAY ליום, ושני מקומות שמורים להם בסוף הרשימה (אחרת לא היו מופיעים לעולם)
    n_op = min(MAX_OPINION_PER_DAY, sum(1 for c in clusters if c["op"]), n // 5)
    for c in sorted(clusters, key=lambda c: (c["op"], -score(c))):
        f = family(c["lead"]["src"])
        if per.get(f, 0) >= MAX_PER_SOURCE or (c["op"] and nop >= MAX_OPINION_PER_DAY) or (not c["op"] and len(best) - nop >= n - n_op):
            continue
        nop += c["op"]
        per[f] = per.get(f, 0) + 1
        best.append(c)
        if len(best) == n:
            break
    res = []
    for c in best:
        L = c["lead"]; he = bool(re.search(r"[֐-׿]", L["title"]))
        res.append({"title": L["title"], "link": L["link"], "src": L["src"], "sources": sorted(c["srcs"])[:6], "n": len(c["srcs"]),
                    "time": L["t"].strftime("%H:%M"), "he": he, "ctx": {"alts": c["alts"], "descs": c["descs"]},
                    **({"kind": "opinion"} if c["op"] else {}),
                    **({"dom": domain(L["link"])} if is_direct(L["link"]) else {}),
                    **({} if he else {"tr": "https://translate.google.com/translate?sl=auto&tl=iw&u=" + urllib.parse.quote(L["link"], safe="")})})
    return res

LEVELS = ("עיקרי", "משני", "כללי")
NOT_REL = "לא רלוונטי"  # שוק ישראל בלבד: ידיעה שלא על המשק, שוק ההון או חברות ישראליות — מוסרת
IL_CAND = 14  # שוק ישראל: מועמדות ליום; אחרי הסרת "לא רלוונטי" נשארות עד 10
EXPLAIN_FIELDS = ("title_he", "what", "why", "tickers", "level", "xv", "cat")  # cat — רק בהון סיכון
XV_VC = 1  # הון סיכון: גרסת ההסבר
XV_IL = 7  # שוק ישראל: כינויים, כלל מניות בקוד ורמת "לא רלוונטי" — הסברים ישנים מוסברים מחדש
XV = 6  # 6 (03.12.2026): בגרסה 5 הבדיקה השנייה נכשלה בפענוח ו-48 הסברים עלו בלי בדיקה — נבדקים מחדש. 5 (03.12.2026): בדיקה שנייה של תרגום הכותרת (שם "אליס" תורגם "אלכס", "2 Words" תורגם "שני משפטים"); מניה בלי קשר לא מסומנת. גרסת ההסבר. 3: מחזיקים גדולים, כל מניות התיק נסחרות, בלי עצות. 4: כותרות מסקרנות — בלי לנחש את התוכן המוסתר. 02.12.2026: גרסה 1 כתבה הערות על המקורות ("אין פירוט בכותרות") ופירשה כותרות עמומות — מוסבר מחדש
# הערות על המקורות או ניחושים — אסורים באתר (מראה רשמי): הגולש לא צריך לדעת מאיפה ההסבר נבנה
META_RX = re.compile(r"כותר(?:ת|ות)|תקציר|אין פירוט|אין פרטים|לא פורט|אין מידע|לא צוין|לא ברור|כנראה|ככל הנראה|מקורות|דיווחים שנאספו|לפי הכותר|headline|"
                     r"כדאי לבחון|כדאי לשקול|לפני קבלת החלטות|מומלץ ל", re.I)  # הערות על המקורות, ניחושים ועצות

# הערה על המקור בתוך ההסבר ("אך הסקירה אינה מפרטת...", "הכותרת אינה מציינת את תוכנו") — הגולש רואה אותה כהערה פנימית.
# 21.12.2026: הבודק העצמאי מצא אותן ב-10 החדשות החמות, בחדשות ישראל, בחדשות החברות ובעמוד החדשות. מוסרות בקוד (גם מהסברים שכבר נשמרו).
SRC_NOTE_RX = re.compile(r"(?:הכותר(?:ת|ות)|התקציר|הסקירה|הידיעה|הכתבה|הדיווח|המקור|הטקסט|הפרסום|הציוץ)\s+(?:עצמ[הו]\s+)?(?:אינה|אינו|אינן|אינם|לא|אין\s+ב[הו])\s+"
                         r"(?:מפרט|מציינ|מציין|מציע|מסביר|מוסר|מתייחס|מבהיר|מספק|נותנ|נותן|כולל|מידע|פרטים|פירוט)|אין\s+ב[הו]\s+(?:מידע|פרטים|פירוט)")
META_RX = re.compile(META_RX.pattern + "|" + SRC_NOTE_RX.pattern, re.I)  # גם בבדיקת הסיכום היומי והרגולציה
_CLAUSE_RX = re.compile(r"\s*(?:,|;|–|—)\s*(?:אך|אבל|אולם|אם כי|ו?עם זאת|ו?לכן)?\s*$|\s+(?:אך|אבל|אולם)\s*$")


def strip_source_notes(text):
    """מסיר מההסבר הערות על המקור. פסוקית ("..., אך הכותרת אינה מפרטת X.") — נחתכת מהמחבר; משפט שכולו הערה — נמחק."""
    t = str(text or "").strip()
    if not SRC_NOTE_RX.search(t):
        return t
    out = []
    for sen in re.split(r"(?<=[.!?])\s+", t):
        m = SRC_NOTE_RX.search(sen)
        if not m:
            out.append(sen)
            continue
        head = sen[:m.start()]
        c = None
        for mm in re.finditer(r"(?:,|;|–|—)\s*(?:אך|אבל|אולם|אם כי|ו?עם זאת|ו?לכן)?\s*|\s(?:אך|אבל|אולם)\s", head):
            c = mm
        if c and head[:c.start()].strip() and _CLAUSE_RX.search(head[:c.end()]):
            out.append(head[:c.start()].rstrip(" ,;–—") + ".")
    return " ".join(x for x in out if x.strip()).strip()


def il_info():
    """המניות של עמוד ישראל: סימול -> שם בעברית וסקטור (הסימול כמו בקישורי #il-<t>)."""
    root = pathlib.Path(__file__).resolve().parent.parent
    st = json.loads((root / "config/israel.json").read_text(encoding="utf-8"))["stocks"]
    return {t: f'{v["he"]} ({t}, בורסת תל אביב) — {v.get("sector", "")}' for t, v in st.items()}


def il_cfg():
    root = pathlib.Path(__file__).resolve().parent.parent
    return json.loads((root / "config/israel.json").read_text(encoding="utf-8"))


def il_names():
    return [v["he"] for v in il_cfg()["stocks"].values()]


def il_port_words():
    """כל השמות והכינויים — למסנן השירות (לוח דוחות וכו' מותר רק על אחת החברות)."""
    return [a for v in il_cfg()["stocks"].values() for a in [v["he"]] + v.get("aliases", [])]


def vc_cfg():
    root = pathlib.Path(__file__).resolve().parent.parent
    return json.loads((root / "content/site/vc.json").read_text(encoding="utf-8"))


def vc_port_words():
    """שמות הקרנות והחברות הגדולות שהן מחזיקות — לניקוד ולמסנן השירות."""
    w = []
    for f in vc_cfg()["funds"]:
        w += [f["t"], f["he"]] + [h[0] for h in f.get("holdings", [])] + f.get("aliases", [])
    return sorted(set(w))


def vc_info():
    """הקרנות לפרומפט: שם, מה היא, והאחזקות הגדולות."""
    return {f["t"]: f'{f["he"]} ({f["name"]}) — קרן הון סיכון סגורה שנסחרת בבורסה · אחזקות גדולות: ' + ", ".join(h[0] for h in f.get("holdings", [])[:6])
            for f in vc_cfg()["funds"]}


def il_queries():
    """שמות חד-משמעיים של 16 החברות (שדה queries) בשאילתות OR מקובצות, 4 בכל שאילתה — לא "הראל" לבד (שם של נער)."""
    n = [f'"{q}"' for v in il_cfg()["stocks"].values() for q in (v.get("queries") or [v["he"]])]
    return [" OR ".join(n[i:i + 4]) for i in range(0, len(n), 4)]


_QUOTES = str.maketrans("", "", "\"'״׳`’")


def alias_hit(text, alias):
    """הכינוי מופיע כמילה שלמה בטקסט (עם אות שימוש עברית אחת-שתיים לפניו: ו/ה/ב/ל/מ/ש/כ); גרשיים מתעלמים."""
    text, alias = text.translate(_QUOTES), alias.translate(_QUOTES)
    if re.search(r"[֐-׿]", alias):
        return re.search(r"(?<![֐-׿A-Za-z])[והבלמשכ]{0,2}" + re.escape(alias) + r"(?![֐-׿A-Za-z])", text) is not None
    return re.search(r"(?<![A-Za-z])" + re.escape(alias) + r"(?![A-Za-z])", text) is not None


def il_ticker_ok(t, src):
    """שוק ישראל: מניה נשארת רק אם אחד הכינויים שלה במקורות, או שהידיעה על כל הענף (המילה "בנק"/"ביטוח" במקורות)."""
    cfg = il_cfg()
    st = cfg["stocks"].get(t)
    if not st:
        return False
    if any(alias_hit(src, a) for a in [st["he"]] + st.get("aliases", [])):
        return True
    words = cfg.get("sector_words", {}).get(st.get("sector"), [])
    return bool(words) and any(w in src.replace("ביטוח לאומי", "") for w in words)


def yahoo_port_feeds(chunk=12):
    """22.12.2026: פיד הכותרות של יאהו לכל מניות התיק (לא רק 4) — יותר קישורים ישירים במקום הפניות Google News,
    כך שגם 'הניתוח המעמיק' יכול לקרוא את הכתבה עצמה. נבדק עם curl: 12 סימולים בבקשה — 18 ידיעות עם קישורים ישירים."""
    try:
        root = pathlib.Path(__file__).resolve().parent.parent
        port = [t for t in json.loads((root / "content/site/meta.json").read_text(encoding="utf-8")).get("portfolio", [])
                if t not in ("NVDA", "MSFT", "AMZN", "GOOGL", "GOOG") and re.fullmatch(r"[A-Z.]{1,6}", t)]
    except Exception:  # noqa: BLE001
        return []
    return [("Yahoo Finance", "https://feeds.finance.yahoo.com/rss/2.0/headline?s=" + ",".join(port[i:i + chunk]) + "&region=US&lang=en-US")
            for i in range(0, len(port), chunk)]


def portfolio_info():
    if MARKET == "il":
        return il_info()
    if MARKET == "vc":
        return vc_info()
    root = pathlib.Path(__file__).resolve().parent.parent
    meta = json.loads((root / "content/site/meta.json").read_text(encoding="utf-8"))
    out = {}
    for t in meta.get("portfolio", []):
        try:
            c = json.loads((root / f"content/companies/{t}.json").read_text(encoding="utf-8"))
            out[t] = f'{c.get("he", t)} ({c.get("name", t)}) — {c.get("role", "")}'[:140]
        except Exception:  # noqa: BLE001
            out[t] = t
    # מי מחזיק במניה (דוחות 13F): ידיעה על קרן או על המנהל שלה נוגעת למניה שהיא מחזיקה
    # (02.12.2026: מותו של באפט סומן "לא נוגע לתיק", אף שברקשייר מחזיקה כ-106 מיליון מניות אלפבית)
    try:
        si = json.loads((root / "data/superinvestors.json").read_text(encoding="utf-8")).get("by_ticker", {})
        for t in out:
            top = sorted(si.get(t, []), key=lambda h: h.get("value") or 0, reverse=True)[:3]
            if top:
                out[t] += " · מחזיקים גדולים: " + ", ".join(h["fund"] + (f' ({h["who"]})' if h.get("who") else "") for h in top)
    except Exception:  # noqa: BLE001
        pass
    return out


# מניה שההסבר עצמו אומר שאין לה קשר — לא מסומנת (03.12.2026: אמזון סומנה עם "אין בכותרות קשר ישיר לאמזון")
NOLINK = re.compile(r"אין[^.]{0,25}קשר|ללא קשר|לא קשור|אינ[הו] קשור|לא נוגע|אינ[הו] נוגע|אין[^.]{0,15}השפעה")


HE_NUM = {"אחד": "1", "אחת": "1", "שניים": "2", "שתיים": "2", "שני": "2", "שתי": "2", "שלושה": "3", "שלוש": "3", "שלושת": "3",
          "ארבעה": "4", "ארבע": "4", "ארבעת": "4", "רביעי": "4", "חמישה": "5", "חמש": "5", "חמשת": "5", "שישה": "6", "שש": "6",
          "שבעה": "7", "שבע": "7", "שמונה": "8", "תשעה": "9", "תשע": "9", "עשרה": "10", "עשר": "10",
          "ששת": "6", "שבעת": "7", "שמונת": "8", "תשעת": "9", "עשרת": "10",
          "ראשון": "1", "שלישי": "3", "חמישי": "5"}


# 23.12: "$1 trillion" → "טריליון דולר" נפסל כ"מספר חסר" — 1 לפני מילת סדר גודל נאמר בעברית במילה לבדה
SCALE_ONE = {"trillion": "טריליון", "billion": "מיליארד", "million": "מיליון", "thousand": "אלף", "hundred": "מאה"}


def lost_title_numbers(title, title_he):
    lost = title_numbers(title) - title_numbers(title_he)
    if "1" in lost:
        for m in re.finditer(r"(?<![\d.,])1\s*(trillion|billion|million|thousand|hundred)\b", title, re.I):
            if SCALE_ONE[m.group(1).lower()] in title_he:
                lost.discard("1")
    return sorted(lost)


def fail_reason(e):
    """23.12: היומן רשם רק "fail" — עכשיו גם הסיבה (HTTP 403, פסק זמן, XML פגום), כדי שאפשר לתקן או להסיר פיד."""
    code = getattr(e, "code", None)
    return f"fail: HTTP {code}" if code else f"fail: {type(e).__name__} {str(e)[:60]}".strip()


def title_numbers(title):
    """המספרים בכותרת (בלי פסיקים) — כולם חייבים להופיע גם בתרגום. מספר שצמוד לאותיות (Q4, H2, 5G) — לא נספר;
    בעברית גם מספר במילים נחשב ("2 Words" → "שתי מילים"; 03.12.2026: הדרישה לספרות בלבד פסלה תרגומים נכונים)."""
    # 23.12: "NIS 2.6b" — "2.6" צמוד לאות לא נספר, אבל הרגקס חזר אחורה ותפס "2" לבד ופסל תרגום נכון. קיצור סדר גודל (b/bn/m/k/tn) — המספר נספר
    title = re.sub(r"(?<=\d)(?:bn|tn|b|m|k|t)\b", " ", title, flags=re.I)
    nums = {n.replace(",", "") for n in re.findall(r"(?<![A-Za-z\d.])\d[\d,]*(?:\.\d+)?(?![A-Za-z\d]|\.\d)", title)}
    for n in list(nums):  # 23.12: "Dec. 22" → "22.12" — תאריך בתרגום מכיל את היום ואת החודש
        m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})", n)
        if m and 1 <= int(m.group(1)) <= 31 and 1 <= int(m.group(2)) <= 12:
            nums |= {str(int(m.group(1))), str(int(m.group(2)))}
    for w in re.findall(r"[\u0590-\u05FF]+", title):
        for _ in range(2):  # 30.12: "כשמונה חודשים" (כ- = בערך) ו"וכשלושה" — עד שתי אותיות שימוש, כולל כ
            if w in HE_NUM:
                break
            w = re.sub(r"^[ובלהמשכ](?=[\u0590-\u05FF]{2})", "", w)
        if w in HE_NUM:
            nums.add(HE_NUM[w])
    return nums


# טור דעה מוצג כדעת הכותב ולא כעובדה (04.12.2026)
OP_ATTR = re.compile(r"לדעת|לטענת|לשיטת|לפי (?:הכותב|הכותבת|הטור)|הכותב|הכותבת|טוען|טוענת|סבור|סבורה|מעריך|מעריכה|קורא|קוראת|מציע|מציעה|מבקר|מבקרת|מזהיר|מזהירה|מצדד|מצדדת|בעמדתו|בעמדתה|לדידו|לדידה")


def salvage_explained(o, it, now=None):
    """הסבר שנפסל: מחיקת המשפטים הפגומים ב'מה קרה'/'למה זה חשוב' (מספר שאינו במקור, ביטוי אסור, סשן, משובש)."""
    import salvage
    from auto_brief import FORBIDDEN
    src = " ".join([it["title"]] + it.get("ctx", {}).get("alts", []) + it.get("ctx", {}).get("descs", []))

    def extra(t):
        return (["אסור"] if any(f in t.lower() for f in FORBIDDEN) else []) + (["מטא"] if meta_hit(t) else [])
    o2, n = salvage.salvage_obj(o, ["what", "why"], src, None, now, extra)
    o2["tickers"] = [x for x in o2.get("tickers") or [] if isinstance(x, dict)]
    for f, mx in (("what", 420), ("why", 480)):  # 30.12: "אורך לא תקין" — הסבר ארוך מדי מקוצר בגבול משפט, לא נפסל
        t = fit_len(o2.get(f, ""), mx)
        if t != (o2.get(f) or ""):
            o2[f], n = t, n + 1
    return o2 if n else None


def fit_len(t, mx):
    """טקסט ארוך מ-mx: משפטים שלמים מההתחלה עד הגבול (לפחות משפט אחד שנכנס)."""
    t = str(t or "").strip()
    if len(t) <= mx:
        return t
    out = ""
    for sen in re.split(r"(?<=[.!?])\s+", t):
        if len(out) + len(sen) + 1 > mx:
            break
        out = (out + " " + sen).strip()
    return out or t


# 30.12: "סכום העסקה לא פורט" / "תנאי העסקה לא פורסמו" — עובדה על העסקה (נפוץ בגיוסים ורכישות), לא הערה על המקור
DEAL_UNDISCLOSED = re.compile(r"(?:סכום|תנאי|שווי|היקף|מחיר|פרטי)\s*(?:ה?(?:עסקה|רכישה|גיוס|סבב|מכירה|הסכם))?\s*(?:לא|אינם|אינו|טרם)\s+"
                              r"(?:פורט|פורטו|פורסם|פורסמו|נחשף|נחשפו|נמסר|נמסרו|הוכרז|הוכרזו)")


def meta_hit(t):
    return META_RX.search(DEAL_UNDISCLOSED.sub(" ", t or ""))


def check_explained(o, it, port, now=None):
    """בדיקה בקוד לכל הסבר: עברית; כל מספר מופיע במקורות (כותרות ותקצירים); מניות רק מהתיק; רמה תקינה; בלי ביטויים אסורים."""
    from auto_brief import unknown_numbers, FORBIDDEN
    src = " ".join([it["title"]] + it.get("ctx", {}).get("alts", []) + it.get("ctx", {}).get("descs", []))
    errs = []
    title_he = it["title"] if it.get("he") else re.sub(r"([\u05d0-\u05ea])\1{2,}", r"\1\1", str(o.get("title_he", "")).strip())
    what, why = strip_source_notes(o.get("what", "")), strip_source_notes(o.get("why", ""))
    if not re.search(r"[\u0590-\u05FF]", title_he + what + why):
        errs.append("לא בעברית")
    not_rel_empty = MARKET in ("il", "vc") and o.get("level") == NOT_REL and not what.strip() and not why.strip()
    # 01.01.2027: ידיעה "לא רלוונטית" בהון סיכון (כתבה כללית בגיקטיים) בלי הסבר — נפסלה על אורך 0; היא פשוט לא מוצגת
    if not not_rel_empty and (not (10 <= len(what) <= 420) or not (15 <= len(why) <= 480)):
        errs.append(f"אורך לא תקין (מה קרה {len(what)} תווים, למה זה חשוב {len(why)})")  # 30.12: האורכים — לאבחון ולמשוב למודל
    bad = unknown_numbers(" ".join([title_he, what, why]), src)
    if bad:
        errs.append(f"מספרים שלא במקור: {bad[:4]}")
    if any(f in (what + why).lower() for f in FORBIDDEN) or (any(f in title_he.lower() for f in FORBIDDEN) and "?" not in title_he):
        errs.append("ביטוי אסור")  # בכותרת מותר כשהיא שאלה של המקור ("האם כדאי לקנות...?")
    if it.get("kind") == "opinion" and not OP_ATTR.search(what):
        errs.append("טור דעה חייב להיות מוצג כדעת הכותב (\"לדעת הכותב...\")")
    m = meta_hit(what + " " + why)
    if m:
        errs.append(f"הערה על המקורות או ניחוש ('{m.group(0)}')")
    errs += session_errs(what + "\n" + why, now, port)
    IL = MARKET == "il"
    FILT = MARKET in ("il", "vc")  # שוקי משנה: "לא רלוונטי" מותר, ועיקרי לא חייב מניה
    level = o.get("level") if o.get("level") in LEVELS + ((NOT_REL,) if FILT else ()) else None
    if not level:
        errs.append("רמה לא תקינה")
    tickers = []
    for x in o.get("tickers") or []:
        t = str((x or {}).get("t", "")).upper()
        how = str((x or {}).get("how", "")).strip()[:160]
        if t in port and how and not unknown_numbers(how, src) and not NOLINK.search(how):
            if IL and (level == NOT_REL or not il_ticker_ok(t, src)):
                continue  # שוק ישראל: מניה בלי כינוי (או ענף) במקורות — לא מסומנת
            if MARKET == "vc" and level == NOT_REL:
                continue
            tickers.append({"t": t, "how": how})
    if level == "כללי" and tickers and MARKET == "us":  # 23.12: "כללי · לא נוגע לתיק" ליד מניה מהתיק — סתירה
        level = "משני"
    if level == "עיקרי" and not tickers and not FILT:  # בישראל עיקרי בלי מניה = מזיז את כל השוק
        errs.append("עיקרי בלי מניה מהתיק")
    lost = [] if it.get("he") else lost_title_numbers(it["title"], title_he)
    if lost:
        errs.append(f"מספר מהכותרת חסר בתרגום (צריך בספרות): {lost[:3]} — '{title_he[:90]}'")  # 30.12: הכותרת שנפסלה — לאבחון
    title_ok = bool(re.search(r"[\u0590-\u05FF]", title_he)) and not unknown_numbers(title_he, src) and len(title_he) <= 220 \
        and not (any(f in title_he.lower() for f in FORBIDDEN) and "?" not in title_he) and not lost
    cat = None
    if MARKET == "vc" and level != NOT_REL:
        cat = o.get("cat") if o.get("cat") in VC_CATS else None
        if not cat:
            errs.append("קטגוריה לא תקינה")
    return errs, {"title_he": title_he, "what": what, "why": why, "tickers": tickers[:5], "level": level, "xv": XV, "title_ok": title_ok, "cat": cat}


# 23.12: הבודק השני החזיר גם ידיעות שמצא תקינות ("וזה מתאים. לא נמצאה...") — הן נפסלו כטעות
NOERR_RX = re.compile(r"לא נמצא(?:ה)? (?:טעות|שגיאה|בעיה)|אין (?:כאן )?(?:טעות|שגיאה|בעיה)|ללא (?:טעות|שגיאה)|וזה מתאים|הכול תקין|הכל תקין|התרגום תקין|התרגום נאמן")


def verify_titles(pairs, model, key, ask, parse_json, log, fixes=None):
    """בודק שני: לכל ידיעה — האם הכותרת בעברית אומרת את מה שאומרת הכותרת באנגלית, ותואמת ל-what. מחזיר {i: סיבה} לפסולות."""
    if not pairs:
        return {}
    prompt = ("אתה בודק תרגומים באתר חדשות כלכליות. לכל ידיעה: כותרת מקור באנגלית, הכותרת בעברית והתיאור בעברית.\n"
              "סמן רק טעות ממשית: שם אדם או חברה שגוי, מגדר שגוי, מספר שגוי או חסר, משמעות שהשתנתה (מי עשה מה למי), "
              "או סתירה בין הכותרת בעברית לתיאור. ניסוח חופשי ותרגום עיתונאי — תקינים.\n"
              "ידיעה עם kind=opinion היא טור דעה: סמן גם אם התיאור (what) מציג את טענות הכותב כעובדה ולא כדעתו (חייב \"לדעת הכותב\" / \"לטענת...\").\n"
              "תיאור שמפרט פחות או יותר מהכותרת (פרט נוסף מהתקצירים, או רק חלק מהכותרת) — אינו סתירה. אל תחזיר ידיעה שבדקת ומצאת תקינה.\n"
              "לכל טעות כתוב ב-problem מה בדיוק שגוי, וב-title_he_fixed כותרת עברית מתוקנת ונאמנה למקור (עם כל המספרים שבכותרת המקור).\n"
              "החזר JSON בלבד: רשימה של {\"i\", \"problem\", \"title_he_fixed\"} רק לידיעות עם טעות (רשימה ריקה אם הכול תקין).\n\n"
              + json.dumps([{"i": k, "title": it["title"], "title_he": it.get("title_he"), "what": it.get("what"), **({"kind": "opinion"} if it.get("kind") == "opinion" else {})} for k, it in pairs], ensure_ascii=False))
    out = None
    for mt in (1500, 3000):  # 30.12: "no valid JSON" — ניסיון חוזר אחד עם יותר מקום (תשובה שנקטעה)
        try:
            res = ask({"model": model, "max_tokens": mt, "messages": [{"role": "user", "content": prompt}]}, key)
            out = parse_json("".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"))
            if isinstance(out, dict):
                out = next((v for v in out.values() if isinstance(v, list)), [])
            break
        except Exception as e:  # noqa: BLE001
            if mt == 3000 or "JSON" not in str(e):
                log["errors"].append(f"בדיקת תרגום: {str(e)[:200]}")
                return None  # הבדיקה לא הושלמה — ההסברים לא עולים (נשארים ממתינים לריצה הבאה)
    ids = {k for k, _ in pairs}
    bad = {}
    for o in out if isinstance(out, list) else []:
        try:
            k = int((o or {}).get("i"))
        except (TypeError, ValueError):
            continue
        prob = str((o or {}).get("problem") or "").strip()
        if k in ids and prob and not NOERR_RX.search(prob):
            bad[k] = prob[:120]
            fx = str((o or {}).get("title_he_fixed") or "").strip()
            if fixes is not None and fx:
                fixes[k] = fx
    return bad


def _title_fix_ok(it, fx, port, now):
    """כותרת מתוקנת מהבודק — עוברת את כל בדיקות הקוד (מספרים מול המקור, מספרי הכותרת, עברית, אורך)."""
    o = {k: it.get(k) for k in ("what", "why", "tickers", "level", "cat")}
    o["title_he"] = fx
    errs, val = check_explained(o, it, port, now)
    return val["title_he"] if not errs and val["title_ok"] else None


def settle_titles(batch, verdict, fixes, attempt, key, ask, parse_json, log, port, now):
    """לכל כותרת שסומנה: כותרת מתוקנת שעוברת את הבדיקות — מחליפה ומתקבלת. בניסיון האחרון, מה שנשאר בלי תיקון
    נבדק שוב במודל החזק; מה שהוא לא מאשר כטעות — מתקבל, ומה שהוא מאשר — מתוקן לפי הצעתו או נפסל."""
    left = {}
    for k, why in verdict.items():
        fx = _title_fix_ok(batch[k], fixes.get(k), port, now) if fixes.get(k) else None
        if fx:
            batch[k]["title_he"] = fx
            log.setdefault("title_fixed", []).append(f'{batch[k]["title"][:60]}: {why[:80]}')
        else:
            left[k] = why
    if not left or not attempt:
        return left
    fixes2 = {}
    v2 = verify_titles([(k, batch[k]) for k in left], os.environ.get("ESCALATE_MODEL") or "claude-sonnet-5-5", key, ask, parse_json, log, fixes2)
    if v2 is None:
        return left
    out = {}
    for k, why in left.items():
        if k not in v2:
            log.setdefault("title_second_ok", []).append(batch[k]["title"][:60])
            continue
        fx = _title_fix_ok(batch[k], fixes2.get(k), port, now) if fixes2.get(k) else None
        if fx:
            batch[k]["title_he"] = fx
            log.setdefault("title_fixed", []).append(f'{batch[k]["title"][:60]}: {v2[k][:80]}')
        else:
            out[k] = v2[k]
    return out


def model_turn():
    """האם ריצה זו רשאית לקרוא למודל (כל news_every_h שעות בשעון ישראל; האיסוף עצמו רץ כל שעה)."""
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    from ai_schedule import news_model_allowed
    return news_model_allowed()


def _tnorm(t):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\u0590-\u05ff%. ]", " ", str(t or "").lower())).strip()


def merge_day(fresh, kept, n):
    """ידיעות היום מהריצה הזו + ידיעות שכבר היו ברשימה (בלי כפילות לפי קישור או כותרת כמעט זהה). קודם החדשות לפי הדירוג,
    ואחריהן הקיימות; בארה״ב המיון לפי רמה והחיתוך ל-10 נעשים אחרי ההסבר."""
    import difflib
    out, seen = [], []
    for i in fresh + kept:
        t = _tnorm(i.get("title"))
        if i["link"] in {o["link"] for o in out} or any(difflib.SequenceMatcher(None, t, x).ratio() >= 0.9 for x in seen):
            continue
        out.append(i); seen.append(t)
    return out[:max(n, len(kept))]


def reuse_explained(it, prevs, thr=0.9):
    """הסבר של ידיעה זהה שכבר הוסברה (כותרת כמעט זהה) — עובר שוב את כל הבדיקות מול המקורות של הידיעה הזו לפני שימוש."""
    import difflib
    t = _tnorm(it.get("title"))
    if len(t) < 20:
        return None
    port = None
    for p in prevs:
        if not p.get("level") or not p.get("what"):
            continue
        if difflib.SequenceMatcher(None, t, _tnorm(p.get("title"))).ratio() < thr:
            continue
        try:
            port = port if port is not None else portfolio_info()
            errs, val = check_explained({k: p.get(k) for k in ("title_he", "what", "why", "tickers", "level")}, it, port, utcnow())
        except Exception:  # noqa: BLE001
            continue
        if not errs:
            return dict(p, **{f: val[f] for f in EXPLAIN_FIELDS if f in val})
    return None


def explain_news(items, keep):
    """לכל ידיעה: כותרת בעברית, מה דווח, מה ההשלכות, אילו מניות בתיק מושפעות, ורמת חשיבות (עיקרי / משני / כללי).
    רק מהכותרות והתקצירים של כל האתרים שדיווחו — בלי פרטים שלא בהם. כל ידיעה מוסברת פעם אחת (נשמר מהקובץ הקיים).
    מחזיר רישום: כמה הוסברו, כמה נפסלו ולמה — כדי שכשל לא יהיה שקט (qa_check ו-self-heal קוראים אותו)."""
    log = {"explained": 0, "cached": 0, "rejected": [], "errors": [], "pending": 0}
    # הסבר מהגרסה הנוכחית — נשמר; ידיעה שנכשלה 3 פעמים — נשארת עם הכותרת בעברית בלבד, בלי ניסיון נוסף
    prev = {x["link"]: x for lst in keep.values() for x in lst if (x.get("level") and x.get("xv") == XV) or x.get("xt", 0) >= 3}
    tries = {x["link"]: x.get("xt", 0) for lst in keep.values() for x in lst if x.get("xt")}
    todo, seen = [], set()
    for it in items:
        for f in EXPLAIN_FIELDS:  # הסבר מגרסה ישנה — לא מוצג עד שיוסבר מחדש
            if not prev.get(it["link"]):
                it.pop(f, None)
        if it["link"] not in prev:  # 22.12: אותה ידיעה בקישור אחר (Google News → קישור ישיר, או מקור נוסף) — לא מסבירים שוב
            twin = reuse_explained(it, prev.values())
            if twin:
                prev[it["link"]] = twin
                log["reused"] = log.get("reused", 0) + 1
        pv = prev.get(it["link"])
        if pv and pv.get("what") and pv.get("why") and not (strip_source_notes(pv["what"]) and strip_source_notes(pv["why"])):
            prev.pop(it["link"])  # כל ההסבר היה הערה על המקור — מוסבר מחדש
            for f in EXPLAIN_FIELDS:
                it.pop(f, None)
        if it["link"] in prev:
            for f in EXPLAIN_FIELDS + ("xt",):
                if prev[it["link"]].get(f) is not None:
                    it[f] = prev[it["link"]].get(f)
            for f in ("what", "why"):  # הסבר שנשמר לפני 21.12 — בלי הערות על המקור
                if it.get(f):
                    it[f] = strip_source_notes(it[f])
            log["cached"] += 1
        elif it["link"] not in seen:
            seen.add(it["link"]); todo.append(it)
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not todo:
        return log
    if not model_turn():  # לא תור של המודל (config/ai_schedule.json): הידיעות נשארות ממתינות ויוסברו בריצה הבאה שבה המודל נקרא
        log["pending"] = len(todo)
        return log
    if not key:
        log["errors"].append("אין ANTHROPIC_API_KEY — הידיעות לא הוסברו"); log["pending"] = len(todo)
        return log
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    from auto_brief import ask, parse_json
    port = portfolio_info()
    model = os.environ.get("BRIEF_MODEL") or "claude-haiku-5-5"
    now_ = utcnow()
    def run_batch(batch):
        batch_errs = []
        for attempt in range(2):
            pending = [it for it in batch if not it.get("level")]
            if not pending:
                break
            prompt = (
                "אתה עורך חדשות כלכליות באתר מחקר בעברית. לכל ידיעה קיבלת את הכותרת, כותרות של אתרים נוספים שדיווחו עליה ותקצירים אם יש.\n"
                "כתוב לכל ידיעה:\n"
                "- title_he: כותרת בעברית עיתונאית, נאמנה למקור (אם המקור בעברית — העתק אותו). כל מספר בכותרת המקור — גם בתרגום, כולל שמות מדדים (S&P 500, נאסד״ק 100) ושמות חברות באותיות לטיניות שלמות (SpaceX, לא 'ספייסX').\n"
                "  שמות אנשים — תעתיק מדויק של השם במקור (Alice → אליס), באותו מגדר, וזהה בכותרת ובהסבר.\n"
                "- what: מה דווח — משפט או שניים, רק ממה שמופיע בכותרות ובתקצירים. בלי פרטים, שמות או מספרים שלא מופיעים בהם.\n"
                "  כתוב כמו כתב: על האירוע עצמו. אסור להזכיר כותרות, תקצירים, מקורות או חוסר בפרטים, ואסור לנחש (\"כנראה\").\n"
                "  ביטוי עמום (למשל \"11 for 11\") — אל תפרש; כתוב רק מה שוודאי. כותרות נוספות שאינן בבירור אותו אירוע — התעלם מהן.\n"
                "  כותרת מסקרנת שמסתירה את התוכן (\"This Will Happen Next\", \"Here's Why\", \"Here's What\", \"What It Means\"): תרגם מילולית\n"
                "  (\"וול סטריט אומרת מה יקרה עכשיו\"), ואל תנחש מה מוסתר — לא כיוון, לא תחזית. what ו-why — רק מה שידוע בוודאות, גם אם זה משפט קצר.\n"
                "  אל תכתוב את המילים \"כותרת\", \"תקציר\" או \"מקור\" — כתוב על האירוע עצמו.\n"
                "- why: ההשלכות — למה זה חשוב למשקיעים ולשוק, משפט או שניים. זה ניתוח: בלי מספרים חדשים, בלי המלצות ובלי עצות (\"כדאי לבחון\").\n"
                "  כל המניות בתיק נסחרות בבורסה (גם אנתרופיק) — אל תתאר אף אחת מהן כחברה פרטית.\n"
                "- ידיעה עם kind=opinion היא טור דעה (לא ידיעה): what ו-why חייבים להציג את הטענות כדעת הכותב — \"לדעת הכותב/ת...\", \"לטענת...\", \"הכותב סבור ש...\" — לעולם לא כעובדה. אל תכתוב \"דווח ש\" על טור.\n"
                "- tickers: רק מניות מהתיק שהידיעה נוגעת בהן באמת (ישירות או דרך לקוח/ספק/מתחרה/מאקרו), לכל אחת how — חצי משפט איך.\n"
                "  מניה שאין לה קשר ברור — אל תכלול אותה בכלל (לא לכתוב \"אין קשר ישיר\").\n"
                "  ידיעה על קרן או מנהל שמופיעים ב\"מחזיקים גדולים\" של מניה (למשל ברקשייר ומייסדה) נוגעת למניה הזו.\n"
                + ("- level: \"עיקרי\" — נוגע ישירות לאחת מ-16 המניות הישראליות ברשימה או מזיז את כל השוק הישראלי (ריבית בנק ישראל, שקל, ת״א 35, מלחמה וביטחון, תקציב); \"משני\" — נוגע בעקיפין; \"כללי\" — עוסק בכלכלה או בשוק ההון הישראליים אבל לא נוגע לרשימה;\n"
                   "  \"לא רלוונטי\" — לא עוסק במשק הישראלי, בשוק ההון הישראלי או בחברות ישראליות (למשל מטבע זר, חברה זרה, אדם פרטי בעל שם דומה לשם חברה). tickers: רק חברה שמופיעה בשמה במקורות (או ענף בנקים/ביטוח כשהידיעה עליו).\n"
                   "הרשימה היא 16 מניות בבורסה בתל אביב (לא תיק אמריקאי). \"tickers\" — הסימולים כפי שברשימה.\n" if MARKET == "il" else
                   "- level: \"עיקרי\" — גיוס, עסקה או הנפקה גדולים בעולם ההון סיכון, או ידיעה על אחת משלוש הקרנות ברשימה או על חברה גדולה שהן מחזיקות; \"משני\" — גיוס, עסקה או טכנולוגיה חדשה של חברה אחרת;\n"
                   "  \"כללי\" — עוסק בסטארטאפים או בהון סיכון באופן כללי; \"לא רלוונטי\" — לא עוסק בסטארטאפים, בהון סיכון, בגיוסים, בעסקאות, בהנפקות או בטכנולוגיה חדשה.\n"
                   "  \"התיק\" כאן הוא שלוש קרנות הון סיכון שנסחרות בבורסה (DXYZ, VCX, RVI). tickers: רק קרן שהידיעה עליה או על חברה שהיא מחזיקה (לפי \"אחזקות גדולות\"), עם how — איך.\n"
                   "- cat: אחד מ: \"גיוס\" (סבב גיוס של חברה), \"עסקה\" (מיזוג, רכישה או מכירת מניות בשוק המשני), \"הנפקה\" (הנפקה ראשונית או כוונה להנפיק), \"טכנולוגיה\" (מוצר או טכנולוגיה חדשה), \"קרנות\" (קרנות הון סיכון ומשקיעים), \"דוח\" (דוח, נתונים או סקר על השוק).\n" if MARKET == "vc" else
                   "- level: \"עיקרי\" — נוגע ישירות למניה בתיק או מזיז את כל השוק; \"משני\" — נוגע בעקיפין; \"כללי\" — לא נוגע לתיק.\n")
                +
                "שמות חברות בעברית כמקובל (אנבידיה, מיקרוסופט...). בקיצורים עבריים השתמש בגרשיים ״. בלי הערות על המקורות או על ההוראות.\n"
                + ("תיקון: בניסיון הקודם נפסלו — " + "; ".join(f'{x["i"]}: {x["e"]}' for x in batch_errs) + "\n" if attempt and batch_errs else "")
                + session_block(now_)
                + "החזר JSON בלבד: רשימה של {\"i\", \"title_he\", \"what\", \"why\", \"tickers\": [{\"t\", \"how\"}], \"level\"" + (", \"cat\"" if MARKET == "vc" else "") + "}.\n\n"
                + "התיק: " + json.dumps(port, ensure_ascii=False) + "\n\nהידיעות:\n"
                + json.dumps([{"i": k, "title": it["title"], "other_headlines": it.get("ctx", {}).get("alts", []),
                               "summaries": it.get("ctx", {}).get("descs", []), "sources": it.get("sources", []),
                               **({"kind": "opinion"} if it.get("kind") == "opinion" else {})}
                              for k, it in enumerate(batch) if not it.get("level")], ensure_ascii=False))
            batch_errs = []
            try:
                res = ask({"model": model, "max_tokens": 6000, "messages": [{"role": "user", "content": prompt}]}, key)
                out = parse_json("".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"))
                if isinstance(out, dict):  # {"items": [...]} או דומה
                    out = next((v for v in out.values() if isinstance(v, list)), [])
            except Exception as e:  # noqa: BLE001
                log["errors"].append(f"מודל: {str(e)[:200]}")
                continue
            accepted = []
            for o in out if isinstance(out, list) else []:
                try:
                    it = batch[int(o.get("i"))]
                except (TypeError, ValueError, IndexError):
                    continue
                if it.get("level"):
                    continue
                errs, val = check_explained(o, it, port, now_)
                if errs and attempt:  # לא נשארים טקסטים שלא חודשו (22.12): מוחקים רק את המשפטים הפגומים ובודקים שוב
                    o2 = salvage_explained(o, it, now_)
                    if o2:
                        e2, v2 = check_explained(o2, it, port, now_)
                        if not e2:
                            errs, val = [], v2
                            log.setdefault("salvaged", []).append(it["title"][:60])
                if errs:
                    batch_errs.append({"i": o.get("i"), "e": ", ".join(errs)})
                    if attempt:
                        log["rejected"].append(f'{it["title"][:60]}: {", ".join(errs)}')
                        it["xt"] = tries.get(it["link"], 0) + 1
                        if val["title_ok"] and not it.get("he"):
                            it["title_he"] = val["title_he"]  # לפחות כותרת בעברית, בלי הסבר
                    continue
                for f in EXPLAIN_FIELDS:
                    if val.get(f) is not None or f != "cat":
                        it[f] = val.get(f)
                it.pop("xt", None)
                accepted.append(int(o.get("i")))
            # בדיקה שנייה (עורך נוסף): הכותרת בעברית נאמנה לכותרת באנגלית ותואמת להסבר — שם, מגדר, מספר, משמעות
            fixes = {}
            verdict = verify_titles([(k, batch[k]) for k in accepted if not batch[k].get("he") or batch[k].get("kind") == "opinion"], model, key, ask, parse_json, log, fixes)
            if verdict:  # 23.12: לא פוסלים על הכותרת — מתקנים אותה, ובניסיון האחרון מבקשים חוות דעת שנייה ממודל חזק יותר
                verdict = settle_titles(batch, verdict, fixes, attempt, key, ask, parse_json, log, port, now_)
            if verdict is None:  # בלי בדיקה שנייה — לא מפרסמים; הידיעות נשארות ממתינות (בלי לספור ניסיון)
                for k in [k for k in accepted if not batch[k].get("he") or batch[k].get("kind") == "opinion"]:
                    for f in EXPLAIN_FIELDS:
                        batch[k].pop(f, None)
                    accepted.remove(k)
                verdict = {}
            for k, why in verdict.items():
                it = batch[k]
                batch_errs.append({"i": k, "e": f"תרגום הכותרת לא נאמן: {why}"})
                for f in EXPLAIN_FIELDS:
                    it.pop(f, None)
                accepted.remove(k)
                if attempt:
                    log["rejected"].append(f'{it["title"][:60]}: תרגום הכותרת לא נאמן ({why})')
                    it["xt"] = tries.get(it["link"], 0) + 1
            log["explained"] += len(accepted)

    # ארבע קבוצות במקביל — הריצה הראשונה (100 ידיעות) נגמרת בכשתי דקות, בתוך מגבלת הזמן של תהליך החדשות
    with ThreadPoolExecutor(4) as ex:
        list(ex.map(run_batch, [todo[i:i + 8] for i in range(0, len(todo), 8)]))
    # אותה ידיעה מופיעה בכמה ימים — מעתיקים את ההסבר לכל ההופעות
    done = {it["link"]: it for it in todo if it.get("level") or it.get("title_he")}
    for it in items:
        if not it.get("level") and it["link"] in done and it is not done[it["link"]]:
            for f in EXPLAIN_FIELDS + ("xt",):
                if done[it["link"]].get(f) is not None:
                    it[f] = done[it["link"]][f]
    log["pending"] = sum(1 for it in todo if not it.get("level"))
    return log


DV = 1  # גרסת "תמונת היום" — שינוי בהנחיה/בבדיקות מייצר מחדש
DIGEST_MIN_ITEMS = 3


def digest_sig(items):
    import hashlib
    return hashlib.sha1((str(DV) + str(XV) + MARKET + "|".join(sorted(i["link"] for i in items))).encode()).hexdigest()[:12]


def session_block(now):
    """הנחיה + עובדות מצב המסחר (ריק בשוק הישראלי)."""
    if MARKET != "us" or now is None:
        return ""
    import market_session
    return market_session.SESSION_PROMPT + "market_session: " + json.dumps(market_session.text_facts(now), ensure_ascii=False) + "\n"


def utcnow():
    import market_session
    return market_session.now_utc()


def session_errs(text, now, port=None):
    """מסחר מוקדם/מאוחר מול סשן רגיל — רק בשוק האמריקאי (market_session.check_text)."""
    if MARKET != "us" or now is None:
        return []
    import market_session
    names = [str(v).split(" (")[0] for v in (port or {}).values()] + [f" {k} " for k in (port or {})] + [f"({k})" for k in (port or {})]
    return market_session.check_text(text, now, names, strict=True)


def check_digest(text, items, now=None):
    """בדיקה בקוד לפסקת "תמונת היום": עברית, אורך, כל מספר מופיע בידיעות (כותרות, תקצירים, הסברים), בלי ביטויים אסורים, הערות על מקורות או עצות."""
    from auto_brief import unknown_numbers, FORBIDDEN
    errs = []
    text = (text or "").strip()
    if not re.search(r"[\u0590-\u05FF]", text):
        errs.append("לא בעברית")
    if not (120 <= len(text) <= 750):
        errs.append("אורך לא תקין")
    src = " ".join(" ".join([i["title"], i.get("title_he") or "", i.get("what") or "", i.get("why") or ""] + i.get("ctx", {}).get("alts", []) + i.get("ctx", {}).get("descs", [])) for i in items)
    bad = unknown_numbers(text, src)
    if bad:
        errs.append(f"מספרים שלא במקור: {bad[:4]}")
    if any(f in text.lower() for f in FORBIDDEN):
        errs.append("ביטוי אסור")
    m = META_RX.search(text)
    if m:
        errs.append(f"הערה על המקורות או ניחוש ('{m.group(0)}')")
    errs += session_errs(text, now, portfolio_info() if now else None)
    return errs


def make_digest(items, model, key, ask, parse_json, log, now=None):
    """פסקה אחת בעברית שמסכמת את ידיעות היום לפי נושאים — רק ממה שבידיעות המוסברות. נכשל בבדיקה פעמיים → None (הקטע מוסתר)."""
    rows = [{"title": i.get("title_he") or i["title"], "what": i.get("what"), "why": i.get("why"), "level": i.get("level"),
             **({"kind": "opinion"} if i.get("kind") == "opinion" else {})} for i in items if i.get("what")]
    prev = ""
    for _ in range(2):
        prompt = ("אתה עורך חדשות כלכליות באתר מחקר בעברית. לפניך ידיעות היום (כותרת, מה דווח, השלכות).\n"
                  "כתוב פסקה אחת בעברית (3-5 משפטים, עד 600 תווים) בכותרת \"תמונת היום\" — סיכום לפי נושאים: מה היה הנושא המרכזי, מה עוד קרה ומה המשותף.\n"
                  "כללים: רק ממה שמופיע בידיעות; כל מספר חייב להופיע בהן (עדיף בלי מספרים); בלי המלצות ובלי עצות; בלי ניחושים; "
                  "בלי להזכיר \"ידיעות\", \"כותרות\" או מקורות; ידיעה עם kind=opinion מציגים כדעת הכותב ולא כעובדה; אל תפרט כל ידיעה — נושאים בלבד.\n"
                  + (f"תיקון: הניסיון הקודם נפסל — {prev}\n" if prev else "")
                  + session_block(now)
                  + "החזר JSON בלבד: {\"digest\": \"...\"}\n\n" + json.dumps(rows, ensure_ascii=False))
        try:
            res = ask({"model": model, "max_tokens": 900, "messages": [{"role": "user", "content": prompt}]}, key)
            out = parse_json("".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"))
            text = str((out or {}).get("digest", "")).strip() if isinstance(out, dict) else ""
        except Exception as e:  # noqa: BLE001
            log["errors"].append(f"תמונת היום: {str(e)[:200]}")
            return None
        errs = check_digest(text, items, now)
        if not errs:
            return text
        prev = ", ".join(errs)
    log["rejected"].append(f"תמונת היום: {prev}")
    return None


def digest_days(all_days, old_days, log):
    """day["digest"] לכל יום עם לפחות DIGEST_MIN_ITEMS ידיעות מוסברות. נשמר לפי חתימת הקישורים — נוצר מחדש רק כשהרשימה השתנתה.
    מחזיר {date: (digest, sig)}; יום בלי פסקה תקינה — לא מופיע (הקטע מוסתר)."""
    out, todo = {}, []
    for d, items in all_days.items():
        ex = [i for i in items if i.get("what")]
        if len(ex) < DIGEST_MIN_ITEMS:
            continue
        sig = digest_sig(ex)
        o = old_days.get(d.strftime("%d.%m.%Y")) or {}
        if o.get("digest") and o.get("dsig") == sig:
            out[d] = (o["digest"], sig)
        else:
            todo.append((d, ex, sig))
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not todo or not key or not model_turn():
        return out
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    from auto_brief import ask, parse_json
    model = os.environ.get("BRIEF_MODEL") or "claude-haiku-5-5"
    def one(t):
        return t, make_digest(t[1], model, key, ask, parse_json, log, utcnow() if t[0] == dt.datetime.now(TZ).date() else None)
    with ThreadPoolExecutor(4) as ex_:
        for (d, _, sig), text in ex_.map(one, todo):
            if text:
                out[d] = (text, sig)
    return out


def link_gate(all_days, keep_links, pool, ck, day_key):
    """שער קישורים: Google News → קישור ישיר מהפידים (אם יש; אחרת נשארת); מצב רך: חדשות חדשות וקיימות מוסרות/מוסתרות רק אם הקישור מת (החדשות נבדקות קודם, אחר כך הישנות). מחזיר רשימת מוסתרות (הרשומות נשמרות, לא נמחקות)."""
    ents = [(d, i) for d in all_days for i in all_days[d]]
    for d, i in ents:
        if lk.is_gn(i["link"]):
            l = lk.match_direct({"title": i["title"], "src": i["src"], "_d": d}, pool)
            if l:
                i["link"] = l; ck.stats["replaced"] += 1
                if is_direct(l): i["dom"] = domain(l)
                if i.get("tr"): i["tr"] = "https://translate.google.com/translate?sl=auto&tl=iw&u=" + urllib.parse.quote(l, safe="")
    new = sorted((e for e in ents if e[1]["link"] not in keep_links), key=lambda e: (e[0], e[1].get("time", "")), reverse=True)
    old = sorted((e for e in ents if e[1]["link"] in keep_links), key=lambda e: (e[0], e[1].get("time", "")))
    out, gone = [], set()
    for d, i in new:
        if not ck.publishable(i["link"]):
            gone.add(id(i)); ck.stats["dropped"] += 1
    for d, i in old:
        if not ck.keep_visible(i["link"]):
            gone.add(id(i)); ck.stats["hidden"] += 1
            out.append({"date": day_key(d), "why": "dead", "item": i})
    for d in all_days:
        all_days[d] = [i for i in all_days[d] if id(i) not in gone]
    return out


def main(out="data/hotnews.json", *flags):
    global MARKET, PORT
    global XV
    if flags[:2] == ("--market", "il"):
        MARKET = "il"; PORT = il_port_words(); XV = XV_IL
    elif flags[:2] == ("--market", "vc"):
        MARKET = "vc"; PORT = vc_port_words(); XV = XV_VC
    today = dt.datetime.now(TZ).date()
    days = [today - dt.timedelta(days=i) for i in range(10)]
    # ימים קודמים לא משתנים: נאספים מחדש רק היום ואתמול; השאר נשמרים מהקובץ הקיים (חוסך ~80% מהבקשות ומזמן הריצה).
    # ריצה מלאה: אם אין קובץ, או ב-07:xx (פעם ביום).
    keep = {}
    try:
        old = json.loads(pathlib.Path(out).read_text(encoding="utf-8"))
        keep = {r["date"]: r["items"] for r in old.get("days", [])}
    except Exception:  # noqa: BLE001
        pass
    dirty = any(i.get("pay") or not allowed(i.get("src"), i.get("link")) or not relevant(i["title"], i.get("link", ""), i.get("src")) or clean_title(i["title"]) != i["title"]
                for lst in keep.values() for i in lst)  # ימים ישנים עם פריט שלא עובר את המסננים (כולל חומת תשלום) — נבנים מחדש
    keep = {k: [i for i in v if allowed(i.get("src"), i.get("link")) and not i.get("pay")] for k, v in keep.items()}
    full = not keep or dirty or dt.datetime.now(TZ).hour == 7 or os.environ.get("NEWS_FULL")
    fetch_days = days if full else days[:2]
    qhe, qen = (IL_Q_HE + il_queries(), IL_Q_EN) if MARKET == "il" else (VC_Q_HE, VC_Q_EN) if MARKET == "vc" else (Q_HE, Q_EN)
    import feedpool
    # 23.12 (המשתמש): הידיעות מהפידים של האתרים עצמם (למטה); חיפוש Google News — רק בחירום (USE_GOOGLE_NEWS=1)
    jobs = ([(q, d, True) for d in fetch_days for q in qhe] + [(q, d, False) for d in fetch_days for q in qen]) if feedpool.use_google() else []
    try:
        feedpool.refresh()  # מאגר משותף (data/feedpool.json) לחדשות לכל חברה, לרגולציה ולעמודי הרקע
    except Exception as e:  # noqa: BLE001
        print(f"feedpool: {e}", file=sys.stderr)
    by_day = {d: [] for d in days}; fails = 0
    with ThreadPoolExecutor(8) as ex:
        for (q, d, he), res in zip(jobs, ex.map(lambda j: (lambda: gnews(*j)), jobs)):
            try: items = res()
            except Exception: fails += 1; continue
            by_day[d] += [i for i in items if i["t"].date() == d]
    feed_stats = {}
    for src, url, *o in (DIRECT_IL if MARKET == "il" else DIRECT_VC if MARKET == "vc" else DIRECT + yahoo_port_feeds()):
        o = o[0] if o else {}
        try:
            n_feed = 0
            for i in parse(get(url), src, o.get("tz"), o.get("only")):
                if o.get("port") and not port_hit(i["title"] + " " + (i.get("desc") or "")):
                    continue
                if i["t"].date() in by_day: by_day[i["t"].date()].append(dict(i, direct=True)); n_feed += 1
            feed_stats[url[:90]] = n_feed
        except Exception as e: fails += 1; feed_stats[url[:90]] = fail_reason(e)  # פיד חסום/לא זמין — מדלגים (נרשם ביומן עם הסיבה)
    ck = lk.Checker(dict((old.get("linkcache") or {}) if keep else {}))
    pool = [{"title": i["title"], "src": i["src"], "link": i["link"], "_d": i["t"]} for d in by_day for i in by_day[d] if i.get("direct") and lk.host_ok(i["link"])] + \
           [{"title": i["title"], "src": i["src"], "link": i["link"], "_d": r["date"]} for r in (old.get("days", []) if keep else []) for i in r["items"] if lk.host_ok(i["link"])]
    for d in fetch_days:  # הפניות Google News: קישור ישיר מהפידים, ואם אין — לא נכנסות לבחירה
        rest = []
        for i in by_day[d]:
            if lk.is_gn(i["link"]):
                l = lk.match_direct({"title": i["title"], "src": i["src"], "_d": i["t"]}, pool)
                if l:
                    i["link"] = l; i["direct"] = True; ck.stats["replaced"] += 1
            rest.append(i)
        by_day[d] = rest
    paycache = dict((old.get("paycache") or {}) if keep else {})
    try:  # מטמון חומות התשלום של השוק השני (16.12: כתבת גלובס סומנה למנויים בישראל ולא בארה״ב)
        other = json.loads((pathlib.Path(__file__).resolve().parent.parent / ("data/hotnews.json" if MARKET == "il" else "data/hotnews_il.json")).read_text(encoding="utf-8")).get("paycache") or {}
        for k2, v2 in other.items():
            paycache.setdefault(k2, v2)
    except Exception:  # noqa: BLE001
        pass
    paywall_check([i for d in fetch_days for i in by_day[d]], paycache)
    il = MARKET in ("il", "vc")  # שוקי משנה: מועמדות נוספות, ו"לא רלוונטי" מוסר
    N = IL_CAND if il else US_CAND  # 23.12: בארה״ב 14 מועמדות — אחרי ההסבר עיקרי ומשני קודמים ונשארות 10
    # שוק ישראל: ידיעות שכבר נקבע שאינן רלוונטיות (באותה גרסה) לא מוסברות שוב כל שעה
    skip = {x["link"] for r in (old.get("days", []) if keep else []) for x in r.get("irrelevant", []) if x.get("xv") == XV} if il else set()
    def day_items(d):
        k = d.strftime("%d.%m.%Y")
        if d in fetch_days:
            pool_d = by_day[d] if il else [i for i in by_day[d] if not il_local(i["title"])]  # 22.12: לא ידיעות מקומיות ב-10 של ארה״ב
            fresh = [i for i in top10(pool_d, N) if i["link"] not in skip]
            kept = [i for i in keep.get(k, []) if not i.get("pay") and (il or not il_local(i["title"]))]
            # 23.12: יום קודם שהפידים מכסים חלקית החליף רשימה מלאה (22.12 ירד מ-5 ל-3) — מאחדים: הקיימות נשארות, החדשות משלימות
            return merge_day(fresh, kept, N)
        return [i for i in (keep.get(k) or []) if not i.get("pay")] or top10(by_day[d], N)
    all_days = {d: day_items(d) for d in days}
    keep_links = {i["link"] for v in keep.values() for i in v}
    new_hidden = link_gate(all_days, keep_links, pool, ck, lambda d: d.strftime("%d.%m.%Y"))
    xlog = explain_news([it for d in days for it in all_days[d]], keep)
    xlog["links"] = ck.summary()
    dropped = {}
    if il:  # מסירים "לא רלוונטי", ממיינים עיקרי קודם (יציב) ומשאירים 10
        RK = {"עיקרי": 0, "משני": 1, "כללי": 2}
        for d in days:
            dropped[d] = [{"link": i["link"], "xv": XV} for i in all_days[d] if i.get("level") == NOT_REL]
            rest = [i for i in all_days[d] if i.get("level") != NOT_REL]
            all_days[d] = sorted(rest, key=lambda i: RK.get(i.get("level"), 1))[:10]
        for d in days:  # הסרות של ימים שלא נאספו מחדש נשמרות
            if d not in fetch_days:
                dropped[d] = [x for r in old.get("days", []) if r["date"] == d.strftime("%d.%m.%Y") for x in r.get("irrelevant", [])] if keep else []
    if not il:  # ידיעה שנוגעת לתיק לפני ידיעה כללית (שוק זר, מדד) ולפני ידיעה שעוד לא הוסברה; נשארות 10
        RKU = {"עיקרי": 0, "משני": 1, "כללי": 2}
        for d in days:
            if d in fetch_days:
                all_days[d] = sorted(all_days[d], key=lambda i: RKU.get(i.get("level"), 3))[:10]
    dg = {} if MARKET == "vc" else digest_days(all_days, {r["date"]: r for r in old.get("days", [])} if keep else {}, xlog)
    xlog["digests"] = len(dg)
    xlog["feeds"] = feed_stats  # כמה ידיעות הגיעו מכל פיד פתוח (fail = חסום/לא זמין)
    dkeys = {d.strftime("%d.%m.%Y") for d in days}
    hidden = [h for h in ((old.get("hidden") or []) if keep else []) if h.get("date") in dkeys and h["item"]["link"] not in {x["item"]["link"] for x in new_hidden}] + new_hidden
    live = {i["link"] for d in days for i in by_day[d]} | {i["link"] for d in days for i in all_days[d]} | {h["item"]["link"] for h in hidden}
    # 22.12: מאגר קישורים ישירים (לא Google News) מהימים האחרונים — ל"ניתוח המעמיק", שצריך לקרוא את הכתבה עצמה.
    # רוב 10 החמות הן הפניות Google News שאי אפשר לפתוח; הניתוח לוקח קודם מהחמות ואז מכאן (רק כתבות שמזכירות מניה מהתיק).
    dpool = []
    if True:  # 23.12: גם בישראל — לניתוח המלא של החמות
        seen_l = set()
        for d in fetch_days:
            for i in by_day[d]:
                l = i.get("link", "")
                if not is_direct(l) or l in seen_l or i.get("pay") or not allowed(i.get("src", ""), l):
                    continue
                seen_l.add(l)
                dpool.append({"title": i["title"], "link": l, "src": i["src"], "date": i["t"].strftime("%d.%m.%Y"), "time": i["t"].strftime("%H:%M")})
        dpool = sorted(dpool, key=lambda x: (x["date"][6:] + x["date"][3:5] + x["date"][:2], x["time"]), reverse=True)[:80]
    result = {"generated": dt.datetime.now(TZ).isoformat(timespec="minutes"), "log": xlog, **({"direct_pool": dpool} if dpool else {}),
              "paycache": {k: v for k, v in paycache.items() if k in live},  # לפי כתובת — כל כתובת נבדקת פעם אחת
              "linkcache": {k: v for k, v in ck.cache.items() if k in live}, "hidden": hidden,  # hidden: ידיעות שהוסתרו (קישור מת/הפניה שלא נפתרה) — הרשומה נשמרת
              "days": [{"date": d.strftime("%d.%m.%Y"), "items": all_days[d], **({"digest": dg[d][0], "dsig": dg[d][1]} if d in dg else {}),
                        **({"irrelevant": dropped[d]} if dropped.get(d) else {})} for d in days if all_days[d]]}
    if not result["days"] or not result["days"][0]["items"] and len(result["days"]) < 3:
        print("FAIL: no news collected", fails, file=sys.stderr); return 1
    pathlib.Path(out).write_text(json.dumps(__import__("auto_brief").fix_signs_obj(result), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print({r["date"]: len(r["items"]) for r in result["days"]}, "fails:", fails)
    return 0

if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
