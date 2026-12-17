#!/usr/bin/env python3
"""החוב של כל חברות התיק -> data/debt.json (בלי טוקנים ובלי מודל; טקסט עברי מתבניות דטרמיניסטיות).

מקור ראשי: SEC XBRL companyfacts (דוחות 10-K/10-Q). חברות זרות או בלי XBRL: יאהו פייננס (כיסוי חלקי).
- כל מספר נשמר עם תאריך התקופה שלו: [ערך, "YYYY-MM-DD"].
- companyfacts אינו כולל ממדים, ולכן פירוט לפי סדרה נשמר רק כשהחברה דיווחה אותו כמושג נפרד; לא ממציאים פירוט.
- כשל בחברה לא מפיל את הריצה: הערך התקין האחרון נשמר.
- אין מקור מותר למחירי/תשואות אג"ח — לא נאסף.
"""
import argparse
import datetime as dt
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import collect_research as cr  # noqa: E402
import jsonsafe  # noqa: E402

ROOT = cr.ROOT
FORMS = {"10-K", "10-Q", "10-K/A", "10-Q/A", "20-F", "40-F", "20-F/A", "40-F/A"}
MAT_KEYS = [("y1", "LongTermDebtMaturitiesRepaymentsOfPrincipalInNextTwelveMonths"),
            ("y2", "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearTwo"),
            ("y3", "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearThree"),
            ("y4", "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearFour"),
            ("y5", "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearFive"),
            ("after", "LongTermDebtMaturitiesRepaymentsOfPrincipalAfterYearFive")]
# רכיבי הרכב החוב כפי שדווחו (מושג נפרד לכל רכיב). מפתח: (שם, מושגים)
COMP = [("notes", ("SeniorNotes", "NotesPayable", "UnsecuredDebt", "LongTermNotesPayable")),
        ("convertible", ("ConvertibleNotesPayable", "ConvertibleDebtNoncurrent", "ConvertibleDebt")),
        ("secured", ("SecuredDebt", "SecuredLongTermDebt")),
        ("term_loan", ("LongTermLoansPayable", "TermLoan", "NotesPayableToBankNoncurrent", "LongTermLoansFromBank")),
        ("revolver", ("LineOfCredit", "LongTermLineOfCredit", "LineOfCreditFacilityAmountOutstanding")),
        ("cp", ("CommercialPaper",)),
        ("fin_lease", ("FinanceLeaseLiability",))]
INTEREST = ("InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt", "InterestAndDebtExpense")
# DebtSecuritiesCurrent: NVDA מדווחת כך 24.4 מיליארד $ ניירות ערך סחירים (בלעדיהם "חוב נטו 3.3" במקום מזומן נטו ~21, 16.12)
STI = ("ShortTermInvestments", "MarketableSecuritiesCurrent", "AvailableForSaleSecuritiesDebtSecuritiesCurrent", "DebtSecuritiesCurrent")
DA = ("DepreciationDepletionAndAmortization", "DepreciationAndAmortization", "DepreciationAmortizationAndAccretionNet")


def _d(s):
    return dt.date.fromisoformat(s)


def facts_of(cf, concept, unit="USD"):
    for ns in ("us-gaap", "ifrs-full"):
        e = (cf.get("facts", {}).get(ns, {}).get(concept) or {}).get("units", {}).get(unit)
        if e:
            return [x for x in e if x.get("form") in FORMS]
    return []


def _pick(per_concept):
    """מועמד לכל מושג -> הנבחר: סוף התקופה המאוחר ביותר; שוויון — המושג המוקדם ברשימה."""
    best = None
    for c in per_concept:
        if c and (best is None or c[2] > best[2]):
            best = c
    return [best[0], best[2]] if best else None


