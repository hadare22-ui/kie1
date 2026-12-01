"""נתוני מאקרו עולמיים ממקורות רשמיים → data/macro_world.json

ריבית בנק מרכזי, אינפלציה שנתית, תשואת אג"ח ממשלתית ל-10 שנים, עקום ישראל, ולוח החלטות ריבית ופרסומים.
כל מקור עצמאי: כישלון של אחד נרשם ב-errors ולא מפיל את השאר; ערך שנכשל נלקח מהריצה הקודמת (עם התאריך המקורי שלו).

מקורות:
  BIS (stats.bis.org)                 — ריבית מדיניות (WS_CBPOL) ואינפלציה (WS_LONG_CPI)
  OECD (sdmx.oecd.org)                — אינפלציה ותשואות 10 שנים חודשיות (השלמה ל-BIS)
  הבנק המרכזי של טייוואן (CBC)        — ריבית (טייוואן אינה ב-BIS)
  הלשכה לסטטיסטיקה של טייוואן (DGBAS) — אינפלציה (פעם בשבוע — קובץ גדול)
  בנק ישראל (SDMX, ZCM)               — עקום אפס-קופון נומינלי וצמוד, ציפיות אינפלציה
  בונדסבנק                            — תשואת גרמניה 10 שנים, יומית
  משרד האוצר של יפן (MOF)             — תשואת יפן 10 שנים, יומית
  ECB                                 — תשואות 10 שנים חודשיות של מדינות גוש האירו
  Yahoo                               — אג"ח ארה"ב בזמן אמת (^IRX ^FVX ^TNX ^TYX) — ב-collect_data
  הפד, ECB, בנק ישראל, BEA            — לוח מועדים
"""
import csv
import datetime as dt
import html
import io
import json
import pathlib
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET  # noqa: N817

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data/macro_world.json"
UA = {"User-Agent": "Mozilla/5.0 (F4U research collector)", "Accept-Encoding": "identity"}
TODAY = dt.date.today()
ERR = []

# קוד מדינה באתר → קודי BIS / OECD
COUNTRIES = {
    "us": {"he": "ארה״ב", "bis": "US", "oecd": "USA"},
    "il": {"he": "ישראל", "bis": "IL", "oecd": "ISR"},
    "eu": {"he": "גוש האירו", "bis": "XM", "oecd": "EA20"},
    "uk": {"he": "בריטניה", "bis": "GB", "oecd": "GBR"},
    "japan": {"he": "יפן", "bis": "JP", "oecd": "JPN"},
    "south-korea": {"he": "דרום קוריאה", "bis": "KR", "oecd": "KOR"},
    "china": {"he": "סין", "bis": "CN", "oecd": "CHN"},
    "india": {"he": "הודו", "bis": "IN", "oecd": "IND"},
    "poland": {"he": "פולין", "bis": "PL", "oecd": "POL"},
    "france": {"he": "צרפת", "bis": "XM", "bis_cpi": "FR", "oecd": "FRA"},  # ריבית: ה-ECB
    "taiwan": {"he": "טייוואן", "bis": None, "oecd": None},
}


def get(url, timeout=60, raw=False, tries=3):
    import time
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                b = r.read()
            if not raw and len(b) < 40:
                raise ValueError(f"תשובה ריקה ({len(b)} בתים)")
            return b if raw else b.decode("utf-8-sig", "ignore")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(3 * (i + 1))
    raise last


def num(v):
    try:
        x = float(str(v).replace(",", "."))
        return x if x == x else None  # NaN
    except (TypeError, ValueError):
        return None


def dmy(d):
    return d.strftime("%d.%m.%Y")


def period_date(p):
    """'2026-10' / '2026-10-31' / '2026M10' → תאריך"""
    p = p.replace("M", "-")
    if len(p) == 7:
        y, m = p.split("-")
        return dt.date(int(y), int(m), 1)
    return dt.date.fromisoformat(p[:10])


def sdmx_csv(url):
    return list(csv.DictReader(io.StringIO(get(url))))


def safe(label, fn, *a):
    try:
        return fn(*a)
    except Exception as e:  # noqa: BLE001
        ERR.append(f"{label}: {type(e).__name__}: {str(e)[:160]}")
        return None


# ---------- ריבית ----------

