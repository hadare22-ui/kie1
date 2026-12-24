"""מאגר החדשות מהאתרים עצמם (המשתמש, 23.12.2026: "תמשוך מהאתרים עצמם") — במקום החיפוש ב-Google News,
שה-robots.txt שלו אוסר על תוכנות (Disallow: /, כולל /rss/search).

כל הפידים הפתוחים של האתרים המאושרים (collect_news: DIRECT, DIRECT_IL, DIRECT_VC ופיד יאהו לכל מניה בתיק) נקראים פעם אחת בריצה,
ונשמרים במאגר מצטבר data/feedpool.json (KEEP_DAYS ימים) — כי פיד מחזיר רק את הידיעות האחרונות, וחיפוש "10 ימים אחורה" צריך היסטוריה.
search(q, days, he) מחליף את gnews: אותו מבנה תוצאה (title, link, src, t, desc, he), קישורים ישירים לכתבות.
חזרה לגוגל (לחירום בלבד): USE_GOOGLE_NEWS=1.
"""
import datetime as dt
import json
import os
import pathlib
import re
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
POOL = ROOT / os.environ.get("FEEDPOOL_FILE", "data/feedpool.json")
KEEP_DAYS = 14
TZ = dt.timezone(dt.timedelta(hours=2))
_MEM = {"items": None, "stats": {}}


def use_google():
    return os.environ.get("USE_GOOGLE_NEWS") == "1"


def feeds():
    sys.path.insert(0, str(ROOT / "scripts"))
    import collect_news as cn
    out = []
    for market, lst in (("us", cn.DIRECT + cn.yahoo_port_feeds()), ("il", cn.DIRECT_IL), ("vc", getattr(cn, "DIRECT_VC", []))):
        for src, url, *o in lst:
            out.append((market, src, url, o[0] if o else {}))
    seen, uniq = set(), []
    for f in out:
        if f[2] not in seen:
            seen.add(f[2])
            uniq.append(f)
    return uniq


def _load():
    try:
        d = json.loads(POOL.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    out = []
    for x in d.get("items", []):
        try:
            out.append(dict(x, t=dt.datetime.fromisoformat(x["t"])))
        except (KeyError, ValueError):
            continue
    return out


def refresh(fetch=None, now=None, save=True):
    """קורא את כל הפידים, ממזג למאגר (לפי קישור), שומר. כשל של פיד — מדלגים (נרשם ב-stats)."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import collect_news as cn
    now = now or dt.datetime.now(TZ)
    fetch = fetch or cn.get
    items = {x["link"]: x for x in (_MEM["items"] if _MEM["items"] is not None else _load())}
    stats = {}

    def one(f):
        market, src, url, o = f
        try:
            got = cn.parse(fetch(url), src, o.get("tz"), o.get("only"))
        except Exception as e:  # noqa: BLE001
            return url, cn.fail_reason(e)
        if o.get("port"):
            got = [i for i in got if cn.port_hit(i["title"] + " " + (i.get("desc") or ""))] if market == "us" else got
        return url, [dict(i, market=market, he=bool(re.search(r"[\u0590-\u05FF]", i["title"]))) for i in got]

    with ThreadPoolExecutor(8) as ex:
        for url, got in ex.map(one, feeds()):
            stats[url[:90]] = got if isinstance(got, str) else len(got)
            for i in (got if isinstance(got, list) else []):
                if cn.allowed(i["src"], i["link"]) and i["link"] not in items:
                    items[i["link"]] = i
    lim = now - dt.timedelta(days=KEEP_DAYS)
    keep = sorted((x for x in items.values() if x["t"] >= lim), key=lambda x: x["t"], reverse=True)
    _MEM["items"], _MEM["stats"] = keep, stats
    if save:
        POOL.parent.mkdir(parents=True, exist_ok=True)
        POOL.write_text(json.dumps({"generated": now.isoformat(timespec="minutes"), "stats": stats,
                                    "items": [{k: (v.isoformat(timespec="minutes") if k == "t" else (v[:300] if k == "desc" and v else v))
                                               for k, v in x.items()} for x in keep]}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return keep


def items(max_age_min=30):
    """המאגר; נקרא מחדש מהפידים רק אם הקובץ ישן מ-max_age_min דקות (כמה סקריפטים באותה ריצה — קריאה אחת)."""
    if _MEM["items"] is None:
        try:
            gen = dt.datetime.fromisoformat(json.loads(POOL.read_text(encoding="utf-8")).get("generated"))
            fresh = (dt.datetime.now(TZ) - gen).total_seconds() < max_age_min * 60
        except Exception:  # noqa: BLE001
            fresh = False
        if fresh:
            _MEM["items"] = _load()
        else:
            refresh()
    return _MEM["items"]


def _groups(q):
    """חיפוש בסגנון גוגל: כל מילה (או "ביטוי") חובה, ו-OR מחבר רק את שתי המילים שמשני צדיו.
    'EU Digital Markets Act Google OR Microsoft OR Amazon' → [[eu], [digital], [markets], [act], [google, microsoft, amazon]].
    (23.12: הפירוש הקודם הפך את "OR Amazon" לחלופה לכל השאילתה — ידיעה על אמזון בניו יורק נכנסה לרגולציה באירופה.)"""
    toks = re.findall(r'"[^"]+"|\bOR\b|[\w\u0590-\u05FF&.\'-]+', q or "")
    groups, join = [], False
    for t in toks:
        if t == "OR":
            join = bool(groups)
            continue
        w = t.strip('"').lower()
        if len(w) < 2 and not t.startswith('"'):
            continue
        if join:
            groups[-1].append(w)
        else:
            groups.append([w])
        join = False
    return groups


def _has(low, w):
    """מילה לועזית — כמילה שלמה ("eu" לא בתוך "reuters"); עברית — גם עם תחילית (ב/ה/ו/ל/מ/ש)."""
    if re.search(r"[a-z0-9]", w) and not re.search(r"[\u0590-\u05FF]", w):
        return re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", low) is not None
    return w in low


def match(text, q):
    low = (text or "").lower()
    gs = _groups(q)
    return bool(gs) and all(any(_has(low, w) for w in g) for g in gs)


def search(q, days=7, he=None, now=None, market=None):
    """ידיעות מהמאגר שמתאימות לחיפוש, מ-days הימים האחרונים. he=True/False — רק עברית/אנגלית."""
    now = now or dt.datetime.now(TZ)
    lim = now - dt.timedelta(days=days)
    out = []
    for x in items():
        if x["t"] < lim or (he is not None and bool(x.get("he")) != bool(he)) or (market and x.get("market") != market):
            continue
        if match(x["title"] + " " + (x.get("desc") or ""), q):
            out.append(dict(x))
    return out


def day_items(day, market=None):
    """כל הידיעות של יום (תאריך ישראל) — ל-10 החמות."""
    return [dict(x) for x in items() if x["t"].astimezone(TZ).date() == day and (not market or x.get("market") == market)]