def latest_instant(cf, concepts, only_end=None, unit="USD"):
    """[ערך, תאריך] האחרון של מושג מצב (מאזן): בין כל המושגים נבחר הסוף המאוחר ביותר (שוויון — הדוח שהוגש אחרון).
    only_end: דורש תאריך זהה (המושג הראשון שיש לו אותו)."""
    out = []
    for c in concepts:
        best = None
        for x in facts_of(cf, c, unit):
            if "start" in x or x.get("val") is None or (only_end and x["end"] != only_end):
                continue
            k = (x["end"], x.get("filed", ""))
            if best is None or k > best[0]:
                best = (k, float(x["val"]), x["end"])
        if best:
            out.append((best[1], best[0][1], best[2]))
            if only_end:
                break
    return _pick(out)


def latest_annual(cf, concepts, end=None, unit="USD"):
    """ערך שנתי (350-380 יום) עם סוף התקופה המאוחר ביותר מבין כל המושגים. end: תאריך סיום מבוקש."""
    out = []
    for c in concepts:
        best = None
        for x in facts_of(cf, c, unit):
            if "start" not in x or x.get("val") is None:
                continue
            try:
                n = (_d(x["end"]) - _d(x["start"])).days
            except ValueError:
                continue
            if not 350 <= n <= 380 or (end and x["end"] != end):
                continue
            k = (x["end"], x.get("filed", ""))
            if best is None or k > best[0]:
                best = (k, float(x["val"]), x["end"])
        if best:
            out.append((best[1], best[0][1], best[2]))
    return _pick(out)


NO_DEBT_USD = 5e6      # מתחת לזה — "ללא חוב פיננסי"
MAX_RATE_PCT = 20      # ריבית אפקטיבית/ממוצעת מעל זה — כנראה שגיאת נתון, לא מוצגת
UNVERIFIED_YF = {"ANT"}  # נתון יאהו שלא אומת מול דוחות החברה (חוב ומזומן כמעט זהים וגדולים) — מוסתר
MONEY = ("lt_total", "noncurrent", "current", "cash", "sti", "interest", "ebit", "da")
MAX_AGE_DAYS = 548   # 18 חודשים: מבוגר מזה — לא מוצג
MAX_GAP_DAYS = 120   # רכיבי מאזן חייבים להיות מאותה תקופה (עד ~רבעון)
ANNUAL_BACK = 550    # נתון שנתי (ריבית/EBIT) לא ישן ביותר משנה וחצי מהמאזן


def _gap(a, b):
    return abs((_d(a) - _d(b)).days)


