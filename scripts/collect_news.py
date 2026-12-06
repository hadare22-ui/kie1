#!/usr/bin/env python3
"""10 החדשות הכלכליות החמות לכל יום ב-10 הימים האחרונים -> data/hotnews.json.
מקור: Google News RSS (שאילתות לפי יום) + פידים ישירים — ונשארות רק ידיעות מהאתרים המוגדרים (ALLOWED).
"חם" = מספר האתרים השונים שמדווחים על אותו נושא באותו יום (+ בונוס למניות התיק). רץ כל שעה ב-GitHub Actions."""
import os
import datetime as dt, email.utils, html, json, pathlib, re, sys, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

Q_HE = ["בורסה", "כלכלה", "וול סטריט", "ריבית", "מניות", "שוק ההון"]
Q_EN = ["stock market", "Wall Street", "Federal Reserve", "earnings", "Nvidia OR Microsoft OR Amazon OR Alphabet", "oil prices OR treasury yields"]
DIRECT = [("גלובס", "https://www.globes.co.il/webservice/rss/rssfeeder.asmx/FeederNode?iID=2"),
          ("CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664"),  # Finance
          ("CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258"),  # Economy
          ("MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_topstories")]
# שוק ישראל (--market il): שאילתות על הבורסה בתל אביב; "התיק" = 16 המניות של עמוד ישראל (config/israel.json)
IL_Q_HE = ["בורסת תל אביב", 'ת"א 35', 'ת"א 125', "מדד הבנקים", "בנק ישראל ריבית", "שוק ההון", "שקל דולר"]
IL_Q_EN = ["Tel Aviv Stock Exchange", "TA-35", "Bank of Israel interest rate OR shekel"]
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


def allowed(src):
    s = (src or "").strip().lower()
    if s in PAYWALL or any(_sub(a, s) for a in PAYWALL if len(a) > 3):  # חומת תשלום — הגולש לא יוכל לקרוא
        return False
    return s in ALLOWED_EXACT or any(_sub(a, s) for a in ALLOWED_SUB)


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


def parse(xml, fallback_src):
    out = []
    for b in re.findall(r"<item[\s>][\s\S]*?</item>", xml):
        title, link, src = tag(b, "title"), tag(b, "link"), tag(b, "source") or fallback_src
        if src and title.endswith(" - " + src): title = title[: -len(src) - 3]
        title = clean_title(title)
        desc = tag(b, "description")
        desc = "" if (not desc or title[:40].lower() in desc.lower()) else desc[:500]
        try: t = email.utils.parsedate_to_datetime(tag(b, "pubDate")).astimezone(TZ)
        except Exception: continue
        if title and link.startswith("http"): out.append({"title": title, "link": link, "src": src, "t": t, "desc": desc})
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

# רלוונטיות (02.12.2026, לבקשת המשתמש): רבע מ-100 החדשות לא היו חדשות — כתבות דעה ותחזית, פריטי שירות וכתבות מילוי.
# דעה/תחזית/שיווק — לא נכנסות לעולם. פריטי שירות (לוח דוחות, שעות מסחר, תמליל שיחה) — רק אם הם על חברה בתיק.
OPINION = re.compile(r"^prediction:|\bmy (prediction|honest take)\b|\bi'?d (buy|put)\b|\bi want the\b|\bshould you buy\b|\bis (it|now)? ?(time|worth)|"
                     r"\bis [\w .&'-]{1,40} a buy\b|\bi'?d buy the dip\b|\bhistory says\b|\bbullish or bearish\b|\bgenerational buying\b|"
                     r"\bstocks? to buy\b|\bwhere i'?d put\b|\bwill be worth this much\b|\bthis will be [\w' ]{1,30} stock price\b|\bmillionaire\b|"
                     r"\bforget the\b|\bincredible ai stock\b|\bhint:|\bcould be worth\b|\bif you(?:'d)? invested\b|\$[\d,.]+ invested in\b|"
                     r"^this [\w -]{0,25}stocks? (is|are|could|has|have|will|just)\b|^\d+ [\w &-]{0,30}stocks (with|to|that could|for)\b|"
                     # טור אישי ("I'll remember the man", "Here's Why I'm Not Worried") ועצות לקראת קריסה
                     r"^if an? (stock[- ]market )?(crash|correction|recession)\b|"
                     r"^(the )?most[\w -]{0,20} stocks\b", re.I)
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
OPINION_URL = re.compile(r"/opinions?/|/breakingviews/", re.I)
OPINION_OUTLETS = re.compile(r"wall street journal|\bwsj\b|financial times|\bft\b|bloomberg|reuters|breakingviews|barron|economist|גלובס|globes|כלכליסט|calcalist|דה ?מרקר|themarker", re.I)
MAX_OPINION_PER_DAY = 2
# טור דעה נכנס רק אם הוא על כלכלה/שוק/טכנולוגיה או על חברה בתיק (לא "Last of the Beach Boys")
OP_TOPIC = re.compile(r"\b(fed|stocks?|markets?|rates?|inflation|econom\w*|tariffs?|trade|bank\w*|oil|ai|chip\w*|tech\w*|invest\w*|bonds?|debt|dollar|credit|growth|earnings|ipo|crypto|energy|budget|tax\w*|jobs|bubble|export\w*|semiconductor\w*)\b|"
                      r"בורסה|ריבית|מניות|מניה|שוק|כלכל|אינפלציה|בנק|דולר|שקל|תקציב|מס\b|נדל״ן|אג״ח|טכנולוגי|שבבים|ת״א", re.I)