def bis_policy():
    codes = sorted({c["bis"] for c in COUNTRIES.values() if c["bis"]})
    rows = sdmx_csv(f"https://stats.bis.org/api/v1/data/WS_CBPOL/D.{'+'.join(codes)}/all?lastNObservations=40&format=csv")
    out = {}
    for r in rows:
        v, p, c = num(r.get("OBS_VALUE")), r.get("TIME_PERIOD", ""), r.get("REF_AREA")
        if v is None or not p:
            continue
        d = period_date(p)
        cur = out.get(c)
        if not cur or d > cur["_d"]:
            out[c] = {"v": v, "_d": d}
    # תאריך השינוי האחרון: הערך הקודם השונה בחלון
    for r in sorted(rows, key=lambda r: r.get("TIME_PERIOD", "")):
        c, v = r.get("REF_AREA"), num(r.get("OBS_VALUE"))
        if c in out and v is not None and v != out[c]["v"]:
            out[c]["prev"] = v
    return out


def taiwan_policy():
    txt = get("https://www.cbc.gov.tw/public/data/OpenData/%E7%B6%93%E7%A0%94%E8%99%95/EG28D01.csv")
    best = None
    for row in csv.reader(io.StringIO(txt)):
        if len(row) < 2 or not re.fullmatch(r"\d{8}", row[0].strip()):
            continue
        d = dt.datetime.strptime(row[0].strip(), "%Y%m%d").date()
        v = num(row[1])
        if v is not None and (not best or d > best[0]):
            best = (d, v)
    if not best:
        raise ValueError("CBC: אין נתונים")
    return {"v": best[1], "changed": dmy(best[0]), "src": "הבנק המרכזי של טייוואן (ריבית ניכיון)"}


# ---------- אינפלציה ----------

def bis_cpi():
    codes = sorted({c.get("bis_cpi", c["bis"]) for c in COUNTRIES.values() if c["bis"]})
    rows = sdmx_csv(f"https://stats.bis.org/api/v1/data/WS_LONG_CPI/M.{'+'.join(codes)}.771/all?lastNObservations=3&format=csv")
    out = {}
    for r in rows:
        v, p, c = num(r.get("OBS_VALUE")), r.get("TIME_PERIOD", ""), r.get("REF_AREA")
        if v is None or not p:
            continue
        d = period_date(p)
        if c not in out or d > out[c]["_d"]:
            out[c] = {"v": round(v, 2), "_d": d}
    return out


def oecd_cpi():
    codes = sorted({c["oecd"] for c in COUNTRIES.values() if c["oecd"]})
    rows = sdmx_csv("https://sdmx.oecd.org/public/rest/data/OECD.SDD.TPS,DSD_PRICES@DF_PRICES_ALL,1.0/"
                    f"{'+'.join(codes)}.M.N.CPI.PA._T.N.GY?lastNObservations=1&format=csvfilewithlabels")
    out = {}
    for r in rows:
        v, p = num(r.get("OBS_VALUE")), r.get("TIME_PERIOD", "")
        if v is not None and p:
            out[r["REF_AREA"]] = {"v": round(v, 2), "_d": period_date(p)}
    return out


def taiwan_cpi(prev):
    """קובץ ה-XML של DGBAS שוקל כ-27MB — נקרא פעם בשבוע; בשאר הימים נשאר הערך הקודם."""
    if prev and prev.get("fetched") and (TODAY - dt.date.fromisoformat(prev["fetched"])).days < 7:
        return prev
    b = get("https://ws.dgbas.gov.tw/001/Upload/461/relfile/11525/230543/pr0101a3m.xml", timeout=180, raw=True)
    best = None
    for _, el in ET.iterparse(io.BytesIO(b)):
        if el.tag != "Obs":
            continue
        item, typ = el.findtext("Item") or "", el.findtext("TYPE") or ""
        if item.startswith("總指數") and "年增率" in typ:
            d, v = period_date(el.findtext("TIME_PERIOD") or ""), num(el.findtext("Item_VALUE"))
            if v is not None and (not best or d > best[0]):
                best = (d, v)
        el.clear()
    if not best:
        raise ValueError("DGBAS: לא נמצא מדד כללי")
    return {"v": best[1], "period": best[0].strftime("%m.%Y"), "src": "הלשכה לסטטיסטיקה של טייוואן (DGBAS)",
            "fetched": TODAY.isoformat()}


# ---------- תשואות ----------