def extract_sec(cf, today=None):
    """companyfacts -> dict פיננסי עם [ערך, תאריך] לכל מספר; None אם אין חוב עדכני (ואז יאהו/אין)."""
    today = today or dt.date.today()
    r = {}
    comb = latest_instant(cf, ("DebtLongtermAndShorttermCombinedAmount",))
    tot = latest_instant(cf, ("LongTermDebt",))
    lease_in = latest_instant(cf, ("LongTermDebtAndCapitalLeaseObligations",))  # כולל חכירות מימוניות, ללא החלות שוטפות
    nonc = latest_instant(cf, ("LongTermDebtNoncurrent",))
    ends = [x[1] for x in (comb, tot, nonc, lease_in) if x]
    base = max(ends) if ends else None
    if not base:
        return None
    cash0 = latest_instant(cf, ("CashAndCashEquivalentsAtCarryingValue", "Cash"))
    anchor = max(base, cash0[1]) if cash0 else base
    if _gap(anchor, base) > MAX_GAP_DAYS or (today - _d(anchor)).days > MAX_AGE_DAYS:
        return None  # תג החוב ישן מהמאזן העדכני (החברה עברה לתג אחר) או שהתקופה ישנה מ-18 חודשים
    # כל "מועמד" חייב להיות בדיוק בתאריך הבסיס; ברירת המחדל כאן היא האחרון בתאריך
    comb, tot, nonc, lease_in = [x if x and x[1] == base else None for x in (comb, tot, nonc, lease_in)]
    cur = latest_instant(cf, ("LongTermDebtCurrent",), base)
    formula, includes_lease = [], False
    if comb and comb[1] == base:
        t0, includes_lease = comb[0], False
        formula.append("חוב משולב (ארוך וקצר) כפי שדווח")
    elif tot and tot[1] == base:
        t0 = tot[0]  # כולל החלות שוטפות — לא מוסיפים DebtCurrent
        formula.append("חוב ארוך טווח כולל חלות שוטפות")
    else:
        src = nonc if nonc and nonc[1] == base else lease_in
        cur = cur or latest_instant(cf, ("DebtCurrent",), base)
        t0 = src[0] + (cur[0] if cur else 0)
        includes_lease = src is lease_in
        formula.append("חוב ארוך טווח" + (" וחכירות מימוניות" if includes_lease else "") + (" + חלות שוטפת" if cur else ""))
    r["lt_total"] = [t0, base]
    total = t0
    if not (comb and comb[1] == base):
        stb = latest_instant(cf, ("ShortTermBorrowings",), base)
        cp = latest_instant(cf, ("CommercialPaper",), base)
        if stb:
            total += stb[0]
            formula.append("הלוואות לזמן קצר")
        elif cp:
            total += cp[0]
            formula.append("ניירות מסחריים (דווחו בנפרד)")
        if stb:
            r["stb"] = stb
    if cur:
        r["current"] = cur
    if nonc and nonc[1] == base:
        r["noncurrent"] = nonc
    if cur:
        r["current"] = cur
    for name, cons in COMP:
        v = latest_instant(cf, cons, base)
        if v:
            r[name] = v
    for key, cons in (("op_lease", ("OperatingLeaseLiability",)), ("cash", ("CashAndCashEquivalentsAtCarryingValue", "Cash")),
                      ("sti", STI)):
        v = latest_instant(cf, cons, base) or (latest_instant(cf, cons) if key != "op_lease" else None)
        if v and _gap(v[1], base) > MAX_GAP_DAYS:
            v = None
        if v:
            r[key] = v
    if "fin_lease" not in r:
        fl = latest_instant(cf, ("FinanceLeaseLiabilityNoncurrent",), base)
        if fl:
            fc = latest_instant(cf, ("FinanceLeaseLiabilityCurrent",), base)
            r["fin_lease"] = [fl[0] + (fc[0] if fc else 0), base]
    if r.get("fin_lease") and not includes_lease and not (comb and comb[1] == base):
        total += r["fin_lease"][0]
        formula.append("חכירות מימוניות")
    r["total_debt"] = [total, base]
    r["formula"] = " + ".join(formula)
    if "op_lease" not in r:
        ol = latest_instant(cf, ("OperatingLeaseLiabilityNoncurrent",), base)
        if ol:
            oc = latest_instant(cf, ("OperatingLeaseLiabilityCurrent",), base)
            r["op_lease"] = [ol[0] + (oc[0] if oc else 0), base]
    def recent(v):  # נתון שנתי: לא ישן ביותר מ-ANNUAL_BACK ימים לפני המאזן
        return v if v and (_d(anchor) - _d(v[1])).days <= ANNUAL_BACK else None
    intr = recent(latest_annual(cf, INTEREST))
    if intr:
        r["interest"] = [abs(intr[0]), intr[1]]
    ebit = (latest_annual(cf, ("OperatingIncomeLoss",), intr[1]) if intr else None) or recent(latest_annual(cf, ("OperatingIncomeLoss",)))
    if ebit:
        r["ebit"] = ebit
        da = latest_annual(cf, DA, ebit[1])
        if da:
            r["da"] = da
    if "interest" in r and "ebit" in r and r["ebit"][1] != r["interest"][1]:
        r.pop("interest")  # ריבית ו-EBIT חייבים לבוא מאותה שנה, אחרת הכיסוי שגוי
    for key, cons in (("avg_rate", ("DebtWeightedAverageInterestRate",)),
                      ("stated_rate", ("DebtInstrumentInterestRateStatedPercentage",))):
        v = latest_instant(cf, cons, unit="pure")
        if v and _gap(v[1], base) <= 400:
            r[key] = v
    m = latest_instant(cf, (MAT_KEYS[0][1],))
    if m and _gap(m[1], base) <= MAX_GAP_DAYS:
        mat = {}
        for k, c in MAT_KEYS:
            v = latest_instant(cf, (c,), m[1])
            if v:
                mat[k] = v[0]
        if len(mat) >= 4:
            r["mat"] = mat
            r["mat_date"] = m[1]
    return r