def is_opinion(title, link="", src=None):
    """טור דעה ממקור מכובד (סימון בכותרת או /opinion/ בכתובת), או כל פריט מאתר דעה/המלצות (OPINION_SRC). src=None — בלי בדיקת מקור."""
    if src and any(_sub(a, src.lower()) for a in OPINION_SRC):
        return bool(OP_TOPIC.search(title))
    if not (OPINION_MARK.search(title) or OPINION_URL.search(link or "")):
        return False
    return src is None or bool(OPINION_OUTLETS.search(src))
HE_SERVICE = re.compile(r"לוח דוחות|שעות המסחר", re.I)


# גרף ניתוח טכני של ספונסר ("אלביט מערכות/eslt,נסדק,יומי.אם") — לא ידיעה
TA_STUB = re.compile(r"/[A-Za-z0-9.]+,\s*\S+,\s*(יומי|שבועי|חודשי)")


def relevant(title, link="", src=None):
    """False — שיווק/תחזית/טור שיווקי, או פריט שירות שלא על חברה בתיק. טור דעה מכובד (is_opinion) נשאר — מסומן kind=opinion."""
    if HE_OPINION.search(title) or TA_STUB.search(title):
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


def top10(items, n=10):
    clusters = []
    items = [i for i in items if allowed(i["src"]) and relevant(i["title"], i.get("link", ""), i["src"])]
    for it in sorted(items, key=lambda i: i["t"]):
        w = words(it["title"])
        for c in clusters:
            if len(w & c["w"]) / max(1, min(len(w), len(c["w"]))) >= 0.5:
                c["srcs"].add(it["src"]); c["n"] += 1
                # הקשר להסבר — רק כותרת שהיא בבירור אותו סיפור (חפיפה גבוהה), כדי שפרטים מסיפור אחר לא ייכנסו להסבר
                if it["title"] != c["lead"]["title"] and len(c["alts"]) < 5 and len(w & c["w"]) / max(1, len(c["w"])) >= 0.6:
                    c["alts"].append(f'{it["title"]} ({it["src"]})')
                if it.get("desc") and len(c["descs"]) < 3: c["descs"].append(it["desc"])
                break
        else:
            clusters.append({"lead": it, "w": w, "srcs": {it["src"]}, "n": 1, "alts": [], "descs": [it["desc"]] if it.get("desc") else []})
    for c in clusters:
        c["op"] = is_opinion(c["lead"]["title"], c["lead"].get("link", ""), c["lead"]["src"])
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
                    **({} if he else {"tr": "https://translate.google.com/translate?sl=auto&tl=iw&u=" + urllib.parse.quote(L["link"], safe="")})})
    return res

