"""סוכן הרעיונות (המשתמש, 22.12.2026 — בהשראת Money Plays): רעיונות השקעה חדשים, בדיקה מול הגרף ומול הדוחות ל-SEC,
ותיק נייר של 100$ לכל רעיון מול אותם 100$ ב-S&P 500. בלי מודל — קוד בלבד, בלי עלות.

מקורות (כולם רשמיים / כבר נאספים באתר):
  יקום המניות — החזקות SPY ו-QQQ מדוח N-PORT האחרון ב-SEC EDGAR; CUSIP → סימול דרך OpenFIGI (נשמר במטמון).
  מחירים — יאהו פייננס (yfinance), 14 חודשים של סגירות יומיות.
  אותות — data/superinvestors.json (פוזיציה חדשה בדוח 13F), data/insiders.json + data/insider_buys.json (קניית מנהלים בשוק הפתוח, לא בתוכנית; בכל היקום, כולל קנייה בקבוצה),
          data/research.json (העלאת דירוג של בית השקעות) — לשתי האחרונות יש נתונים רק למניות התיק.

רעיון נוצר כש:
  1. מומנטום — מניה עוברת לראשונה את כל 8 תנאי "תבנית המגמה" של מארק מינרביני (ראו template), עם דירוג עוצמה יחסית ≥ 70.
     עד MAX_NEW_MOMENTUM ביום, לפי העוצמה היחסית.
  2. 13F — משקיע-על פתח פוזיציה חדשה (דוח שלא נראה קודם).
  3. מניות התיק — קניית מנהלים מעל 100 אלף $ ב-30 הימים האחרונים, או העלאת דירוג ב-7 הימים האחרונים.
לכל מניה רעיון פעיל אחד; אות נוסף מצטרף לאותו רעיון (בלי עוד 100$).

תיק הנייר: 100$ בסגירה הראשונה אחרי שהרעיון הופיע, בלי מכירה; S&P 500 קיבל אותם 100$ באותו יום. בלי עמלות, מסים ודיבידנדים.
הקובץ data/ideas.json — רשימת הרעיונות מצטברת (append-only): רעיון לא נמחק.
"""
import datetime as dt
import json
import math
import pathlib
import re
import sys
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data/ideas.json"
UNI = ROOT / "data/universe.json"
UA = {"User-Agent": "kie1-research-bot (github.com/hadare22-ui/kie1)", "Accept-Encoding": "identity"}
FUNDS = {"SPY": 884394, "QQQ": 1067839}
MAX_NEW_MOMENTUM = 5
RS_MIN = 70
INSIDER_MIN = 100_000
BENCH = "^GSPC"