def yf_fetch(symbol):
    """גיבוי לחברות זרות/בלי XBRL: שדות מאזן ורווח והפסד מיאהו פייננס. מחזיר dict או None."""
    import yfinance as yf
    t = yf.Ticker(symbol)
    info = t.info or {}
    r = {"cur": info.get("financialCurrency") or "USD"}
    asof = None
    try:
        bs = t.quarterly_balance_sheet
        if bs is None or bs.empty:
            bs = t.balance_sheet
        asof = bs.columns[0].date().isoformat()

        def row(*names):
            for n in names:
                if n in bs.index and bs.loc[n].iloc[0] == bs.loc[n].iloc[0]:
                    return float(bs.loc[n].iloc[0])
            return None
        tot, lt = row("Total Debt") or info.get("totalDebt"), row("Long Term Debt")
        cash = row("Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents") or info.get("totalCash")
    except Exception:  # noqa: BLE001
        tot, lt, cash = info.get("totalDebt"), None, info.get("totalCash")
    asof = asof or dt.date.today().isoformat()
    if tot is not None:
        r["lt_total"] = [float(tot), asof]
    if lt is not None:
        r["noncurrent"] = [float(lt), asof]
    if cash is not None:
        r["cash"] = [float(cash), asof]
    try:
        inc = t.income_stmt
        e = inc.columns[0].date().isoformat()
        for k, names in (("interest", ("Interest Expense",)), ("ebit", ("EBIT", "Operating Income")), ("da", ("Reconciled Depreciation",))):
            for n in names:
                if n in inc.index and inc.loc[n].iloc[0] == inc.loc[n].iloc[0]:
                    r[k] = [abs(float(inc.loc[n].iloc[0])), e] if k == "interest" else [float(inc.loc[n].iloc[0]), e]
                    break
    except Exception:  # noqa: BLE001
        pass
    return r if "lt_total" in r else None


# ---------- חישובים ותבניות עברית ----------

def money(v, cur="USD"):
    sym = " $" if cur == "USD" else " " + cur
    a = abs(v)
    if a >= 1e9:
        s = f"{a / 1e9:.1f} מיליארד"
    elif a >= 1e6:
        s = f"{a / 1e6:.0f} מיליון"
    else:
        s = f"{a:,.0f}"
    return ("-" if v < 0 else "") + s + sym


def hd(iso):
    try:
        d = _d(iso)
        return f"{d.day:02d}.{d.month:02d}.{d.year}"
    except Exception:  # noqa: BLE001
        return iso or ""


def val(r, k):
    return r[k][0] if r.get(k) else None