LEVELS = ("עיקרי", "משני", "כללי")
NOT_REL = "לא רלוונטי"  # שוק ישראל בלבד: ידיעה שלא על המשק, שוק ההון או חברות ישראליות — מוסרת
IL_CAND = 14  # שוק ישראל: מועמדות ליום; אחרי הסרת "לא רלוונטי" נשארות עד 10
EXPLAIN_FIELDS = ("title_he", "what", "why", "tickers", "level", "xv")
XV_IL = 7  # שוק ישראל: כינויים, כלל מניות בקוד ורמת "לא רלוונטי" — הסברים ישנים מוסברים מחדש
XV = 6  # 6 (03.12.2026): בגרסה 5 הבדיקה השנייה נכשלה בפענוח ו-48 הסברים עלו בלי בדיקה — נבדקים מחדש. 5 (03.12.2026): בדיקה שנייה של תרגום הכותרת (שם "אליס" תורגם "אלכס", "2 Words" תורגם "שני משפטים"); מניה בלי קשר לא מסומנת. גרסת ההסבר. 3: מחזיקים גדולים, כל מניות התיק נסחרות, בלי עצות. 4: כותרות מסקרנות — בלי לנחש את התוכן המוסתר. 02.12.2026: גרסה 1 כתבה הערות על המקורות ("אין פירוט בכותרות") ופירשה כותרות עמומות — מוסבר מחדש
# הערות על המקורות או ניחושים — אסורים באתר (מראה רשמי): הגולש לא צריך לדעת מאיפה ההסבר נבנה
META_RX = re.compile(r"כותר(?:ת|ות)|תקציר|אין פירוט|אין פרטים|לא פורט|אין מידע|לא צוין|לא ברור|כנראה|ככל הנראה|מקורות|דיווחים שנאספו|לפי הכותר|headline|"
                     r"כדאי לבחון|כדאי לשקול|לפני קבלת החלטות|מומלץ ל", re.I)  # הערות על המקורות, ניחושים ועצות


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


def portfolio_info():
    if MARKET == "il":
        return il_info()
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
          "ראשון": "1", "שלישי": "3", "חמישי": "5"}


def title_numbers(title):
    """המספרים בכותרת (בלי פסיקים) — כולם חייבים להופיע גם בתרגום. מספר שצמוד לאותיות (Q4, H2, 5G) — לא נספר;
    בעברית גם מספר במילים נחשב ("2 Words" → "שתי מילים"; 03.12.2026: הדרישה לספרות בלבד פסלה תרגומים נכונים)."""
    nums = {n.replace(",", "") for n in re.findall(r"(?<![A-Za-z\d])\d[\d,]*(?:\.\d+)?(?![A-Za-z\d])", title)}
    for w in re.findall(r"[\u0590-\u05FF]+", title):
        w = re.sub(r"^[ובלהמש](?=[\u0590-\u05FF]{2})", "", w) if w not in HE_NUM else w
        if w in HE_NUM:
            nums.add(HE_NUM[w])
    return nums


# טור דעה מוצג כדעת הכותב ולא כעובדה (04.12.2026)
OP_ATTR = re.compile(r"לדעת|לטענת|לשיטת|לפי (?:הכותב|הכותבת|הטור)|הכותב|הכותבת|טוען|טוענת|סבור|סבורה|מעריך|מעריכה|קורא|קוראת|מציע|מציעה|מבקר|מבקרת|מזהיר|מזהירה|מצדד|מצדדת|בעמדתו|בעמדתה|לדידו|לדידה")


def check_explained(o, it, port):
    """בדיקה בקוד לכל הסבר: עברית; כל מספר מופיע במקורות (כותרות ותקצירים); מניות רק מהתיק; רמה תקינה; בלי ביטויים אסורים."""
    from auto_brief import unknown_numbers, FORBIDDEN
    src = " ".join([it["title"]] + it.get("ctx", {}).get("alts", []) + it.get("ctx", {}).get("descs", []))
    errs = []
    title_he = it["title"] if it.get("he") else str(o.get("title_he", "")).strip()
    what, why = str(o.get("what", "")).strip(), str(o.get("why", "")).strip()
    if not re.search(r"[\u0590-\u05FF]", title_he + what + why):
        errs.append("לא בעברית")
    if not (10 <= len(what) <= 420) or not (15 <= len(why) <= 480):
        errs.append("אורך לא תקין")
    bad = unknown_numbers(" ".join([title_he, what, why]), src)
    if bad:
        errs.append(f"מספרים שלא במקור: {bad[:4]}")
    if any(f in (what + why).lower() for f in FORBIDDEN) or (any(f in title_he.lower() for f in FORBIDDEN) and "?" not in title_he):
        errs.append("ביטוי אסור")  # בכותרת מותר כשהיא שאלה של המקור ("האם כדאי לקנות...?")
    if it.get("kind") == "opinion" and not OP_ATTR.search(what):
        errs.append("טור דעה חייב להיות מוצג כדעת הכותב (\"לדעת הכותב...\")")
    m = META_RX.search(what + " " + why)
    if m:
        errs.append(f"הערה על המקורות או ניחוש ('{m.group(0)}')")
    IL = MARKET == "il"
    level = o.get("level") if o.get("level") in LEVELS + ((NOT_REL,) if IL else ()) else None
    if not level:
        errs.append("רמה לא תקינה")
    tickers = []
    for x in o.get("tickers") or []:
        t = str((x or {}).get("t", "")).upper()
        how = str((x or {}).get("how", "")).strip()[:160]
        if t in port and how and not unknown_numbers(how, src) and not NOLINK.search(how):
            if IL and (level == NOT_REL or not il_ticker_ok(t, src)):
                continue  # שוק ישראל: מניה בלי כינוי (או ענף) במקורות — לא מסומנת
            tickers.append({"t": t, "how": how})
    if level == "עיקרי" and not tickers and not IL:  # בישראל עיקרי בלי מניה = מזיז את כל השוק
        errs.append("עיקרי בלי מניה מהתיק")
    lost = [] if it.get("he") else sorted(title_numbers(it["title"]) - title_numbers(title_he))
    if lost:
        errs.append(f"מספר מהכותרת חסר בתרגום (צריך בספרות): {lost[:3]}")
    title_ok = bool(re.search(r"[\u0590-\u05FF]", title_he)) and not unknown_numbers(title_he, src) and len(title_he) <= 220 \
        and not (any(f in title_he.lower() for f in FORBIDDEN) and "?" not in title_he) and not lost
    return errs, {"title_he": title_he, "what": what, "why": why, "tickers": tickers[:5], "level": level, "xv": XV, "title_ok": title_ok}