def load(p, default=None):
    try:
        return json.loads(pathlib.Path(p).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default if default is not None else {}


def http(url, data=None, headers=None, timeout=60):
    if "sec.gov" in url:  # SEC דורשת User-Agent עם פרטי קשר — אותו אחד של שאר האיסוף
        sys.path.insert(0, str(ROOT / "scripts"))
        import collect_research as cr
        return cr.get(url, cr.SEC_UA, timeout=timeout)
    req = urllib.request.Request(url, data=data, headers=dict(UA, **(headers or {})))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


# ---------------------------------------------------------------- יקום המניות (N-PORT)
def latest_nport(cik, get=http):
    sub = json.loads(get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json"))
    r = sub["filings"]["recent"]
    for f, acc, d, doc in zip(r["form"], r["accessionNumber"], r["filingDate"], r["primaryDocument"]):
        if f == "NPORT-P":
            return acc, d, f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/primary_doc.xml"
    return None, None, None


def parse_nport(xml):
    """[(name, cusip, pct)] — מניות רגילות בלבד (assetCat EC)."""
    out = []
    for blk in re.findall(r"<invstOrSec>(.*?)</invstOrSec>", xml, re.S):
        g = lambda tag: (re.search(rf"<{tag}>(.*?)</{tag}>", blk, re.S) or [None, None])[1]  # noqa: E731
        if (g("assetCat") or "") != "EC":
            continue
        # מזהה: ISIN (גם לחברות זרות בלי CUSIP, וגם כש-OpenFIGI לא מכירה את ה-CUSIP — נבדק: Sysco); אחרת CUSIP
        isin = (re.search(r'<isin value="([A-Z0-9]{12})"', blk) or [None, None])[1]
        cusip = isin or (g("cusip") or "").strip()
        if not re.fullmatch(r"[0-9A-Z]{9}|[A-Z]{2}[0-9A-Z]{10}", cusip) or cusip == "000000000":
            continue
        try:
            pct = float(g("pctVal") or 0)
        except ValueError:
            pct = 0.0
        out.append((html_unescape(g("name") or ""), cusip, pct))
    return out


def html_unescape(s):
    import html
    return html.unescape(s).strip()


def figi(cusips, cache, post=None, pause=2.6):
    """CUSIP → סימול יאהו (OpenFIGI, 10 בבקשה, עד 25 בקשות בדקה בלי מפתח). לא נמצא — None (נשמר, לא נבדק שוב)."""
    post = post or (lambda body: http("https://api.openfigi.com/v3/mapping", body.encode(), {"Content-Type": "application/json"}))
    def ask(ids, us):
        out = {}
        for i in range(0, len(ids), 10):
            chunk = ids[i:i + 10]
            body = [dict({"idType": "ID_ISIN" if len(c) == 12 else "ID_CUSIP", "idValue": c}, **({"exchCode": "US"} if us else {})) for c in chunk]
            try:
                res = json.loads(post(json.dumps(body)))
            except Exception as e:  # noqa: BLE001
                print(f"[ideas] openfigi: {e}", file=sys.stderr)
                break
            for c, r in zip(chunk, res):
                if r.get("error"):  # שגיאה זמנית (מגבלת קצב) — לא נשמר, ינוסה שוב בריצה הבאה
                    continue
                d = [x for x in (r.get("data") or []) if x.get("marketSector") == "Equity"]
                # בלי סינון בורסה: רק רישום בארה״ב, או רישום מקסיקני של מניה אמריקאית (הסימול האמריקאי + "*", למשל SYY*);
                # סימול של בורסה זרה (J4D בגרמניה) — לא
                d = [x for x in d if x.get("exchCode") == "US"] or [x for x in d if x.get("exchCode") == "MM" and str(x.get("ticker", "")).endswith("*")]
                t = re.sub(r"[^A-Z0-9-]", "", re.sub(r"[/ .]", "-", d[0]["ticker"].upper())) if d else None
                out[c] = t or None
            if i + 10 < len(ids):
                time.sleep(pause)
        return out

    todo = [c for c in cusips if c not in cache]
    got = ask(todo, True)
    # לא נמצא בבורסה האמריקאית (שינוי מבנה, למשל Sysco Holdings) — ניסיון שני בלי סינון בורסה
    retry = [c for c, t in got.items() if t is None]
    if retry:
        got.update({c: t for c, t in ask(retry, False).items() if t})
    cache.update(got)
    return cache


def refresh_universe(prev, get=http, post=None):
    """מתעדכן רק כשיש דוח N-PORT חדש לאחת הקרנות. כשל — נשאר היקום הקודם."""
    uni = dict(prev or {})
    uni.setdefault("funds", {})
    uni.setdefault("cusip", {})
    names = dict(uni.get("names") or {})
    changed = False
    for etf, cik in FUNDS.items():
        try:
            acc, d, url = latest_nport(cik, get)
            if not acc or (uni["funds"].get(etf) or {}).get("acc") == acc:
                continue
            rows = parse_nport(get(url))
            if len(rows) < (400 if etf == "SPY" else 90):  # דוח חלקי — לא מחליפים
                print(f"[ideas] {etf}: רק {len(rows)} החזקות — נשאר הקודם", file=sys.stderr)
                continue
            figi([c for _, c, _ in rows], uni["cusip"], post)
            tick = []
            for n, c, _ in rows:
                t = uni["cusip"].get(c)
                if t:
                    tick.append(t)
                    names[t] = n
            uni["funds"][etf] = {"acc": acc, "filed": d, "n": len(rows), "tickers": sorted(set(tick))}
            changed = True
        except Exception as e:  # noqa: BLE001
            print(f"[ideas] universe {etf}: {e}", file=sys.stderr)
    if changed:
        uni["names"] = names
        uni["generated"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes")
    uni["tickers"] = sorted({t for f in uni["funds"].values() for t in f.get("tickers", [])})
    return uni, changed


# ---------------------------------------------------------------- מחירים
def download(tickers):
    """{ticker: [(date, close)]} — סגירות יומיות של 14 חודשים (יאהו פייננס)."""
    import yfinance as yf
    out = {}
    for i in range(0, len(tickers), 200):
        chunk = tickers[i:i + 200]
        df = yf.download(chunk, period="14mo", interval="1d", auto_adjust=False, group_by="ticker",
                         threads=True, progress=False)
        for t in chunk:
            try:
                s = df[t]["Close"] if len(chunk) > 1 else df["Close"]
            except Exception:  # noqa: BLE001
                continue
            rows = [(idx.date(), float(v)) for idx, v in s.items() if v is not None and math.isfinite(float(v)) and float(v) > 0]
            if rows:
                out[t] = rows
    return out


def sma(c, n, end=None):
    end = len(c) if end is None else end
    if end < n:
        return None
    return sum(c[end - n:end]) / n


def template(rows):
    """תבנית המגמה של מינרביני — 7 התנאים שתלויים במניה עצמה (התנאי ה-8, עוצמה יחסית ≥ 70, נבדק מול כל היקום).
    None כשאין מספיק היסטוריה (פחות מ-260 סגירות)."""
    c = [x[1] for x in rows]
    if len(c) < 260:
        return None
    px = c[-1]
    s50, s150, s200 = sma(c, 50), sma(c, 150), sma(c, 200)
    s200_prev = sma(c, 200, len(c) - 22)  # לפני כחודש מסחר
    yr = c[-252:]
    hi, lo = max(yr), min(yr)
    chk = {
        "above_150_200": px > s150 and px > s200,
        "150_above_200": s150 > s200,
        "200_rising": s200 > s200_prev,
        "50_above_150_200": s50 > s150 and s50 > s200,
        "above_50": px > s50,
        "30pct_above_low": px >= 1.3 * lo,
        "near_high": px >= 0.75 * hi,
    }
    rs_raw = 0.4 * (px / c[-63]) + 0.2 * (px / c[-126]) + 0.2 * (px / c[-189]) + 0.2 * (px / c[-252])
    return {"px": round(px, 2), "date": rows[-1][0].isoformat(), "s50": round(s50, 2), "s150": round(s150, 2), "s200": round(s200, 2),
            "hi": round(hi, 2), "lo": round(lo, 2), "chk": chk, "rs_raw": rs_raw}


def rs_ranks(metrics):
    """דירוג עוצמה יחסית 1–99 (אחוזון בתוך היקום)."""
    items = sorted((m["rs_raw"], t) for t, m in metrics.items())
    n = len(items)
    return {t: (int(round(1 + 98 * i / (n - 1))) if n > 1 else 50) for i, (_, t) in enumerate(items)}


def passes(m, rs):
    return all(m["chk"].values()) and rs >= RS_MIN


# ---------------------------------------------------------------- בדיקת העסק (SEC)
def sec_check(t, cik, get=http):
    """צמיחת הכנסות ברבעון האחרון מול אותו רבעון אשתקד, שינוי במספר המניות בשנה (דילול), ורווח נקי ב-4 הרבעונים."""
    if not cik:
        return {}
    try:
        f = json.loads(get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json"))
    except Exception as e:  # noqa: BLE001
        print(f"[ideas] sec {t}: {e}", file=sys.stderr)
        return {}
    g = f.get("facts", {}).get("us-gaap", {})
    out = {}

    def quarters(tags):
        for tag in tags:
            u = (g.get(tag) or {}).get("units", {}).get("USD") or []
            q = {}
            for x in u:
                try:
                    a, b = dt.date.fromisoformat(x["start"]), dt.date.fromisoformat(x["end"])
                except (KeyError, ValueError):
                    continue
                if 80 <= (b - a).days <= 100 and x.get("form") in ("10-Q", "10-K", "10-Q/A", "10-K/A"):
                    q[b] = x["val"]
            if len(q) >= 5:
                return q
        return {}

    rev = quarters(["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "RevenuesNetOfInterestExpense", "SalesRevenueNet"])
    if rev:
        last = max(rev)
        prior = [d for d in rev if 350 <= (last - d).days <= 380]
        if prior and rev[prior[0]]:
            out["rev_q"] = last.isoformat()
            out["rev_yoy"] = round((rev[last] / rev[prior[0]] - 1) * 100, 1)
    ni = quarters(["NetIncomeLoss"])
    if len(ni) >= 4:
        last4 = sorted(ni)[-4:]
        if (last4[-1] - last4[0]).days <= 300:
            out["ni_ttm_pos"] = sum(ni[d] for d in last4) > 0
    # חוב (24.12, לפי ההגדרה "צמיחה בהכנסות, דילול מניות וחוב"): חוב לטווח ארוך — שינוי בשנה ויחס להון העצמי
    def inst(tags):
        for tag in tags:
            u = (g.get(tag) or {}).get("units", {}).get("USD") or []
            v = {}
            for x in u:
                if x.get("form") in ("10-Q", "10-K", "10-Q/A", "10-K/A") and x.get("end"):
                    try:
                        v[dt.date.fromisoformat(x["end"])] = x["val"]
                    except ValueError:
                        pass
            if v:
                return v
        return {}
    debt = inst(["LongTermDebt", "LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"])
    eq = inst(["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"])
    if debt:
        dl = max(debt)
        out["debt"] = debt[dl]
        old_d = [d for d in debt if 330 <= (dl - d).days <= 400]
        if old_d and debt[old_d[-1]]:
            out["debt_yoy"] = round((debt[dl] / debt[old_d[-1]] - 1) * 100, 1)
        if eq.get(dl) and eq[dl] > 0:
            out["de"] = round(debt[dl] / eq[dl], 2)
    sh = (f.get("facts", {}).get("dei", {}).get("EntityCommonStockSharesOutstanding") or {}).get("units", {}).get("shares") or []
    pts = sorted({dt.date.fromisoformat(x["end"]): x["val"] for x in sh if x.get("end")}.items())
    if len(pts) >= 2:
        d1, v1 = pts[-1]
        old = [p for p in pts if 330 <= (d1 - p[0]).days <= 400]
        if old and old[-1][1]:
            out["dil_yoy"] = round((v1 / old[-1][1] - 1) * 100, 1)
    return out


# ---------------------------------------------------------------- אותות
def dmy(d):
    return d.strftime("%d.%m.%Y")


def signals_13f(si, seen):
    out = []
    for f in (si or {}).get("funds", []):
        acc = f.get("acc")
        if not acc or acc in seen:
            continue
        for t, h in (f.get("holdings") or {}).items():
            if h.get("status") == "new":
                out.append((t, {"k": "13f", "who": f.get("he", ""), "person": f.get("who", ""), "d": f.get("filed", ""),
                                "txt": f"{f.get('he', '')} פתחה פוזיציה חדשה ({f.get('quarter', '')}) — דוח 13F", "src": "SEC EDGAR"}))
        seen.append(acc)
    return out


def signals_13f_full(full, seen, min_w=1.0, today=None, max_age=60, cap=15):
    """24.12: פוזיציות חדשות בכל התיק של הקרן (data/investors.json), לא רק במניות התיק — רק פוזיציה של 1% ומעלה מהתיק של הקרן
    ורק מניה עם סימול (כלומר ביקום S&P 500 / נאסד״ק 100). דוח שכבר נקרא — לא שוב."""
    out = []
    for f in (full or {}).get("funds", []):
        key = f"{f.get('cik')}|{f.get('period')}"
        if f.get("stale") or not f.get("port") or key in seen:
            continue
        try:
            if today and (today - dt.date.fromisoformat(f.get("filed") or "")).days > max_age:
                seen.append(key)  # דוח ישן — לא רעיון חדש
                continue
        except ValueError:
            pass
        for r in (f["port"].get("moves") or {}).get("new", []):
            if r.get("t") and (r.get("w") or 0) >= min_w:
                out.append((r["t"], {"k": "13f", "who": f.get("he", ""), "person": f.get("who", ""), "d": f.get("filed", ""),
                                     "txt": f"{f.get('he', '')} פתחה פוזיציה חדשה ({f.get('quarter', '')}) — {r['w']}% מהתיק שלה, דוח 13F", "src": "SEC EDGAR"}))
        seen.append(key)
    out.sort(key=lambda x: -float(re.search(r"([\d.]+)% מהתיק", x[1]["txt"]).group(1)))
    return out[:cap]


def signals_earnings(earn, today, seen, min_surprise=5.0):
    """הפתעה בדוחות: דוח ב-10 הימים האחרונים עם רווח למניה מעל הצפי ב-5% ומעלה וצמיחה בהכנסות (data/earnings.json)."""
    out = []
    for t, rows in ((earn or {}).get("tickers") or {}).items():
        r = rows[0] if isinstance(rows, list) and rows else None
        if not r or r.get("eps_surprise") is None or not r.get("rep_date"):
            continue
        try:
            d = dt.date.fromisoformat(r["rep_date"])
        except ValueError:
            continue
        key = f"{t}|{r['rep_date']}"
        if (today - d).days > 10 or d > today or key in seen or r["eps_surprise"] < min_surprise or (r.get("rev_yoy") or 0) <= 0:
            continue
        seen.append(key)
        out.append((t, {"k": "earnings", "who": "", "d": r["rep_date"], "src": "SEC EDGAR / יאהו פייננס",
                        "txt": f"דוח מעל הצפי: רווח למניה גבוה ב-{r['eps_surprise']}% מהצפי, הכנסות +{r['rev_yoy']}% מול אשתקד"}))
    return out


def merge_buys(ins, ub):
    """שורות קנייה ממניות התיק (data/insiders.json) + מכל היקום (data/insider_buys.json), בלי כפילות (מניה, אדם, יום)."""
    rows, seen = {}, set()
    for t, x in ((ins or {}).get("tickers") or {}).items():
        for r in x.get("rows") or []:
            if r.get("k") == "buy":
                rows.setdefault(t, []).append(r)
                seen.add((t, r.get("who"), r.get("d")))
    day = {}
    for b in (ub or {}).get("buys") or []:
        if (b["t"], b["who"], b["d"]) in seen:
            continue
        a = day.setdefault((b["t"], b["who"], b["d"]), {"d": b["d"], "who": b["who"], "role": b.get("role", ""), "k": "buy", "v": 0, "pl": []})
        a["v"] += b.get("v") or 0
        a["pl"].append(bool(b.get("plan")))
    for (t, _, _), a in day.items():
        rows.setdefault(t, []).append({**{k: a[k] for k in ("d", "who", "role", "k", "v")}, "plan": all(a["pl"])})
    return rows


def signals_insiders(ins, today, seen, ub=None):
    """קניות מנהלים/דירקטורים בשוק הפתוח (לא בתוכנית מראש) ב-30 הימים האחרונים, מצורפות לאדם אחד לכל מניה.
    בעלי 10% (קרנות) — לא: הם לא "מבפנים" במובן של מי שמכיר את העסק.
    24.12: גם מכל היקום (ub = data/insider_buys.json); 2+ אנשים באותה מניה — אות אחד של "קנייה בקבוצה"."""
    agg = {}
    for t, rows in merge_buys(ins, ub).items():
        for r in rows:
            if r.get("k") != "buy" or r.get("plan") or "10%" in str(r.get("role", "")):
                continue
            try:
                d = dt.date.fromisoformat(r["d"])
            except (KeyError, ValueError):
                continue
            if (today - d).days > 30 or d > today:
                continue
            a = agg.setdefault((t, r.get("who", "")), {"v": 0, "d": r["d"], "role": r.get("role", "")})
            a["v"] += r.get("v") or 0
            a["d"] = max(a["d"], r["d"])
    out, grp = [], {}
    for (t, who), a in agg.items():
        grp.setdefault(t, []).append((who, a))
    for t, ppl in grp.items():
        if len(ppl) < 2:
            continue
        v = sum(a["v"] for _, a in ppl)
        d = max(a["d"] for _, a in ppl)
        key = f"{t}|cluster|{d[:7]}"
        for who, _ in ppl:
            agg.pop((t, who))
        if v < INSIDER_MIN or key in seen:
            continue
        seen.append(key)
        ppl.sort(key=lambda z: -z[1]["v"])
        names = ", ".join(f"{w} ({a['role']})" for w, a in ppl[:3]) + (f" ועוד {len(ppl) - 3}" if len(ppl) > 3 else "")
        out.append((t, {"k": "insider", "who": ppl[0][0], "d": d, "src": "SEC Form 4", "cluster": len(ppl),
                        "txt": f"קנייה בקבוצה: {len(ppl)} מנהלים ודירקטורים קנו מניות בשוק הפתוח ב-{round(v / 1e6, 2)} מיליון $ ב-30 הימים האחרונים — {names}"}))
    for (t, who), a in agg.items():
        key = f"{t}|{who}|{a['d'][:7]}"
        if a["v"] < INSIDER_MIN or key in seen:
            continue
        seen.append(key)
        out.append((t, {"k": "insider", "who": who, "d": a["d"], "src": "SEC Form 4",
                        "txt": f"{who} ({a['role']}) קנה מניות בשוק הפתוח ב-{round(a['v'] / 1e6, 2)} מיליון $ ב-30 הימים האחרונים"}))
    return out


def signals_upgrades(res, today, seen):
    out = []
    for t, x in ((res or {}).get("tickers") or {}).items():
        for r in x.get("ud") or []:
            if len(r) < 5 or r[4] != "up":
                continue
            try:
                d = dt.datetime.strptime(r[0], "%d.%m.%Y").date()
            except ValueError:
                continue
            key = f"{t}|{r[0]}|{r[1]}"
            if (today - d).days > 7 or key in seen:
                continue
            seen.append(key)
            out.append((t, {"k": "upgrade", "who": r[1], "d": d.isoformat(), "src": "יאהו פייננס",
                            "txt": f"{r[1]} העלה את הדירוג" + (f" מ-{r[2]}" if r[2] else "") + f" ל-{r[3]}"}))  # [תאריך, בית, מ-, ל-, פעולה]
    return out


# ---------------------------------------------------------------- הרכבה
def breaks(m, sec):
    b = []
    if m:
        b.append(f"סגירה מתחת לממוצע 50 יום ({m['s50']}$) — סימן ראשון לשבירת המגמה")
        b.append(f"סגירה מתחת לממוצע 200 יום ({m['s200']}$) — המגמה הארוכה נשברת")
    if sec.get("rev_yoy") is not None and sec["rev_yoy"] < 0:
        b.append(f"ההכנסות ירדו {abs(sec['rev_yoy'])}% ברבעון האחרון מול אשתקד — המחיר רץ לפני העסק")
    if sec.get("dil_yoy") is not None and sec["dil_yoy"] > 5:
        b.append(f"מספר המניות גדל {sec['dil_yoy']}% בשנה — דילול")
    if sec.get("debt_yoy") is not None and sec["debt_yoy"] > 25:
        b.append(f"החוב לטווח ארוך גדל {sec['debt_yoy']}% בשנה")
    if sec.get("de") is not None and sec["de"] > 2:
        b.append(f"חוב לטווח ארוך גבוה: פי {sec['de']} מההון העצמי")
    if sec.get("ni_ttm_pos") is False:
        b.append("הפסד נקי ב-4 הרבעונים האחרונים")
    return b


# ---------------------------------------------------------------- שדרוג (24.12): מצב שוק, ציון שכנוע, תיק עם כללי יציאה, לוח תוצאות, "למה עכשיו"
def regime(bench, metrics):
    """מצב השוק (מינרביני: לא קונים מומנטום בשוק יורד): S&P 500 מול ממוצע 50 ו-200 יום, ורוחב השוק — כמה מהמניות מעל ממוצע 50 ו-200."""
    c = [x for _, x in bench]
    if len(c) < 200:
        return None
    px, s50, s200 = c[-1], sum(c[-50:]) / 50, sum(c[-200:]) / 200
    ms = [m for m in metrics.values() if m.get("s50") and m.get("s200")]
    b50 = round(sum(1 for m in ms if m["px"] > m["s50"]) / len(ms) * 100) if ms else None
    b200 = round(sum(1 for m in ms if m["px"] > m["s200"]) / len(ms) * 100) if ms else None
    if px < s200:
        st, note = "down", "S&P 500 מתחת לממוצע 200 יום — רעיונות מומנטום חדשים לא נכנסים"
    elif px < s50 or (b50 is not None and b50 < 40):
        st, note = "caution", "השוק מעל ממוצע 200 יום אבל נחלש (מתחת לממוצע 50 או שרוב המניות מתחת לממוצע 50) — עד 2 רעיונות מומנטום ביום"
    else:
        st, note = "up", "S&P 500 מעל ממוצע 50 ו-200 יום ורוב המניות במגמה — מצב תומך"
    return {"state": st, "note": note, "spx": round(px, 2), "s50": round(s50, 2), "s200": round(s200, 2), "breadth50": b50, "breadth200": b200}


def conviction(i):
    """ציון שכנוע 0–100: כמה סוגי אותות מצטרפים, עוצמה יחסית, האם עדיין במגמה, מה הדוחות ל-SEC מראים, והאם המניה מתוחה מעל ממוצע 50."""
    kinds = {x["k"] for x in i.get("triggers") or []}
    sc = min(len(kinds), 3) * 15
    rs_ = (i.get("now") or {}).get("rs") or i.get("rs")
    if rs_ is not None:
        sc += rs_ / 99 * 20
    if (i.get("now") or {}).get("pass"):
        sc += 10
    S = i.get("sec") or {}
    if S.get("rev_yoy") is not None:
        sc += 10 if S["rev_yoy"] >= 10 else 5 if S["rev_yoy"] > 0 else -5
    if S.get("dil_yoy") is not None and S["dil_yoy"] > 5:
        sc -= 10
    if S.get("debt_yoy") is not None and S["debt_yoy"] > 25:
        sc -= 5
    if S.get("ni_ttm_pos") is False:
        sc -= 10
    if S.get("ni_ttm_pos"):
        sc += 5
    if any(x.get("cluster") for x in i.get("triggers") or []):
        sc += 5  # כמה אנשים מבפנים קנו יחד — אות חזק יותר מקנייה בודדת
    if i.get("ext") is not None and i["ext"] > 25:
        sc -= 10
    return max(0, min(100, round(sc + 10)))


def exit_rule(rows, entry_d, n=50):
    """היציאה הראשונה: סגירה מתחת לממוצע 50 יום אחרי הכניסה. מחזיר (תאריך, מחיר) או None."""
    closes = [c for _, c in rows]
    for k, (d, c) in enumerate(rows):
        if d <= entry_d or k < n:
            continue
        if c < sum(closes[k - n + 1:k + 1]) / n:
            return d, c
    return None


HORIZONS = (("m1", 21), ("m3", 63), ("m12", 252))


def scoreboard(ideas, prices, bench):
    """לכל סוג אות: כמה רעיונות, תשואה ממוצעת מול S&P 500 ואחוז שעקפו — עד היום, ואחרי חודש / 3 חודשים / שנה (כשהגיע הזמן)."""
    bmap = dict(bench)
    out = {}
    for i in ideas:
        e = i.get("entry")
        if not e:
            continue
        rows = prices.get(i["t"]) or []
        d0 = dt.date.fromisoformat(e["d"])
        after = [(d, c) for d, c in rows if d > d0]
        for k in {x["k"] for x in i.get("triggers") or []} | {"all"}:
            o = out.setdefault(k, {h: {"n": 0, "ret": 0.0, "spx": 0.0, "beat": 0} for h, _ in HORIZONS + (("now", 0),)})
            if i.get("last"):
                b = o["now"]; b["n"] += 1; b["ret"] += i["last"]["ret"]; b["spx"] += i["last"]["spx_ret"]; b["beat"] += i["last"]["ret"] > i["last"]["spx_ret"]
            for h, n in HORIZONS:
                if len(after) >= n and bmap.get(after[n - 1][0]):
                    r = (after[n - 1][1] / e["px"] - 1) * 100
                    sr = (bmap[after[n - 1][0]] / e["spx"] - 1) * 100
                    b = o[h]; b["n"] += 1; b["ret"] += r; b["spx"] += sr; b["beat"] += r > sr
    for o in out.values():
        for b in o.values():
            if b["n"]:
                b["ret"] = round(b["ret"] / b["n"], 2); b["spx"] = round(b["spx"] / b["n"], 2); b["beat"] = round(b["beat"] / b["n"] * 100)
    return out


def why_now(ideas, log, max_n=10):
    """'למה עכשיו': שני משפטים בעברית לכל רעיון חדש, מהעובדות של הרעיון בלבד (Haiku). מספר שאינו בעובדות — המשפט נמחק."""
    import os
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    todo = [i for i in ideas if not i.get("why")][:max_n]
    if not key or not todo:
        return 0
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        from auto_brief import ask, parse_json, unknown_numbers
        import salvage
    except Exception as e:  # noqa: BLE001
        log["errors"].append(f"why: {e}")
        return 0
    facts = [{"i": k, "t": i["t"], "name": i.get("name"), "signals": [x["txt"] for x in i["triggers"]], "rs": i.get("rs"), "levels": i.get("lv"),
              "sec": i.get("sec"), "risks": i.get("breaks")} for k, i in enumerate(todo)]
    prompt = ("לכל רעיון השקעה כתוב 'why': שני משפטים בעברית פשוטה — למה הרעיון עלה עכשיו ומה הנקודה החשובה לבדוק. "
              "רק מהעובדות שקיבלת: כל מספר חייב להופיע בהן. בלי המלצה ('כדאי לקנות'), בלי תחזית מחיר, בלי הערות על הנתונים.\n"
              "החזר JSON בלבד: רשימה של {'i', 'why'} (במירכאות כפולות, JSON תקין).\n\n" + json.dumps(facts, ensure_ascii=False))
    try:
        res = ask({"model": os.environ.get("BRIEF_MODEL") or "claude-haiku-5-5", "max_tokens": 2500, "messages": [{"role": "user", "content": prompt}]}, key)
        out = parse_json("".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"))
    except Exception as e:  # noqa: BLE001
        log["errors"].append(f"why: {str(e)[:150]}")
        return 0
    n = 0
    for o in out if isinstance(out, list) else []:
        try:
            i = todo[int(o.get("i"))]
        except (TypeError, ValueError, IndexError):
            continue
        w = str(o.get("why") or "").strip()[:420]
        src = json.dumps(facts[int(o["i"])], ensure_ascii=False)
        if w and unknown_numbers(w, src):
            w, _ = salvage.drop_bad_sentences(w, src)
        if w and re.search(r"[\u0590-\u05FF]", w) and not unknown_numbers(w, src):
            i["why"] = w
            n += 1
    return n


def price_after(rows, day):
    """הסגירה הראשונה אחרי היום (תאריך, מחיר)."""
    for d, c in rows:
        if d > day:
            return d, c
    return None


def run(now=None, get=http, post=None, prices=None, cikmap=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.date()
    state = load(OUT, {"ideas": [], "seen": {"13f": [], "insider": [], "upgrade": []}, "prev_pass": []})
    state.setdefault("seen", {}).setdefault("13f", [])
    state["seen"].setdefault("insider", [])
    state["seen"].setdefault("upgrade", [])
    meta = load(ROOT / "content/site/meta.json")
    port = set(meta.get("portfolio", []))
    uni, _ = refresh_universe(load(UNI), get, post)
    if uni.get("tickers"):
        UNI.write_text(json.dumps(uni, ensure_ascii=False, indent=0), encoding="utf-8")
    universe = sorted(set(uni.get("tickers") or []) | port | {i["t"] for i in state["ideas"]})
    log = {"universe": len(universe), "errors": []}

    # אותות מהנתונים שכבר נאספו
    state["seen"].setdefault("13f_full", [])
    state["seen"].setdefault("earnings", [])
    sig = signals_13f(load(ROOT / "data/superinvestors.json"), state["seen"]["13f"])
    sig += signals_13f_full(load(ROOT / "data/investors.json"), state["seen"]["13f_full"], today=today)
    sig += signals_earnings(load(ROOT / "data/earnings.json"), today, state["seen"]["earnings"])
    sig += signals_insiders(load(ROOT / "data/insiders.json"), today, state["seen"]["insider"], load(ROOT / "data/insider_buys.json"))
    sig += signals_upgrades(load(ROOT / "data/research.json"), today, state["seen"]["upgrade"])
    uniq, sig0 = set(), sig
    sig = []
    for t, x in sig0:  # אותו משקיע על אותה מניה משני המקורות (מניות התיק + התיק המלא) — פעם אחת
        if (t, x["k"], x.get("who")) not in uniq:
            uniq.add((t, x["k"], x.get("who")))
            sig.append((t, x))
    universe = sorted(set(universe) | {t for t, _ in sig})

    if prices is None:
        try:
            prices = download(universe + [BENCH])
        except Exception as e:  # noqa: BLE001
            log["errors"].append(f"מחירים: {e}")
            prices = {}
    bench = prices.get(BENCH) or []
    metrics = {t: m for t in universe if (m := template(prices.get(t) or []))}
    rs = rs_ranks(metrics) if metrics else {}
    passing = {t for t, m in metrics.items() if passes(m, rs[t])}
    log.update(scanned=len(metrics), passing=len(passing))
    last_close = max((dt.date.fromisoformat(m["date"]) for m in metrics.values()), default=None)

    first = not state.get("prev_pass")  # ריצה ראשונה: עד 10 מהחזקים ביותר, לא מאות
    # מניה שנכנסה עכשיו ליקום (לא נסרקה בריצה הקודמת) — לא "עברה לראשונה": היא רק נבדקה לראשונה. נכנסת לבסיס בלי רעיון.
    fresh = set(metrics) - set(state.get("scanned") or []) if state.get("scanned") else set()
    reg = regime(bench, metrics)
    if reg:
        state["regime"] = reg
    cap = 0 if reg and reg["state"] == "down" else 2 if reg and reg["state"] == "caution" else MAX_NEW_MOMENTUM
    new_mom = sorted(passing - set(state.get("prev_pass") or []) - fresh, key=lambda t: -rs[t])[: (min(10, cap * 2) if first else cap)]
    log["regime"] = reg["state"] if reg else None
    if metrics:  # בלי מחירים לא מאבדים את המצב הקודם
        state["prev_pass"] = sorted(passing)
        state["scanned"] = sorted(set(metrics) | set(state.get("scanned") or []))
    for t in new_mom:
        m = metrics[t]
        sig.append((t, {"k": "momentum", "who": "תבנית המגמה (מינרביני)", "d": m["date"], "src": "יאהו פייננס",
                        "txt": f"עברה לראשונה את כל 8 תנאי תבנית המגמה; עוצמה יחסית {rs[t]}"}))

    by_t = {i["t"]: i for i in state["ideas"]}
    cik = cikmap
    titles = {}
    names = dict(uni.get("names") or {})
    for f in (load(ROOT / "data/superinvestors.json").get("funds") or []):
        for t, h in (f.get("holdings") or {}).items():
            if h.get("name"):
                names.setdefault(t, h["name"])
    added = 0
    for t, s in sig:
        if t in by_t:
            if not any(x.get("k") == s["k"] and x.get("d") == s["d"] for x in by_t[t]["triggers"]):
                by_t[t]["triggers"].append(s)
            continue
        if cik is None:
            try:
                rows_ = json.loads(get("https://www.sec.gov/files/company_tickers.json")).values()
                cik = {v["ticker"].upper().replace(".", "-"): int(v["cik_str"]) for v in rows_}
                titles = {v["ticker"].upper().replace(".", "-"): v.get("title", "") for v in rows_}
            except Exception as e:  # noqa: BLE001
                log["errors"].append(f"SEC tickers: {e}")
                cik, titles = {}, {}
        m = metrics.get(t)
        sec = sec_check(t, cik.get(t), get)
        idea = {"t": t, "name": names.get(t) or titles.get(t) or t, "date": (last_close or today).isoformat(), "added": now.isoformat(timespec="minutes"),
                "in_port": t in port, "triggers": [s], "rs": rs.get(t), "chk": (m or {}).get("chk"),
                "lv": {k: (m or {}).get(k) for k in ("px", "s50", "s150", "s200", "hi", "lo")} if m else None,
                "sec": sec, "breaks": breaks(m, sec), "entry": None, "last": None}
        state["ideas"].append(idea)
        by_t[t] = idea
        added += 1

    # השלמה: רעיון שנוצר כשהשם או בדיקת ה-SEC לא היו זמינים (כשל זמני) — מושלם בריצה הבאה
    gaps = [i for i in state["ideas"] if i.get("name") in (None, "", i["t"]) or not i.get("sec")]
    if gaps:
        if cik is None or not titles:
            try:
                rows_ = json.loads(get("https://www.sec.gov/files/company_tickers.json")).values()
                cik = cik or {v["ticker"].upper().replace(".", "-"): int(v["cik_str"]) for v in rows_}
                titles = {v["ticker"].upper().replace(".", "-"): v.get("title", "") for v in rows_}
            except Exception as e:  # noqa: BLE001
                log["errors"].append(f"SEC tickers: {e}")
        for i in gaps[:30]:
            if i.get("name") in (None, "", i["t"]):
                i["name"] = names.get(i["t"]) or titles.get(i["t"]) or i["t"]
            if not i.get("sec") and (cik or {}).get(i["t"]):
                i["sec"] = sec_check(i["t"], cik[i["t"]], get)
                i["breaks"] = breaks(metrics.get(i["t"]) if not i.get("lv") else dict(i["lv"]), i["sec"]) if (metrics.get(i["t"]) or i.get("lv")) else breaks(None, i["sec"])

    # תיק הנייר: כניסה בסגירה הראשונה אחרי היום שבו הרעיון הופיע; S&P 500 באותו יום
    for i in state["ideas"]:
        rows = prices.get(i["t"]) or []
        if not i.get("entry") and rows and bench:
            day = dt.date.fromisoformat(i["date"])
            e, b = price_after(rows, day), price_after(bench, day)
            if e and b and e[0] == b[0]:
                i["entry"] = {"d": e[0].isoformat(), "px": round(e[1], 4), "spx": round(b[1], 4)}
        if i.get("entry") and rows and bench:
            i["last"] = {"d": rows[-1][0].isoformat(), "px": round(rows[-1][1], 4), "spx": round(bench[-1][1], 4),
                         "ret": round((rows[-1][1] / i["entry"]["px"] - 1) * 100, 2),
                         "spx_ret": round((bench[-1][1] / i["entry"]["spx"] - 1) * 100, 2)}
        m = metrics.get(i["t"])
        if m:
            i["now"] = {"rs": rs.get(i["t"]), "pass": i["t"] in passing}
        # מתיחה מעל ממוצע 50 יום (לא נכנסים בשיא), יציאה לפי כלל, ציון שכנוע
        if m and m.get("s50"):
            i["ext"] = round((m["px"] / m["s50"] - 1) * 100, 1)
        if i.get("entry") and rows and not i.get("exit"):
            ex = exit_rule(rows, dt.date.fromisoformat(i["entry"]["d"]))
            b = dict(bench).get(ex[0]) if ex else None
            if ex and b:
                i["exit"] = {"d": ex[0].isoformat(), "px": round(ex[1], 4), "spx": round(b, 4), "ret": round((ex[1] / i["entry"]["px"] - 1) * 100, 2),
                             "spx_ret": round((b / i["entry"]["spx"] - 1) * 100, 2), "why": "סגירה מתחת לממוצע 50 יום"}
        i["score"] = conviction(i)
    live = [i for i in state["ideas"] if i.get("last")]
    if live:  # תיק שני: אותם רעיונות, אבל יוצאים בסגירה הראשונה מתחת לממוצע 50 יום (וה-S&P "יוצא" באותו יום)
        val = sum(100 * (1 + (i["exit"] if i.get("exit") else i["last"])["ret"] / 100) for i in live)
        spx = sum(100 * (1 + (i["exit"] if i.get("exit") else i["last"])["spx_ret"] / 100) for i in live)
        state["book_exit"] = {"n": len(live), "closed": sum(1 for i in live if i.get("exit")), "value": round(val, 2), "spx_value": round(spx, 2),
                              "ret": round((val / (100 * len(live)) - 1) * 100, 2), "spx_ret": round((spx / (100 * len(live)) - 1) * 100, 2)}
    state["scoreboard"] = scoreboard(state["ideas"], prices, bench)
    log["why"] = why_now(state["ideas"], log)
    if live:
        inv = 100 * len(live)
        val = sum(100 * (1 + i["last"]["ret"] / 100) for i in live)
        spx = sum(100 * (1 + i["last"]["spx_ret"] / 100) for i in live)
        state["book"] = {"n": len(live), "invested": inv, "value": round(val, 2), "spx_value": round(spx, 2),
                         "ret": round((val / inv - 1) * 100, 2), "spx_ret": round((spx / inv - 1) * 100, 2),
                         "beat": sum(1 for i in live if i["last"]["ret"] > i["last"]["spx_ret"]),
                         "since": min(i["entry"]["d"] for i in live), "asof": max(i["last"]["d"] for i in live)}
    state["generated"] = now.isoformat(timespec="minutes")
    state["src"] = "SEC EDGAR (N-PORT, 13F, Form 4, XBRL), OpenFIGI, יאהו פייננס"
    log["added"] = added
    state["log"] = log
    OUT.write_text(json.dumps(state, ensure_ascii=False, indent=0), encoding="utf-8")
    print(json.dumps(log, ensure_ascii=False))
    return state


if __name__ == "__main__":
    run()