def oecd_lt():
    codes = sorted({c["oecd"] for c in COUNTRIES.values() if c["oecd"]})
    rows = sdmx_csv("https://sdmx.oecd.org/public/rest/data/OECD.SDD.STES,DSD_STES@DF_FINMARK,4.0/"
                    f"{'+'.join(codes)}.M.IRLT.PA.....?lastNObservations=2&format=csvfilewithlabels")
    out = {}
    for r in rows:
        v, p = num(r.get("OBS_VALUE")), r.get("TIME_PERIOD", "")
        if v is None or not p:
            continue
        d = period_date(p)
        o = out.setdefault(r["REF_AREA"], [])
        o.append((d, v))
    res = {}
    for c, pts in out.items():
        pts.sort()
        res[c] = {"v": round(pts[-1][1], 2), "period": pts[-1][0].strftime("%m.%Y"), "src": "OECD"}
        if len(pts) > 1:
            res[c]["chg_m_bp"] = round((pts[-1][1] - pts[-2][1]) * 100)
    return res


def bundesbank_10y():
    rows = get("https://api.statistiken.bundesbank.de/rest/data/BBSIS/D.I.ZST.ZI.EUR.S1311.B.A604.R10XX.R.A.A._Z._Z.A"
               "?lastNObservations=30&format=csv").splitlines()
    pts = []
    for line in rows:
        p = line.split(";")
        if len(p) >= 2 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p[0]) and num(p[1]) is not None:
            pts.append((dt.date.fromisoformat(p[0]), num(p[1])))
    if not pts:
        raise ValueError("Bundesbank: אין נתונים")
    pts.sort()
    return series_point(pts, "הבונדסבנק")


def mof_japan_10y():
    txt = get("https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/jgbcme.csv")
    pts = []
    head = None
    for row in csv.reader(io.StringIO(txt)):
        if row and row[0].strip().lower() == "date":
            head = [h.strip() for h in row]
            continue
        if head and row and re.fullmatch(r"\d{4}/\d{1,2}/\d{1,2}", row[0].strip()):
            try:
                v = num(row[head.index("10Y")])
            except ValueError:
                v = num(row[10]) if len(row) > 10 else None
            if v is not None:
                pts.append((dt.datetime.strptime(row[0].strip(), "%Y/%m/%d").date(), v))
    if not pts:
        raise ValueError("MOF: אין נתונים")
    pts.sort()
    return series_point(pts, "משרד האוצר של יפן")


def boe_10y():
    """בנק אנגליה: תשואת פאר נומינלית ל-10 שנים (IUDMNPY), יומית, בפיגור של 2–3 ימי עסקים."""
    since = (TODAY - dt.timedelta(days=45)).strftime("%d/%b/%Y")
    txt = get("https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp?csv.x=yes"
              f"&Datefrom={since}&Dateto=now&SeriesCodes=IUDMNPY&CSVF=TN&UsingCodes=Y&VPD=Y&VFD=N")
    pts = []
    for row in csv.reader(io.StringIO(txt)):
        if len(row) >= 2 and num(row[1]) is not None:
            try:
                pts.append((dt.datetime.strptime(row[0].strip(), "%d %b %Y").date(), num(row[1])))
            except ValueError:
                pass
    if not pts:
        raise ValueError("BoE: אין נתונים")
    pts.sort()
    return series_point(pts, "בנק אנגליה")


def ecb_country_10y():
    rows = sdmx_csv("https://data-api.ecb.europa.eu/service/data/IRS/M.FR+DE+IT.L.L40.CI.0000.EUR.N.Z"
                    "?lastNObservations=2&format=csvdata")
    by = {}
    for r in rows:
        v = num(r.get("OBS_VALUE"))
        if v is not None:
            by.setdefault(r["REF_AREA"], []).append((period_date(r["TIME_PERIOD"]), v))
    out = {}
    for c, pts in by.items():
        pts.sort()
        out[c] = {"v": round(pts[-1][1], 2), "period": pts[-1][0].strftime("%m.%Y"), "src": "ECB"}
        if len(pts) > 1:
            out[c]["chg_m_bp"] = round((pts[-1][1] - pts[-2][1]) * 100)
    return out


def ecb_euro_10y():
    rows = sdmx_csv("https://data-api.ecb.europa.eu/service/data/YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_10Y"
                    "?lastNObservations=30&format=csvdata")
    pts = sorted((dt.date.fromisoformat(r["TIME_PERIOD"]), num(r["OBS_VALUE"])) for r in rows if num(r.get("OBS_VALUE")) is not None)
    if not pts:
        raise ValueError("ECB: אין נתונים")
    return series_point(pts, "ECB")


