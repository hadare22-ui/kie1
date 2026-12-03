"""מאקרו ישראל — מספרים רשמיים בלבד → data/israel_macro.json

מקורות (רשמיים ופתוחים, בלי גריפת אתרי חדשות):
  בנק ישראל — SDMX (edge.boi.gov.il):
    BR   MNT_RIB_BOI_D                 ריבית בנק ישראל (יומי)
    EXR  RER_USD_ILS, RER_EUR_ILS       שער יציג (יומי)
    ZCM  ZC_TSB_ZND_{02,05,10}Y_MA      תשואת אג״ח ממשלתי שקלי — עקום אפס-קופון, ממוצע חודשי
    ZCM  EXP_EXB_ZD_5Y_MA               ציפיות אינפלציה גלומות ל-5 שנים (ממוצע חודשי)
    LBM  UE_R_M_SA                      שיעור אבטלה מנוכה עונתיות (סקר כוח אדם של הלמ״ס, בהפצת בנק ישראל —
                                        בממשק הסדרות של הלמ״ס הסדרה החודשית נעצרה בדצמבר 2025)
  הלשכה המרכזית לסטטיסטיקה:
    api.cbs.gov.il/index   120010       מדד המחירים לצרכן — שינוי חודשי ו-12 חודשים
    apis.cbs.gov.il/series 64043        תוצר מקומי גולמי, מחירי 2020 משורשרים, מנוכה עונתיות → צמיחה רבעונית בשיעור שנתי
    apis.cbs.gov.il/series 19, 80, 5    יצוא סחורות, יבוא סחורות, גירעון סחר (נטו, מיליוני $, נתונים מקוריים)

בדיקות לפני שמירה (פריט שנכשל — נשאר הערך הקודם ונרשם ב-missing; מספר לא סביר לא עולה):
  טווח סביר לכל פריט (ריבית 0–15, מדד חודשי ‎−3..+3, 12 חודשים ‎−5..+20, אבטלה 1–20, תשואות 0–15, מט״ח 2–6 ...),
  ותאריך שאינו ישן מפיגור הפרסום הרגיל: יומי ≤ 7 ימים, חודשי ≤ 75 ימים, רבעוני ≤ 150 ימים (מסוף התקופה).
  כל הריצה נכשלה (אין אף פריט) — הקובץ הקודם נשאר ויציאה בקוד 1.

שימוש: python3 scripts/collect_israel_macro.py [--out data/israel_macro.json]
"""
import argparse
import calendar
import csv
import datetime as dt
import io
import json
import pathlib
import sys
import time
import urllib.request

UA = {"User-Agent": "Mozilla/5.0 (F4U research collector)", "Accept-Encoding": "identity"}
TIMEOUT, RETRY_WAIT = 20, 3
BOI = "https://edge.boi.gov.il/FusionEdgeServer/sdmx/v2/data/dataflow/BOI.STATISTICS/"
CBS_IDX = "https://api.cbs.gov.il/index/data/price?id={id}&format=json&last={n}"
CBS_SER = "https://apis.cbs.gov.il/series/data/list?id={id}&format=json&download=false&lang=he&last={n}"
SRC_BOI, SRC_CBS = "בנק ישראל", "הלשכה המרכזית לסטטיסטיקה"
MAX_AGE = {"D": 7, "M": 75, "Q": 150}  # ימים מסוף התקופה
RANGE = {"boi_rate": (0, 15), "cpi_m": (-3, 3), "cpi_12m": (-5, 20), "unemp": (1, 20), "gdp_q": (-40, 60),
         "exports": (1, 30), "imports": (1, 40), "trade_bal": (-25, 15), "il_2y": (0, 15), "il_5y": (0, 15),
         "il_10y": (0, 15), "be_5y": (-5, 15), "usdils_boi": (2, 6), "eurils_boi": (2, 6)}


def http_get(url):
    """בקשה אחת + ניסיון חוזר אחד; מחזיר טקסט."""
    last = None
    for i in range(2):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=TIMEOUT) as r:
                b = r.read()
            if len(b) < 40:
                raise ValueError(f"תשובה ריקה ({len(b)} בתים)")
            return b.decode("utf-8-sig", "ignore")
        except Exception as e:  # noqa: BLE001
            last = e
            if i == 0:
                time.sleep(RETRY_WAIT)
    raise last


# ---------- תקופות ----------

