#!/usr/bin/env python3
"""בדיקות עקביות דטרמיניסטיות (בלי מודל), נקראות מ-qa_check.py.
כל בדיקה מחזירה (חשוב, משני); run() מקבץ לשורה אחת לכל סוג: ספירה + עד 3 דוגמאות."""
import datetime as dt
import glob
import json
import math
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
D8 = re.compile(r"\b(\d{1,2})\.(\d{1,2})(?:\.(20\d\d))?\b")
BAD_WORD = re.compile(r"(?<![\w.\-/])(NaN|undefined|null|Infinity)(?![\w\-])")
HOUSE_NOISE = re.compile(r"\(.*?\)|[\"'׳״`.,]|\b(securities|research|capital|group|inc|co|ltd|llc|bank|partners)\b", re.I)


def _load(root, p, errs=None):
    try:
        return json.loads((root / p).read_text(encoding="utf-8"), parse_constant=_nonfinite)
    except Exception as e:  # noqa: BLE001
        if errs is not None:
            errs.append((p, str(e)[:80]))
        return {}


def _nonfinite(c):
    raise ValueError(f"ערך לא חוקי {c}")


def _d(s):
    try:
        d, m, y = str(s).split(".")
        return dt.date(int(y), int(m), int(d))
    except Exception:  # noqa: BLE001
        return None


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def price_check(val, stocks, israel):
    crit, low = [], []
    closes = {}
    for src in (stocks, israel):
        for t, s in (src.get("tickers") or {}).items():
            closes[t] = ((s.get("px") or {}).get("last"), s.get("pxDate"))
    for t, it in (val.get("items") or {}).items():
        if t not in closes or not _num(it.get("price")):
            continue
        last, dd = closes[t]
        if _num(last) and last and abs(it["price"] / last - 1) > 0.005:
            crit.append(f"{t}: מחיר בשווי {it['price']} מול סגירה {last}")
        vd = it.get("pxDate") or it.get("date")
        if vd and dd and vd != dd:
            crit.append(f"{t}: תאריך מחיר בשווי {vd} מול סגירה {dd}")
    return crit, low


def _plain_strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, list):
        for x in o:
            yield from _plain_strings(x)
    elif isinstance(o, dict):
        for x in o.values():
            yield from _plain_strings(x)