def series_point(pts, src):
    d, v = pts[-1]
    o = {"v": round(v, 3), "date": dmy(d), "src": src}
    month_ago = [p for p in pts if p[0] <= d - dt.timedelta(days=28)]
    if month_ago:
        o["chg_m_bp"] = round((v - month_ago[-1][1]) * 100)
    week_ago = [p for p in pts if p[0] <= d - dt.timedelta(days=6)]
    if week_ago:
        o["chg_w_bp"] = round((v - week_ago[-1][1]) * 100)
    return o


def boi_curve():
    """עקום אפס-קופון של בנק ישראל (חודשי): נומינלי (ZND), צמוד (ZRD) וציפיות אינפלציה גלומות."""
    rows = sdmx_csv("https://edge.boi.gov.il/FusionEdgeServer/sdmx/v2/data/dataflow/BOI.STATISTICS/ZCM/1.0/"
                    "?lastNObservations=2&format=csv")
    by = {}
    for r in rows:
        key = r.get("SERIES_CODE") or next((v for k, v in r.items() if k and "SERIES" in k.upper() and v), "")
        if not key:
            key = next((v for v in r.values() if isinstance(v, str) and v.startswith(("ZC_", "EXP_"))), "")
        v, p = num(r.get("OBS_VALUE")), r.get("TIME_PERIOD", "")
        if key and v is not None and p:
            by.setdefault(key, []).append((period_date(p), v))
    out = {"nominal": [], "real": [], "breakeven": []}
    period = None
    for tenor, he in (("02Y", "2 שנים"), ("05Y", "5 שנים"), ("10Y", "10 שנים")):
        for kind, code in (("nominal", f"ZC_TSB_ZND_{tenor}_MA"), ("real", f"ZC_TSB_ZRD_{tenor}_MA"),
                           ("breakeven", f"EXP_EXB_ZD_{tenor}_MA")):
            pts = sorted(by.get(code, []))
            if pts:
                period = max(period or pts[-1][0], pts[-1][0])
                chg = round((pts[-1][1] - pts[-2][1]) * 100) if len(pts) > 1 else None
                out[kind].append([he, round(pts[-1][1], 2), chg])
    if not out["nominal"]:
        raise ValueError("בנק ישראל ZCM: לא נמצאו סדרות 10/5/2 שנים — " + ", ".join(sorted(by)[:8]))
    out["period"] = period.strftime("%m.%Y")
    out["src"] = "בנק ישראל"
    return out


# ---------- לוח מועדים ----------

MONTHS = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August",
                                        "September", "October", "November", "December"], 1)}


def page_text(url):
    s = get(url)
    s = re.sub(r"<script.*?</script>|<style.*?</style>", " ", s, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub("<[^>]+>", " ", s)))


def fed_dates():
    t = page_text("https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm")
    out = []
    for m in re.finditer(r"(\d{4}) FOMC Meetings", t):
        y = int(m.group(1))
        seg = t[m.end(): m.end() + 8000]
        nxt = re.search(r"\d{4} FOMC Meetings", seg)
        seg = seg[: nxt.start()] if nxt else seg
        last_m = 0
        for mm in re.finditer(r"(January|February|March|April|May|June|July|August|September|October|November|December)"
                              r"(?:/(\w+))? (\d{1,2})-(\d{1,2})", seg):
            mon = MONTHS[mm.group(2)] if mm.group(2) in MONTHS else MONTHS[mm.group(1)]
            yy = y + (1 if mon < last_m else 0)
            last_m = mon
            try:
                out.append(dt.date(yy, mon, int(mm.group(4))))  # יום ההחלטה = היום השני
            except ValueError:
                pass
    return sorted(set(out))


def ecb_dates():
    t = page_text("https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html")
    out = []
    for m in re.finditer(r"(\d{2}/\d{2}/\d{4})\s+", t):
        txt = t[m.end(): m.end() + 160]
        txt = txt[: re.search(r"\d{2}/\d{2}/\d{4}", txt).start()] if re.search(r"\d{2}/\d{2}/\d{4}", txt) else txt
        if "monetary policy meeting" in txt and "non-monetary" not in txt and "Day 2" in txt:
            out.append(dt.datetime.strptime(m.group(1), "%d/%m/%Y").date())
    return sorted(set(out))


