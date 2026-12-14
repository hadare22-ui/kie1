"""בדיקת קישורי חדשות: ידיעה מתפרסמת רק אם הקישור ישיר לכתבה חיה באתר מאושר.
מצב רך: מסתירים/מסירים רק קישור שהוכח מת; כל מה שנפתח או שאי אפשר לאמת — נשאר.
- הפניית Google News: מוחלפת בקישור ישיר של אותה כתבה מפידי RSS ישירים (כותרת דומה ≥0.85, אותו מקור, ±2 ימים); אין התאמה — נשארת כמות שהיא.
- בדיקת חיות: GET קל (Range, 8 שניות); 404/410/DNS/הפניה לדף הבית — מת; 403/429/תקלה — "לא ידוע" ונשאר.
- תוצאה נשמרת במטמון לפי כתובת (כל כתובת נבדקת פעם אחת); מספר הבדיקות לריצה מוגבל."""
import datetime as dt
import difflib
import json
import pathlib
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

import paywall

_SRC = json.loads((pathlib.Path(__file__).resolve().parent.parent / "config" / "sources.json").read_text(encoding="utf-8"))
BOT_OK = [x.lower() for x in _SRC.get("bot_blocking_ok", [])]  # אתרים שחוסמים בוטים אך אמינים — "לא ידוע" נחשב חי
MAX_CHECKS = 40
TIMEOUT = 8
UA = "Mozilla/5.0 (compatible; F4U-linkcheck/1.0; +polite)"
SIM = 0.85


def domain(link):
    h = urllib.parse.urlparse(link or "").netloc.lower().split(":")[0]
    return re.sub(r"^(www|m|amp|finance|en)\.", "", h)


def is_gn(link):
    h = domain(link)
    return h == "google.com" or h.endswith(".google.com") or h == "news.google.com"


def host_ok(link):
    """קישור ישיר: מארח קיים, לא Google, לא אתר בחומת תשלום."""
    return bool(domain(link)) and not is_gn(link) and not paywall.host_pay(link)


def _tn(s):
    s = re.sub(r"\s+[-|–]\s+[^-|–]{2,30}$", "", s or "")  # סיומת שם מקור
    return re.sub(r"[^\w֐-׿ ]+", "", s.lower()).split()


def _same_src(a_src, b_src, b_link):
    f = lambda s: re.sub(r"[^a-z֐-׿]", "", (s or "").lower().replace("yahoo finance", "yahoo"))  # noqa: E731
    a, b, d = f(a_src), f(b_src), re.sub(r"[^a-z]", "", domain(b_link).split(".")[0])
    return bool(a) and (a == b or (len(a) > 3 and (a in d or d in a) and bool(d)) or (len(a) > 3 and b and (a in b or b in a)))


def _day(x):
    d = x.get("_d")
    if isinstance(d, dt.datetime):
        return d.date()
    if isinstance(d, dt.date):
        return d
    try:
        return dt.datetime.strptime(d, "%d.%m.%Y").date()
    except (TypeError, ValueError):
        return None


def match_direct(item, pool):
    """הכתבה הישירה של פריט Google News מתוך מאגר פריטים ישירים (dict עם title, src, link, _d). None אם אין."""
    ta, da = " ".join(_tn(item.get("title"))), _day(item)
    best, bs = None, 0
    for p in pool:
        if not host_ok(p.get("link")) or not _same_src(item.get("src"), p.get("src"), p.get("link")):
            continue
        dp = _day(p)
        if da and dp and abs((da - dp).days) > 2:
            continue
        r = difflib.SequenceMatcher(None, ta, " ".join(_tn(p.get("title")))).ratio()
        if r >= SIM and r > bs:
            best, bs = p, r
    return best["link"] if best else None


def fetch_status(url):
    """('live'|'dead'|'unk', קוד, כתובת סופית). GET עם Range קטן; הפניות נעקבות."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Range": "bytes=0-1023", "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            r.read(1024)
            return ("live" if 200 <= r.status < 300 else "unk"), r.status, r.geturl()
    except urllib.error.HTTPError as e:
        if e.code == 416:
            return "live", 200, url
        return ("dead" if e.code in (404, 410) else "unk"), e.code, url
    except urllib.error.URLError as e:
        return ("dead" if isinstance(e.reason, socket.gaierror) else "unk"), 0, url
    except Exception:  # noqa: BLE001  (זמן קצוב וכד')
        return "unk", 0, url


class Checker:
    """cache: dict כתובת → "live" | "dead" | "unk:<קוד>" (נשמר בקובץ הפלט). stats: checked/dead/replaced/dropped/hidden."""

    def __init__(self, cache=None, cap=MAX_CHECKS, fetch=None):
        self.cache = cache if cache is not None else {}
        self.cap, self.fetch = cap, fetch or fetch_status
        self.stats = {"checked": 0, "dead": 0, "replaced": 0, "dropped": 0, "hidden": 0}
        self.blocked = set()  # אתרים שהחזירו 403/429

    def state(self, url, may_fetch=True):
        """'live' | 'dead' | 'unk' | None (לא נבדק — חרג מהמכסה)."""
        if not host_ok(url):
            return "unk"  # הפניית Google News / אתר בחומת תשלום — אי אפשר לאמת, לא הוכח שמת
        c = self.cache.get(url)
        if c is None:
            if not may_fetch or self.stats["checked"] >= self.cap:
                return None
            self.stats["checked"] += 1
            s, code, final = self.fetch(url)
            if s == "live":
                p0, p1 = urllib.parse.urlparse(url), urllib.parse.urlparse(final)
                if not host_ok(final) or (p1.path in ("", "/") and len(p0.path.strip("/")) > 0):  # הופנה לדף הבית/אתר אחר — הכתבה לא קיימת
                    s = "dead"
            if s == "unk" and code not in (401, 403, 429):
                return "unk"  # תקלה זמנית — לא נשמר, נבדק שוב בריצה הבאה
            c = s if s != "unk" else f"unk:{code}"
            self.cache[url] = c
            if c.startswith("unk"):
                self.blocked.add(domain(url))
            if s == "dead":
                self.stats["dead"] += 1
        return c.split(":")[0]

    def bot_ok(self, url):
        d = domain(url)
        return any(d == b or d.endswith("." + b) for b in BOT_OK)

    def publishable(self, url):
        """מצב רך: False רק כשהוכח שהקישור מת; אחרת (חי, לא ידוע, לא נבדק עקב מכסה) — True."""
        return self.state(url) != "dead"

    def keep_visible(self, url):
        """פריט שכבר פורסם: מוסתר רק כשמת (404/410/DNS) או כשהפניית Google לא ניתנת לפענוח. "לא ידוע"/לא נבדק — נשאר."""
        return self.state(url) != "dead"

    def summary(self):
        s = dict(self.stats)
        s["blocked"] = sorted(self.blocked)
        return s