def derive(r):
    """מספרים נגזרים: חוב כולל, נטו, EBITDA, כיסוי, ריבית אפקטיבית."""
    d = {}
    lt = val(r, "lt_total")
    if lt is None:
        return d
    total = val(r, "total_debt")
    if total is None:  # מקור יאהו: סך החוב כפי שדווח
        total = lt
        r["formula"] = "סך החוב כפי שדווח"
    d["total"] = total
    liq = (val(r, "cash") or 0) + (val(r, "sti") or 0)
    if r.get("cash") or r.get("sti"):
        d["liquid"] = liq
        d["net"] = total - liq
    ebit, intr = val(r, "ebit"), val(r, "interest")
    if total < NO_DEBT_USD:
        d["no_debt"] = True  # ללא חוב מהותי: אין משמעות לריבית ולכיסוי
        intr = None
    if ebit is not None and ebit <= 0:
        d["neg_ebit"] = True  # רווח תפעולי שלילי: לא מציגים מספר כיסוי
    elif ebit is not None and intr:
        d["cover"] = round(ebit / intr, 1)
    if intr is not None and total:
        er = intr / total * 100
        if er <= MAX_RATE_PCT:
            d["eff_rate"] = round(er, 1)
    if ebit is not None and val(r, "da") is not None:
        d["ebitda"] = ebit + val(r, "da")
    if d.get("net") is not None and d.get("ebitda") and d["ebitda"] > 0:
        d["net_ebitda"] = round(d["net"] / d["ebitda"], 1)
    return d


NAMES = {"notes": "אג״ח וניירות חוב לא מובטחים", "convertible": "אג״ח להמרה", "secured": "חוב מובטח",
         "term_loan": "הלוואות לזמן ארוך מבנקים", "revolver": "מסגרת אשראי מתחדשת שנוצלה",
         "cp": "ניירות מסחריים", "stb": "הלוואות לזמן קצר", "fin_lease": "חכירות מימוניות"}