def period(p):
    """'2026-12-03' → ('D', תאריך) · '2026-10' → ('M', 1 בחודש) · '2026-Q3' → ('Q', 1 ברבעון)."""
    p = str(p).strip()
    if "-Q" in p:
        y, q = p.split("-Q")
        return "Q", dt.date(int(y), 3 * int(q) - 2, 1)
    if len(p) == 7:
        return "M", dt.date(int(p[:4]), int(p[5:7]), 1)
    return "D", dt.date.fromisoformat(p[:10])


def period_end(freq, d):
    if freq == "D":
        return d
    m = d.month + (2 if freq == "Q" else 0)
    return dt.date(d.year, m, calendar.monthrange(d.year, m)[1])


def label(freq, d):
    if freq == "D":
        return d.strftime("%d.%m.%Y")
    if freq == "Q":
        return f"רבעון {(d.month - 1) // 3 + 1} {d.year}"
    return d.strftime("%m.%Y")


# ---------- מפענחים ----------

def parse_boi_csv(text):
    """CSV של SDMX בנק ישראל → {SERIES_CODE: [(freq, date, value)...] ממוין}."""
    out = {}
    for r in csv.DictReader(io.StringIO(text)):
        code, p, v = r.get("SERIES_CODE"), r.get("TIME_PERIOD"), r.get("OBS_VALUE")
        if not code or not p or v in (None, ""):
            continue
        try:
            f, d = period(p)
            out.setdefault(code, []).append((f, d, float(v)))
        except ValueError:
            continue
    for k in out:
        out[k].sort(key=lambda x: x[1])
    return out


def parse_cbs_index(text):
    """api.cbs.gov.il/index — [(date, שינוי חודשי %, שינוי 12 חודשים %)] ממוין (חודשים בלבד)."""
    d = json.loads(text)
    pts = []
    for s in d.get("month") or []:
        for x in s.get("date") or []:
            if x.get("percent") is None or x.get("percentYear") is None:
                continue
            pts.append((dt.date(int(x["year"]), int(x["month"]), 1), float(x["percent"]), float(x["percentYear"])))
    return sorted(pts)


def parse_cbs_series(text):
    """apis.cbs.gov.il/series — {id: [(freq, date, value)] ממוין}. תקופה 'YYYY-MM'; ברבעוני החודש הוא סוף הרבעון."""
    d = json.loads(text)
    out = {}
    for s in (d.get("DataSet") or {}).get("Series") or []:
        freq = {3: "M", 2: "Q"}.get((s.get("time") or {}).get("value"))  # 3 = חודש, 2 = רבע (1 = שנה — לא בשימוש)
        if not freq:
            continue
        pts = []
        for o in s.get("obs") or []:
            v = o.get("Value")
            if v is None:
                continue
            y, m = int(o["TimePeriod"][:4]), int(o["TimePeriod"][5:7])
            if freq == "Q":
                m -= 2  # 2026-09 = רבעון 3 → 1.7.2026
            pts.append((freq, dt.date(y, m, 1), float(v)))
        out[int(s["id"])] = sorted(pts, key=lambda x: x[1])
    return out


# ---------- בניית הפריטים ----------

def item(key, he, unit, freq, d, v, src, url, prev=None, prev_d=None, chg_u="pp", nd=2, **extra):
    o = {"he": he, "v": round(v, nd), "unit": unit, "freq": freq, "date": label(freq, d), "asof": period_end(freq, d).isoformat(),
         "src": src, "url": url}
    if prev is not None:
        o["prev"] = round(prev, nd)
        o["prev_date"] = label(freq, prev_d)
        o["chg"] = round((v / prev - 1) * 100, 2) if chg_u == "%" else round(v - prev, nd)
        o["chg_u"] = chg_u
    o.update(extra)
    return key, o


def last2(pts):
    if not pts:
        raise ValueError("אין תצפיות")
    return pts[-1], (pts[-2] if len(pts) > 1 else None)


def b_rate(get):
    url = BOI + "BR/1.0/MNT_RIB_BOI_D?format=csv&lastNObservations=500"
    pts = parse_boi_csv(get(url)).get("MNT_RIB_BOI_D", [])
    (f, d, v), _ = last2(pts)
    # השינוי האחרון בריבית: התצפית האחרונה עם ערך שונה בחלון
    older = [p for p in pts if p[2] != v]
    extra = {}
    if older:
        changed = next(p for p in pts if p[1] > older[-1][1])
        extra["changed"] = changed[1].strftime("%d.%m.%Y")
    yield item("boi_rate", "ריבית בנק ישראל", "%", f, d, v, SRC_BOI, url,
               prev=older[-1][2] if older else None, prev_d=older[-1][1] if older else None, **extra)