def verify_titles(pairs, model, key, ask, parse_json, log):
    """בודק שני: לכל ידיעה — האם הכותרת בעברית אומרת את מה שאומרת הכותרת באנגלית, ותואמת ל-what. מחזיר {i: סיבה} לפסולות."""
    if not pairs:
        return {}
    prompt = ("אתה בודק תרגומים באתר חדשות כלכליות. לכל ידיעה: כותרת מקור באנגלית, הכותרת בעברית והתיאור בעברית.\n"
              "סמן רק טעות ממשית: שם אדם או חברה שגוי, מגדר שגוי, מספר שגוי או חסר, משמעות שהשתנתה (מי עשה מה למי), "
              "או סתירה בין הכותרת בעברית לתיאור. ניסוח חופשי ותרגום עיתונאי — תקינים.\n"
              "ידיעה עם kind=opinion היא טור דעה: סמן גם אם התיאור (what) מציג את טענות הכותב כעובדה ולא כדעתו (חייב \"לדעת הכותב\" / \"לטענת...\").\n"
              "החזר JSON בלבד: רשימה של {\"i\", \"problem\"} רק לידיעות עם טעות (רשימה ריקה אם הכול תקין).\n\n"
              + json.dumps([{"i": k, "title": it["title"], "title_he": it.get("title_he"), "what": it.get("what"), **({"kind": "opinion"} if it.get("kind") == "opinion" else {})} for k, it in pairs], ensure_ascii=False))
    try:
        res = ask({"model": model, "max_tokens": 1500, "messages": [{"role": "user", "content": prompt}]}, key)
        out = parse_json("".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"))
        if isinstance(out, dict):
            out = next((v for v in out.values() if isinstance(v, list)), [])
    except Exception as e:  # noqa: BLE001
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
        if k in ids and prob:
            bad[k] = prob[:120]
    return bad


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
        if it["link"] in prev:
            for f in EXPLAIN_FIELDS + ("xt",):
                if prev[it["link"]].get(f) is not None:
                    it[f] = prev[it["link"]].get(f)
            log["cached"] += 1
        elif it["link"] not in seen:
            seen.add(it["link"]); todo.append(it)
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not todo:
        return log
    if not key:
        log["errors"].append("אין ANTHROPIC_API_KEY — הידיעות לא הוסברו"); log["pending"] = len(todo)
        return log
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    from auto_brief import ask, parse_json
    port = portfolio_info()
    model = os.environ.get("BRIEF_MODEL") or "claude-haiku-5-5"
    def run_batch(batch):
        batch_errs = []
        for attempt in range(2):
            pending = [it for it in batch if not it.get("level")]
            if not pending:
                break
            prompt = (
                "אתה עורך חדשות כלכליות באתר מחקר בעברית. לכל ידיעה קיבלת את הכותרת, כותרות של אתרים נוספים שדיווחו עליה ותקצירים אם יש.\n"
                "כתוב לכל ידיעה:\n"
                "- title_he: כותרת בעברית עיתונאית, נאמנה למקור (אם המקור בעברית — העתק אותו). כל מספר בכותרת המקור — גם בתרגום.\n"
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
                   "- level: \"עיקרי\" — נוגע ישירות למניה בתיק או מזיז את כל השוק; \"משני\" — נוגע בעקיפין; \"כללי\" — לא נוגע לתיק.\n")
                +
                "שמות חברות בעברית כמקובל (אנבידיה, מיקרוסופט...). בקיצורים עבריים השתמש בגרשיים ״. בלי הערות על המקורות או על ההוראות.\n"
                + ("תיקון: בניסיון הקודם נפסלו — " + "; ".join(f'{x["i"]}: {x["e"]}' for x in batch_errs) + "\n" if attempt and batch_errs else "")
                + "החזר JSON בלבד: רשימה של {\"i\", \"title_he\", \"what\", \"why\", \"tickers\": [{\"t\", \"how\"}], \"level\"}.\n\n"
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
                errs, val = check_explained(o, it, port)
                if errs:
                    batch_errs.append({"i": o.get("i"), "e": ", ".join(errs)})
                    if attempt:
                        log["rejected"].append(f'{it["title"][:60]}: {", ".join(errs)}')
                        it["xt"] = tries.get(it["link"], 0) + 1
                        if val["title_ok"] and not it.get("he"):
                            it["title_he"] = val["title_he"]  # לפחות כותרת בעברית, בלי הסבר
                    continue
                for f in EXPLAIN_FIELDS:
                    it[f] = val[f]
                it.pop("xt", None)
                accepted.append(int(o.get("i")))
            # בדיקה שנייה (עורך נוסף): הכותרת בעברית נאמנה לכותרת באנגלית ותואמת להסבר — שם, מגדר, מספר, משמעות
            verdict = verify_titles([(k, batch[k]) for k in accepted if not batch[k].get("he") or batch[k].get("kind") == "opinion"], model, key, ask, parse_json, log)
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


def main(out="data/hotnews.json", *flags):
    global MARKET, PORT
    if flags[:2] == ("--market", "il"):
        global XV
        MARKET = "il"; PORT = il_port_words(); XV = XV_IL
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
    dirty = any(not allowed(i.get("src")) or not relevant(i["title"], i.get("link", ""), i.get("src")) or clean_title(i["title"]) != i["title"]
                for lst in keep.values() for i in lst)  # ימים ישנים עם פריט שלא עובר את המסננים (כולל מקור עם חומת תשלום) — נבנים מחדש
    keep = {k: [i for i in v if allowed(i.get("src"))] for k, v in keep.items()}
    full = not keep or dirty or dt.datetime.now(TZ).hour == 7 or os.environ.get("NEWS_FULL")
    fetch_days = days if full else days[:2]
    qhe, qen = (IL_Q_HE + il_queries(), IL_Q_EN) if MARKET == "il" else (Q_HE, Q_EN)
    jobs = [(q, d, True) for d in fetch_days for q in qhe] + [(q, d, False) for d in fetch_days for q in qen]
    by_day = {d: [] for d in days}; fails = 0
    with ThreadPoolExecutor(8) as ex:
        for (q, d, he), res in zip(jobs, ex.map(lambda j: (lambda: gnews(*j)), jobs)):
            try: items = res()
            except Exception: fails += 1; continue
            by_day[d] += [i for i in items if i["t"].date() == d]
    for src, url in (DIRECT[:1] if MARKET == "il" else DIRECT):
        try:
            for i in parse(get(url), src):
                if i["t"].date() in by_day: by_day[i["t"].date()].append(i)
        except Exception: fails += 1
    il = MARKET == "il"
    N = IL_CAND if il else 10
    # שוק ישראל: ידיעות שכבר נקבע שאינן רלוונטיות (באותה גרסה) לא מוסברות שוב כל שעה
    skip = {x["link"] for r in (old.get("days", []) if keep else []) for x in r.get("irrelevant", []) if x.get("xv") == XV} if il else set()
    def day_items(d):
        k = d.strftime("%d.%m.%Y")
        if d in fetch_days:
            return [i for i in top10(by_day[d], N) if i["link"] not in skip] or keep.get(k, [])
        return keep.get(k) or top10(by_day[d], N)
    all_days = {d: day_items(d) for d in days}
    xlog = explain_news([it for d in days for it in all_days[d]], keep)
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
    result = {"generated": dt.datetime.now(TZ).isoformat(timespec="minutes"), "log": xlog,
              "days": [{"date": d.strftime("%d.%m.%Y"), "items": all_days[d], **({"irrelevant": dropped[d]} if dropped.get(d) else {})} for d in days if all_days[d]]}
    if not result["days"] or not result["days"][0]["items"] and len(result["days"]) < 3:
        print("FAIL: no news collected", fails, file=sys.stderr); return 1
    pathlib.Path(out).write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print({r["date"]: len(r["items"]) for r in result["days"]}, "fails:", fails)
    return 0

if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