def build_he(r, d, cur, cov):
    """מילים בעברית מהמספרים בלבד. מחזיר dict של פסקאות; אין טענה שלא נשענת על מספר שדווח."""
    he = {}
    if "total" not in d:
        return he
    asof = hd(r["lt_total"][1])
    if d.get("no_debt"):
        he["comp"] = f"לחברה אין חוב פיננסי מהותי (נכון ל-{asof})."
        if "net" in d and d["net"] < 0:
            he["net"] = f"המזומן וההשקעות לזמן קצר מסתכמים ב-{money(d['liquid'], cur)}."
        return he
    parts = [f"{NAMES[k]}: {money(r[k][0], cur)}" for k, _ in COMP + [("stb", 0)] if k in r]
    s = f"סך החוב הפיננסי הוא {money(d['total'], cur)} (נכון ל-{asof})"
    s += ", ובהם " + "; ".join(parts) + "." if parts else "."
    if cov == "partial" and not parts:
        s += " פירוט הרכב החוב לפי סדרות מופיע בביאור החוב בדוח השנתי של החברה."
    if r.get("op_lease"):
        s += f" בנוסף, התחייבויות חכירה תפעוליות בסך {money(r['op_lease'][0], cur)} אינן נכללות בסכום החוב."
    he["comp"] = s
    if r.get("formula"):
        he["formula"] = "חוב כולל = " + r["formula"]
    if "net" in d:
        c = r.get("cash"), r.get("sti")
        what = "מזומן" + (" והשקעות לזמן קצר" if r.get("sti") else "")
        he["net"] = (f"בניכוי {what} בסך {money(d['liquid'], cur)} " + (f"(נכון ל-{hd((c[0] or c[1])[1])}) " if (c[0] or c[1]) else "") +
                     (f"החוב נטו הוא {money(d['net'], cur)}." if d["net"] >= 0 else f"לחברה מזומן נטו בסך {money(-d['net'], cur)}."))
    if r.get("interest"):
        i = f"הוצאות הריבית השנתיות הן {money(r['interest'][0], cur)} (שנה שהסתיימה ב-{hd(r['interest'][1])})."
        ar = r.get("avg_rate") and r["avg_rate"][0] * (100 if r["avg_rate"][0] < 1 else 1)
        if ar and ar <= MAX_RATE_PCT:
            i += f" הריבית הממוצעת המשוקללת שדווחה: {r['avg_rate'][0] * (100 if r['avg_rate'][0] < 1 else 1):.2f}% ({hd(r['avg_rate'][1])})."
        elif "eff_rate" in d:
            i += f" ריבית אפקטיבית משוערת (הוצאות ריבית חלקי חוב): {d['eff_rate']}%."
        if r.get("stated_rate"):
            i += f" ריבית נקובה שדווחה: {r['stated_rate'][0] * (100 if r['stated_rate'][0] < 1 else 1):.2f}%."
        if d.get("neg_ebit"):
            i += " הרווח התפעולי שלילי, ולכן אין כיסוי ריבית."
        elif "cover" in d:
            i += f" כיסוי ריבית (רווח תפעולי חלקי ריבית): {d['cover']} פעמים."
        i += " סוג הריבית (קבועה או משתנה) וריבית כל סדרה מפורטים בביאור החוב בדוח."
        he["interest"] = i
    if r.get("mat"):
        he["mat"] = f"לוח פירעונות קרן לפי הדוח מ-{hd(r['mat_date'])}: שנה קרובה, שנה שנייה עד חמישית, ומעבר לכך."
    kinds = []
    if any(k in r for k in ("notes", "convertible", "secured")) or "mat" in r:
        kinds.append("מחזיקי אג״ח")
    if any(k in r for k in ("term_loan", "revolver")):
        kinds.append("בנקים (קבוצת מלווים) במסגרות אשראי והלוואות")
    if "cp" in r:
        kinds.append("משקיעים בשוק הניירות המסחריים")
    if kinds:
        he["lenders"] = "המלווים כפי שהדבר עולה מהדיווח: " + "; ".join(kinds) + "."
    # משמעות
    b, sh = [], []
    ne = d.get("net_ebitda")
    if "net" in d and d["net"] < 0:
        b.append("לחברה מזומן נטו: סיכון האשראי נמוך.")
        sh.append("אין לחוב משקל מכביד על בעלי המניות.")
    elif ne is not None:
        lvl = "נמוכה" if ne < 1 else "בינונית" if ne < 3 else "גבוהה"
        b.append(f"מינוף {lvl}: חוב נטו פי {ne} מה-EBITDA השנתי.")
        sh.append("מינוף גבוה מגדיל את התנודתיות ואת התלות בגישה לאשראי." if ne >= 3 else "המינוף אינו מגביל את החברה כרגע.")
    if "cover" in d:
        b.append("כיסוי ריבית " + ("נוח" if d["cover"] >= 8 else "סביר" if d["cover"] >= 3 else "נמוך") + f" ({d['cover']} פעמים).")
    m = r.get("mat") or {}
    if m.get("y1") is not None:
        liq = d.get("liquid")
        if liq is not None and m["y1"] > liq:
            b.append(f"פירעונות של {money(m['y1'], cur)} בשנה הקרובה גבוהים מהמזומן — דרוש מימון מחדש.")
        else:
            b.append(f"פירעונות של {money(m['y1'], cur)} בשנה הקרובה" + (" מכוסים במזומן." if liq is not None else "."))
        sh.append(f"מימון מחדש של {money(m['y1'], cur)} בריבית גבוהה ב-1% יוסיף כ-{money(m['y1'] * 0.01, cur)} להוצאות הריבית השנתיות.")
    if any(k in r for k in ("revolver", "term_loan", "cp")):
        sh.append("הלוואות בנקאיות וניירות מסחריים נוטים לריבית משתנה, ולכן רגישים לשינויי ריבית.")
    if b:
        he["bond"] = " ".join(b)
    if sh:
        he["share"] = " ".join(sh)
    return he


def coverage(r, d, src):
    if "total" not in d:
        return "none"
    if src == "sec" and all(k in r for k in ("cash", "interest", "ebit", "mat")) and "net_ebitda" in d:
        return "full"
    return "partial"