def b_fx(get):
    url = BOI + "EXR/1.0/RER_USD_ILS+RER_EUR_ILS?format=csv&lastNObservations=5"
    s = parse_boi_csv(get(url))
    for key, code, he in (("usdils_boi", "RER_USD_ILS", "שער יציג דולר-שקל"), ("eurils_boi", "RER_EUR_ILS", "שער יציג אירו-שקל")):
        (f, d, v), p = last2(s.get(code, []))
        yield item(key, he, "₪", f, d, v, SRC_BOI, url, prev=p and p[2], prev_d=p and p[1], chg_u="%", nd=4)


def b_curve(get):
    codes = {"il_2y": ("ZC_TSB_ZND_02Y_MA", "תשואת אג״ח ממשלתי שקלי — 2 שנים"),
             "il_5y": ("ZC_TSB_ZND_05Y_MA", "תשואת אג״ח ממשלתי שקלי — 5 שנים"),
             "il_10y": ("ZC_TSB_ZND_10Y_MA", "תשואת אג״ח ממשלתי שקלי — 10 שנים"),
             "be_5y": ("EXP_EXB_ZD_5Y_MA", "ציפיות אינפלציה גלומות — 5 שנים")}
    url = BOI + "ZCM/1.0/" + "+".join(c for c, _ in codes.values()) + "?format=csv&lastNObservations=2"
    s = parse_boi_csv(get(url))
    for key, (code, he) in codes.items():
        if not s.get(code):
            yield key, ValueError(f"הסדרה {code} חסרה בתשובה")
            continue
        (f, d, v), p = last2(s[code])
        yield item(key, he, "%", f, d, v, SRC_BOI, url, prev=p and p[2], prev_d=p and p[1],
                   note="עקום אפס-קופון, ממוצע חודשי")


def b_unemp(get):
    url = BOI + "LBM/1.0/UE_R_M_SA?format=csv&lastNObservations=2"
    (f, d, v), p = last2(parse_boi_csv(get(url)).get("UE_R_M_SA", []))
    yield item("unemp", "שיעור אבטלה", "%", f, d, v, SRC_CBS + " (סקר כוח אדם) · " + SRC_BOI, url,
               prev=p and p[2], prev_d=p and p[1], nd=1, note="מנוכה עונתיות, בני 15 ומעלה")


def c_cpi(get):
    url = CBS_IDX.format(id=120010, n=2)
    pts = parse_cbs_index(get(url))
    if not pts:
        raise ValueError("אין תצפיות")
    d, m, y = pts[-1]
    p = pts[-2] if len(pts) > 1 else None
    yield item("cpi_m", "מדד המחירים לצרכן — שינוי חודשי", "%", "M", d, m, SRC_CBS, url,
               prev=p and p[1], prev_d=p and p[0], nd=1)
    yield item("cpi_12m", "אינפלציה — 12 חודשים", "%", "M", d, y, SRC_CBS, url,
               prev=p and p[2], prev_d=p and p[0], nd=1)


def c_gdp(get):
    url = CBS_SER.format(id=64043, n=3)
    pts = parse_cbs_series(get(url)).get(64043, [])
    if len(pts) < 2:
        raise ValueError("פחות משני רבעונים")
    ann = [(pts[i][1], ((pts[i][2] / pts[i - 1][2]) ** 4 - 1) * 100) for i in range(1, len(pts))]
    d, v = ann[-1]
    p = ann[-2] if len(ann) > 1 else None
    yield item("gdp_q", "צמיחת התוצר — רבעון", "%", "Q", d, v, SRC_CBS, url, prev=p and p[1], prev_d=p and p[0], nd=1,
               note="שיעור שנתי, מנוכה עונתיות, מחירים קבועים")