def stale_prose(root, closes_latest=None):
    """מחיר נוכחי קבוע בטקסט ("(150.49$, סגירת 27.11)") במקום טוקן {{p:T}} — תמיד שגיאה, כי הוא מתיישן.
    אזכור היסטורי (אירוע בתאריך, שינוי יומי, "מסגירת DD.MM") לא נספר (pxtokens.classify)."""
    import pxtokens
    out = []
    for p in sorted(glob.glob(str(root / "content/companies/*.json")) + glob.glob(str(root / "content/stocks/*.json")) + glob.glob(str(root / "content/il-stocks/*.json")) + glob.glob(str(root / "content/il/*.json"))):
        try:
            d = json.loads(pathlib.Path(p).read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        for sx in _plain_strings(d):
            hit = next((m for k, m in pxtokens.classify(sx) if k == "current"), None)
            if hit:
                out.append(f"{pathlib.Path(p).stem}: {hit}")
                break
    return out


def debt_check(debt, now):
    crit, low = [], []
    for t, c in (debt.get("tickers") or {}).items():
        d = c.get("d") or {}
        a = None
        try:
            a = dt.date.fromisoformat(str(c.get("asof"))[:10])
        except Exception:  # noqa: BLE001
            pass
        if a and (now - a).days > 548:
            crit.append(f"{t}: נתוני חוב מ-{c.get('asof')}")
        if _num(d.get("cover")) and d["cover"] < 0:
            crit.append(f"{t}: כיסוי ריבית שלילי ({d['cover']})")
        if _num(d.get("eff_rate")) and d["eff_rate"] > 20:
            crit.append(f"{t}: ריבית ממוצעת {d['eff_rate']}%")
        if _num(d.get("total")) and d["total"] > 0 and c.get("cur") != "USD":
            low.append(f"{t}: חוב במטבע {c.get('cur')}")
    return crit, low


def regional_check(reg):
    crit = []
    for cn, rows in (reg.get("countries") or {}).items():
        for r in rows if isinstance(rows, list) else []:
            n = r.get("sym") or r.get("he")
            if _num(r.get("dy")) and not 0 <= r["dy"] <= 0.15:
                crit.append(f"{cn}/{n}: תשואת דיבידנד {r['dy']:.1%}")
            if _num(r.get("roe")) and not -0.2 <= r["roe"] <= 0.6:
                crit.append(f"{cn}/{n}: ROE {r['roe']:.1%}")
            if _num(r.get("upside")) and abs(r["upside"]) > 0.6:
                crit.append(f"{cn}/{n}: פוטנציאל {r['upside']:.0%}")
    return crit, []


def _house_key(n):
    return re.sub(r"\s+", " ", HOUSE_NOISE.sub(" ", str(n).lower().replace("&", " and "))).strip()


def valuation_check(val, research, houses):
    crit, low = [], []
    for t, it in (val.get("items") or {}).items():
        fair, px = it.get("fair"), it.get("price")
        rating = (it.get("score") or {}).get("rating")
        if _num(fair) and _num(px) and px > 0 and not 0.5 <= fair / px <= 2.0 and rating == "אטרקטיבית":
            crit.append(f"{t}: שווי הוגן {fair} מול מחיר {px} ובכל זאת אטרקטיבית")
        sc = it.get("score") or {}
        up = it.get("upside")
        # רכיב השווי חייב להתאים לכיוון הפוטנציאל (16–17.12: NaN הפך ל-100 ו-IBM/TASE דורגו אטרקטיביות עם פוטנציאל שלילי)
        if _num(sc.get("value")) and _num(up) and up < 0 and sc["value"] >= 50:
            crit.append(f"{t}: רכיב שווי {sc['value']} עם פוטנציאל {up}%")
        elif _num(sc.get("value")) and sc.get("ex") is None and _num(up):
            crit.append(f"{t}: רכיב שווי {sc['value']} בלי תשואה עודפת מחושבת")
    for t, r in (research.get("tickers") or {}).items():
        rt = r.get("ratings") or {}
        if rt.get("n") is not None:
            s = sum(rt.get(k) or 0 for k in ("sb", "b", "h", "s", "ss", "u"))
            if s != rt["n"]:
                low.append(f"{t}: התפלגות המלצות {s} מול סך {rt['n']}")
    seen = {}
    for row in houses.get("rows") or []:
        if row and row[0]:
            k = _house_key(row[0])
            if k in seen:
                low.append(f"בית השקעות כפול: {row[0]}")
            seen.setdefault(k, row[0])
    return crit, low


def _strings(o, path=""):
    if isinstance(o, str):
        yield path, o
    elif isinstance(o, list):
        for i, x in enumerate(o):
            yield from _strings(x, f"{path}[{i}]")
    elif isinstance(o, dict):
        for k, v in o.items():
            yield from _strings(v, f"{path}.{k}")


def text_files(root):
    pats = ["content/site/*.json", "content/news/*.json", "content/companies/*.json", "content/il/*.json", "content/il-stocks/*.json", "data/israel_review.json", "data/brief_draft.json"]
    for pat in pats:
        for p in sorted(glob.glob(str(root / pat))):
            yield pathlib.Path(p)


def text_check(root):
    import auto_brief
    import garble
    res = {"סימן אחרי מספר": [], "לטינית בתוך עברית": [], "NaN/undefined בטקסט": []}
    for p in text_files(root):
        try:
            o = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        rel = str(p.relative_to(root))
        for path, s in _strings(o):
            if not re.search(r"[֐-׿]", s):
                if not BAD_WORD.search(s):
                    continue
            plain = re.sub(r"<[^>]+>", " ", s)
            if "href" in path.lower() or s.startswith("http") or path.startswith(".log"):
                continue
            for e in auto_brief.trailing_sign_errors(plain)[:1]:
                res["סימן אחרי מספר"].append(f"{rel}{path}: {e}")
            for g in garble.find(plain)[:1]:
                res["לטינית בתוך עברית"].append(f"{rel}{path}: {g}")
            m = BAD_WORD.search(plain)
            if m:
                res["NaN/undefined בטקסט"].append(f"{rel}{path}: …{plain[max(0, m.start() - 15):m.end() + 15]}…")
    return res


PAST_FUT = re.compile(r"(יפורס(?:ם|מו)|יתפרס(?:ם|מו)|תתפרסם|יוגשו?|תוגש|תתקיים|יתקיים|ידווחו?|תדווח|יכריזו?|תכריז|יחליטו?|תחליט|צפוי(?:ה|ים|ות)? להתפרסם|"
                      r"מתמחר(?:ים|ת)? (?:העלאה|הורדה|הפחתה))(?:\s+[^.\d]{0,25}?)?\s+(?:ב-?|ביום [א-ת]+ ?\(?)(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?")


def past_future(text, today):
    """לשון עתיד על תאריך שכבר עבר ("מדד נובמבר יפורסם ב-15.12" ב-16.12) — רשימת קטעים."""
    out = []
    for m in PAST_FUT.finditer(re.sub(r"<[^>]+>", " ", str(text or ""))):
        y = int(m.group(4)) if m.group(4) else today.year
        try:
            d = dt.date(y, int(m.group(3)), int(m.group(2)))
        except ValueError:
            continue
        if not m.group(4) and d > today + dt.timedelta(days=200):
            d = dt.date(y - 1, d.month, d.day)
        if d < today and (today - d).days < 200:
            out.append(m.group(0)[:60])
    return out


def past_future_check(root, today):
    bad = []
    for p in text_files(root):
        try:
            o = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        for path, s in _strings(o):
            for x in past_future(s, today)[:1]:
                bad.append(f"{p.relative_to(root)}{path}: {x}")
    return bad


def url_check(root):
    """קישור עם רווח או אותיות לא-לטיניות (16.12: "GPU" בכתובת של קורוויב תורגם ל"מעבדים גרפיים" והקישור נשבר)."""
    bad = []
    for p in text_files(root):
        try:
            o = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        rel = str(p.relative_to(root))
        for path, s in _strings(o):
            key = path.rsplit(".", 1)[-1].split("[")[0].lower()
            if (key in ("url", "src", "href", "link") or s.startswith("http")) and s.startswith("http") and (re.search(r"\s", s) or not s.isascii()):
                bad.append(f"{rel}{path}: {s[:70]}")
            for m in re.finditer(r'href="(http[^"]*)"', s):
                if re.search(r"\s", m.group(1)) or not m.group(1).isascii():
                    bad.append(f"{rel}{path}: {m.group(1)[:70]}")
    return bad


def json_validity(root):
    bad = []
    for p in sorted(glob.glob(str(root / "data/*.json"))):
        try:
            json.loads(pathlib.Path(p).read_text(encoding="utf-8"), parse_constant=_nonfinite)
        except Exception as e:  # noqa: BLE001
            bad.append(f"{pathlib.Path(p).name}: {str(e)[:60]}")
    return bad


def _line(title, items):
    if not items:
        return None
    return f"{title}: {len(items)} — " + "; ".join(items[:3])


def run(root, now=None):
    """מחזיר (crit_lines, low_lines)."""
    root = pathlib.Path(root)
    today = (now or dt.datetime.now()).date()
    C, L = [], []

    def add(lst, title, items):
        x = _line(title, items)
        if x:
            lst.append(x)
    ld = lambda p: _load(root, p)  # noqa: E731
    stocks, israel, val = ld("data/stocks.json"), ld("data/israel.json"), ld("data/valuation.json")
    c, l = price_check(val, stocks, israel)
    add(C, "מחיר בשווי לא תואם לסגירה", c)
    latest = max([d for s in (stocks, israel) for x in (s.get("tickers") or {}).values() if (d := _d(x.get("pxDate")))] or [None]) if (stocks or israel) else None
    add(C, "מחיר נוכחי קבוע בטקסט (להמיר לטוקן)", stale_prose(root, latest))
    c, l = debt_check(ld("data/debt.json"), today)
    add(C, "חוב לא סביר", c)
    add(L, "חוב — מטבע", l)
    c, _ = regional_check(ld("data/regional.json"))
    add(C, "נתון אזורי חריג", c)
    c, l = valuation_check(val, ld("data/research.json"), ld("content/site/houses.json"))
    add(C, "שווי רחוק מהמחיר מדורג אטרקטיבית", c)
    add(L, "אנליסטים: התפלגות/כפילויות", l)
    for k, v in text_check(root).items():
        add(C, k, v)
    add(C, "קישור שבור (רווח או עברית בכתובת)", url_check(root))
    add(L, "לשון עתיד על תאריך שעבר (לעדכן את הטקסט)", past_future_check(root, today))
    add(C, "JSON לא תקין ב-data", json_validity(root))
    return C, L


if __name__ == "__main__":
    c, l = run(pathlib.Path(__file__).resolve().parent.parent)
    print("\n".join(["חשוב: " + x for x in c] + ["משני: " + x for x in l]))