def fx_rate(cur):
    """יחידות של מטבע מקומי לדולר (למשל TWD=X). None אם אין מקור."""
    try:
        d = json.loads((ROOT / "data/fx.json").read_text(encoding="utf-8"))["items"].get("USD" + cur)
        if d and d["px"]["last"]:
            return float(d["px"]["last"])
    except Exception:  # noqa: BLE001
        pass
    try:
        import yfinance as yf
        h = yf.Ticker(f"{cur}=X").history(period="5d")["Close"].dropna()
        return float(h.iloc[-1]) if len(h) else None
    except Exception:  # noqa: BLE001
        return None


def to_usd(r, rate):
    """ממיר את כל הסכומים לדולר; שיעורים ויחסים לא משתנים."""
    for k in MONEY:
        if r.get(k):
            r[k] = [r[k][0] / rate, r[k][1]]


def build_company(t, cik, cf, yf_get, today=None, fx=None):
    """רשומה לחברה: SEC אם קיים ועדכני, אחרת יאהו (חלקי). {"cov":"none"} אם אין כלום או שהנתון ישן/לא אומת."""
    today = today or dt.date.today()
    r, src = None, None
    if cf:
        r, src = extract_sec(cf, today), "sec"
    if not r and t not in UNVERIFIED_YF:
        r, src = (yf_get(t) if yf_get else None), "yf"
    if not r:
        return {"cov": "none"}
    cur = r.pop("cur", "USD")
    if (today - _d(r["lt_total"][1])).days > MAX_AGE_DAYS:
        return {"cov": "none"}
    loc = None
    if cur != "USD":
        rate = (fx or fx_rate)(cur)
        if not rate:
            return {"cov": "none"}
        loc = {"cur": cur, "rate": round(rate, 4), "total": r["lt_total"][0]}
        to_usd(r, rate)
    d = derive(r)
    cov = coverage(r, d, src)
    if cov == "none":
        return {"cov": "none"}
    rec = {"cov": cov, "src": src, "cur": "USD", "asof": r["lt_total"][1], "items": r, "d": d, "he": build_he(r, d, "USD", cov)}
    if loc:
        rec["loc"] = loc
    if cik:
        rec["link"] = f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik:010d}&type=10-&dateb=&owner=include&count=10"
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/debt.json")
    a = ap.parse_args()
    outp = ROOT / a.out
    try:
        prev = json.loads(outp.read_text(encoding="utf-8")).get("tickers", {})
    except Exception:  # noqa: BLE001
        prev = {}
    cfg = cr.load("config/tickers.json")["portfolio"]
    try:
        ciks = cr.sec_cik_map()
    except Exception as e:  # noqa: BLE001
        print("SEC ticker map failed:", e, file=sys.stderr)
        ciks = {}
    res, errors = dict(prev), []
    for t, c in cfg.items():
        sym = (c or {}).get("symbol") or t
        cik, cf = ciks.get(t.upper()), None
        try:
            if cik:
                cf = json.loads(cr.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json", cr.SEC_UA))
            rec = build_company(t, cik, cf, lambda _t, s=sym: yf_fetch(s))
        except Exception as e:  # noqa: BLE001
            errors.append(f"{t}: {e}")
            rec = None
        old = res.get(t)
        fresh_old = old and old.get("cov") != "none" and old.get("asof") and (dt.date.today() - _d(old["asof"])).days <= MAX_AGE_DAYS
        if rec and (rec["cov"] != "none" or not fresh_old):
            res[t] = rec  # כשל/אין נתון: נשמר הקודם רק אם הוא עדכני (עד 18 חודשים)
        time.sleep(0.15)
    out = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "src": "SEC EDGAR (XBRL) + Yahoo Finance", "tickers": res, "errors": errors[:30]}
    outp.parent.mkdir(parents=True, exist_ok=True)
    tmp = outp.with_suffix(".tmp")
    tmp.write_text(jsonsafe.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(outp)
    print("debt:", {t: [v.get("cov"), v.get("asof")] for t, v in res.items()}, "errors:", len(errors), errors[:5])
    return 0


if __name__ == "__main__":
    sys.exit(main())