def c_trade(get):
    url = CBS_SER.format(id="19,80,5", n=2)
    s = parse_cbs_series(get(url))
    ex, im, deficit = s.get(19, []), s.get(80, []), s.get(5, [])
    if not ex or not im:
        raise ValueError("יצוא/יבוא חסרים בתשובה")
    (f, d, e), pe = last2(ex)
    (_, d2, i), pi = last2(im)
    if d != d2:
        raise ValueError(f"יצוא ({d}) ויבוא ({d2}) מחודשים שונים")
    if deficit and deficit[-1][1] == d and abs((i - e) - deficit[-1][2]) > 1:
        raise ValueError(f"יבוא פחות יצוא ({i - e:.1f}) ≠ הגירעון שפורסם ({deficit[-1][2]})")
    bn = lambda x: x / 1000  # noqa: E731  מיליוני $ → מיליארדי $
    note = "סחורות, נטו, נתונים מקוריים"
    yield item("exports", "יצוא סחורות", "מיליארד $", f, d, bn(e), SRC_CBS, url, prev=pe and bn(pe[2]), prev_d=pe and pe[1], note=note)
    yield item("imports", "יבוא סחורות", "מיליארד $", f, d, bn(i), SRC_CBS, url, prev=pi and bn(pi[2]), prev_d=pi and pi[1], note=note)
    pb = bn(pe[2] - pi[2]) if pe and pi and pe[1] == pi[1] else None
    yield item("trade_bal", "מאזן סחר סחורות", "מיליארד $", f, d, bn(e - i), SRC_CBS, url, prev=pb, prev_d=pe and pe[1], note=note)


SOURCES = {"boi_rate": b_rate, "fx": b_fx, "curve": b_curve, "unemp": b_unemp, "cpi": c_cpi, "gdp": c_gdp, "trade": c_trade}
EXPECTED = {"boi_rate": ["boi_rate"], "fx": ["usdils_boi", "eurils_boi"], "curve": ["il_2y", "il_5y", "il_10y", "be_5y"],
            "unemp": ["unemp"], "cpi": ["cpi_m", "cpi_12m"], "gdp": ["gdp_q"], "trade": ["exports", "imports", "trade_bal"]}


def validate(key, o, today, lag_mult=1):
    """רשימת בעיות (ריקה = תקין)."""
    errs = []
    lo, hi = RANGE[key]
    if not lo <= o["v"] <= hi:
        errs.append(f"ערך {o['v']} מחוץ לטווח {lo}–{hi}")
    if o.get("prev") is not None and not lo <= o["prev"] <= hi:
        errs.append(f"ערך קודם {o['prev']} מחוץ לטווח")
    asof = dt.date.fromisoformat(o["asof"])
    age = (today - asof).days
    if age > MAX_AGE[o["freq"]] * lag_mult:
        errs.append(f"נתון ישן: {o['date']} ({age} ימים)")
    if o["freq"] == "D" and asof > today + dt.timedelta(days=1):
        errs.append(f"תאריך עתידי {o['date']}")
    return errs


def collect(get, prev_items, today):
    items, missing = {}, []
    cache = {}

    def cget(url):
        if url not in cache:
            try:
                cache[url] = ("ok", get(url))
            except Exception as e:  # noqa: BLE001
                cache[url] = ("err", e)
        st, val = cache[url]
        if st == "err":
            raise val
        return val

    def fail(key, why):
        old = prev_items.get(key)
        if old and not validate(key, old, today, lag_mult=2):
            items[key] = old
            missing.append(f"{key}: נשאר הערך מ-{old.get('date', '?')} ({why[:140]})")
        else:
            missing.append(f"{key}: {why[:140]}")

    for name, fn in SOURCES.items():
        got = set()
        try:
            for key, o in fn(cget):
                got.add(key)
                if isinstance(o, Exception):
                    fail(key, str(o))
                    continue
                errs = validate(key, o, today)
                if errs:
                    fail(key, "; ".join(errs))
                else:
                    items[key] = o
        except Exception as e:  # noqa: BLE001
            for key in EXPECTED[name]:
                if key not in got:
                    got.add(key)
                    fail(key, f"{type(e).__name__}: {e}")
        for key in EXPECTED[name]:
            if key not in got:
                fail(key, "לא הוחזר מהמקור")
    return items, missing


def main(argv=None, get=http_get, today=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/israel_macro.json")
    a = ap.parse_args(argv)
    today = today or dt.date.today()
    out_p = pathlib.Path(a.out)
    try:
        prev = json.loads(out_p.read_text(encoding="utf-8")).get("items", {}) if out_p.exists() else {}
    except Exception:  # noqa: BLE001
        prev = {}
    items, missing = collect(get, prev, today)
    if not items:
        print("FAIL: אין אף נתון מאקרו — הקובץ הקודם נשאר", missing, file=sys.stderr)
        return 1
    res = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "src": f"{SRC_BOI} · {SRC_CBS}", "items": items, "missing": missing}
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(res, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print({k: (v["v"], v["date"]) for k, v in items.items()}, "missing:", missing)
    return 0


if __name__ == "__main__":
    sys.exit(main())