def boi_dates():
    out = set()
    for url in ("https://boi.org.il/roles/monetary-policy/interestdates",
                "https://boi.org.il/bank-of-israel/2027-2028-interest-rate-dates/"):
        try:
            s = get(url)
        except Exception as e:  # noqa: BLE001
            ERR.append(f"BOI dates {url}: {e}")
            continue
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", s, re.S):
            cells = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
            if cells:
                m = re.search(r"(\d{2})/(\d{2})/(20\d\d)", re.sub("<[^>]+>", "", cells[0]))
                if m:
                    out.add(dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1))))
    if not out:
        raise ValueError("בנק ישראל: לא נמצאו מועדים")
    return sorted(out)


BEA_KEEP = (("GDP (", "תוצר ארה״ב (BEA)"), ("Personal Income and Outlays", "הכנסה והוצאה אישית ומדד PCE (BEA)"))


def bea_events():
    s = get("https://www.bea.gov/news/schedule")
    out = []
    year = TODAY.year
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", s, re.S):
        c = [re.sub(r"\s+", " ", html.unescape(re.sub("<[^>]+>", " ", x))).strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if len(c) < 3:
            continue
        m = re.match(r"(January|February|March|April|May|June|July|August|September|October|November|December) (\d{1,2})", c[0])
        if not m:
            continue
        mon = MONTHS[m.group(1)]
        yy = year + (1 if mon < TODAY.month - 1 else 0)
        title = c[-1]
        for key, he in BEA_KEEP:
            if title.startswith(key):
                out.append({"d": dmy(dt.date(yy, mon, int(m.group(2)))), "title": he, "en": title})
                break
    return out


# ---------- הסתברות להחלטת הפד (כמו FedWatch) מחוזי הריבית העתידיים ----------

MCODE = "FGHJKMNQUVXZ"


def fed_odds(meetings):
    """לפי חוזה ריבית הפד העתידי (30 יום, CBOT) של חודש הפגישה הבאה: הריבית הממוצעת הגלומה בחודש,
    ומכאן הריבית הגלומה אחרי הפגישה; השינוי מול הריבית האפקטיבית (EFFR, FRED) מתורגם להסתברות לצעד של 0.25.
    זו אותה שיטה של FedWatch (CME), בקירוב — בלי הנחות על פגישות מאוחרות יותר."""
    import calendar
    import yfinance as yf
    rates = json.loads((ROOT / "data/rates.json").read_text(encoding="utf-8"))
    effr = ((rates.get("fred") or {}).get("effr") or {}).get("v")
    if effr is None:
        raise ValueError("אין EFFR ב-data/rates.json")
    nxt = next((d for d in meetings if d >= TODAY), None)
    if not nxt:
        raise ValueError("אין פגישה עתידית בלוח הפד")
    sym = f"ZQ{MCODE[nxt.month - 1]}{nxt.year % 100:02d}.CBT"
    h = yf.Ticker(sym).history(period="5d")
    px = float(h["Close"].dropna().iloc[-1]) if h is not None and not h.empty else None
    if not px:
        raise ValueError(f"אין מחיר ל-{sym}")
    avg = 100 - px
    nd = calendar.monthrange(nxt.year, nxt.month)[1]
    before = nxt.day  # הריבית החדשה נכנסת לתוקף ביום שאחרי ההחלטה
    after = nd - before
    if after < 5:  # פגישה בסוף החודש — לפי החוזה של החודש הבא
        nm = nxt.replace(day=1) + dt.timedelta(days=32)
        sym = f"ZQ{MCODE[nm.month - 1]}{nm.year % 100:02d}.CBT"
        h = yf.Ticker(sym).history(period="5d")
        post = 100 - float(h["Close"].dropna().iloc[-1])
    else:
        post = (avg * nd - effr * before) / after
    move = post - effr
    p = max(0.0, min(1.0, abs(move) / 0.25))
    return {"meeting": dmy(nxt), "effr": effr, "implied_after": round(post, 3), "move_bp": round(move * 100),
            "direction": "העלאה" if move > 0 else "הורדה", "prob": round(p * 100), "contract": sym,
            "date": dmy(h.index[-1].date()), "src": "חוזי ריבית הפד העתידיים (CBOT, יאהו פייננס); ריבית אפקטיבית: FRED"}


# ---------- ראשי ----------

def main():
    try:
        prev = json.loads(OUT.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        prev = {}
    pc = prev.get("countries", {})

    pol = safe("BIS policy", bis_policy) or {}
    tw_pol = safe("CBC Taiwan", taiwan_policy)
    cpi_b = safe("BIS CPI", bis_cpi) or {}
    cpi_o = safe("OECD CPI", oecd_cpi) or {}
    tw_cpi = safe("DGBAS Taiwan", taiwan_cpi, (pc.get("taiwan") or {}).get("cpi"))
    lt_o = safe("OECD 10Y", oecd_lt) or {}
    ecb_c = safe("ECB country 10Y", ecb_country_10y) or {}
    de = safe("Bundesbank 10Y", bundesbank_10y)
    jp = safe("MOF Japan 10Y", mof_japan_10y)
    ea = safe("ECB euro 10Y", ecb_euro_10y)
    il = safe("BOI ZCM", boi_curve)
    uk = safe("BoE 10Y", boe_10y)

    countries = {}
    for k, c in COUNTRIES.items():
        o, old = {"he": c["he"]}, pc.get(k, {})
        if c["bis"] in pol:
            p = pol[c["bis"]]
            o["policy"] = {"v": p["v"], "date": dmy(p["_d"]), "src": "BIS" + (" (ריבית ה-ECB)" if c["bis"] == "XM" else "")}
            if "prev" in p:
                o["policy"]["prev"] = p["prev"]
        elif k == "taiwan" and tw_pol:
            o["policy"] = tw_pol
        elif old.get("policy"):
            o["policy"] = old["policy"]
        cands = []
        bc = c.get("bis_cpi", c["bis"])
        if bc in cpi_b:
            cands.append((cpi_b[bc]["_d"], cpi_b[bc]["v"], "BIS"))
        if c["oecd"] in cpi_o:
            cands.append((cpi_o[c["oecd"]]["_d"], cpi_o[c["oecd"]]["v"], "OECD"))
        if cands:
            d, v, s = max(cands)
            if d >= TODAY - dt.timedelta(days=200):
                o["cpi"] = {"v": v, "period": d.strftime("%m.%Y"), "src": s}
        if k == "taiwan" and tw_cpi:
            o["cpi"] = tw_cpi
        if "cpi" not in o and old.get("cpi"):
            o["cpi"] = old["cpi"]
        y = None
        if k == "uk":
            y = uk or lt_o.get("GBR")
        elif k in ("india", "south-korea", "poland", "china", "us"):
            y = lt_o.get(c["oecd"])
        elif k == "france":
            y = ecb_c.get("FR") or lt_o.get("FRA")
        elif k == "japan":
            y = jp or lt_o.get("JPN")
        elif k == "eu":
            y = de and dict(de, note="גרמניה")
        elif k == "il":
            y = il and {"v": il["nominal"][-1][1], "period": il["period"], "src": il["src"],
                        **({"chg_m_bp": il["nominal"][-1][2]} if il["nominal"][-1][2] is not None else {})}
        if y:
            o["y10"] = y
        elif old.get("y10"):
            o["y10"] = old["y10"]
        countries[k] = o
    if ecb_c.get("IT"):
        countries["italy"] = {"he": "איטליה", "y10": ecb_c["IT"]}

    fed_meetings = safe("Fed calendar (odds)", fed_dates) or []
    fo = safe("Fed odds", fed_odds, fed_meetings) if fed_meetings else None

    cal = []
    for label, fn, title, tick in (("Fed", fed_dates, "החלטת הריבית של הפד", ["SOFI", "HOOD"]),
                                   ("ECB", ecb_dates, "החלטת הריבית של הבנק המרכזי האירופי", []),
                                   ("BOI", boi_dates, "החלטת הריבית של בנק ישראל", ["ONDS"])):
        ds = safe(f"{label} calendar", fn)
        if ds is None:
            cal += [e for e in prev.get("calendar", []) if e.get("title") == title]
            continue
        cal += [{"d": dmy(d), "title": title, "k": "מאקרו", "t": tick} for d in ds if d >= TODAY]
    bea = safe("BEA calendar", bea_events)
    if bea is None:
        cal += [e for e in prev.get("calendar", []) if "(BEA)" in e.get("title", "")]
    else:
        cal += [dict(e, k="מאקרו", t=[]) for e in bea]

    out = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
           "countries": countries, "il_curve": il or prev.get("il_curve"),
           "de10": de or prev.get("de10"), "ea10": ea or prev.get("ea10"),
           "calendar": cal, "fed_odds": fo or prev.get("fed_odds"), "errors": ERR}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"macro: {len(countries)} countries, {len(cal)} calendar, errors: {ERR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
