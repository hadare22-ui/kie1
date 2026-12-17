#!/usr/bin/env python3
"""דוחות מול ציפיות -> data/earnings.json (בלי טוקנים).

לכל מניה אמריקאית: 4 הרבעונים האחרונים — הכנסות ורווח מדולל למניה מדוחות XBRL רשמיים של SEC (companyfacts),
מול צפי האנליסטים (יאהו פייננס, מתוך data/research.json), עם אחוז הפתעה וצמיחה שנתית.
- רק נתוני 3 חודשים (80–100 יום); רבעון 4 = שנתי פחות Q1..Q3 של אותה שנה, רק כשכולם קיימים.
- ההפתעה מחושבת מול הרווח שדווח במקור הצפי (מותאם), לא מול ה-GAAP של SEC — כדי לא לייצר הפתעה כוזבת.
- כשל ב-SEC לא מפיל את הריצה: הערך הקודם נשמר.
"""
import argparse
import datetime as dt
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import collect_research as cr  # noqa: E402

ROOT = cr.ROOT
# RevenuesNetOfInterestExpense ראשון: בבנקים/פינטק (SOFI) זו ההכנסה הכוללת; RevenueFromContract... שם הוא עמלות בלבד (163M מול 1,385M, 16.12)
REV_CONCEPTS = ("RevenuesNetOfInterestExpense", "Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet", "SalesRevenueGoodsNet")
EPS_CONCEPT = "EarningsPerShareDiluted"


def _d(s):
    return dt.date.fromisoformat(s)


def quarterly_series(entries):
    """entries: רשימת עובדות XBRL -> {end(date): value} לרבעונים בלבד (כולל Q4 נגזר)."""
    q, ann = {}, {}
    for e in entries:
        try:
            s, en, v = _d(e["start"]), _d(e["end"]), float(e["val"])
        except (KeyError, ValueError, TypeError):
            continue
        days = (en - s).days
        tgt = q if 80 <= days <= 100 else ann if 350 <= days <= 380 else None
        if tgt is None:
            continue
        cur = tgt.get(en)
        if cur is None or e.get("filed", "") >= cur[1]:
            tgt[en] = (v, e.get("filed", ""), s)
    out = {en: v[0] for en, v in q.items()}
    for en, (v, _f, s) in ann.items():
        if en in out:
            continue
        prev = [e for e in q if s <= e < en and (en - e).days > 60]
        if len(prev) == 3:
            out[en] = v - sum(q[e][0] for e in prev)
    return out


def pick_series(facts, concepts, unit):
    us = facts.get("facts", {}).get("us-gaap", {})
    out = {}
    for c in concepts:  # מיזוג לפי סוף תקופה: המושג הראשון שיש לו את התקופה מנצח (חברות מחליפות מושג בין שנים)
        for en, v in quarterly_series(us.get(c, {}).get("units", {}).get(unit, [])).items():
            out.setdefault(en, v)
    return out


def yoy(ser, end):
    for e, v in ser.items():
        if 350 <= (end - e).days <= 380 and v and v > 0:
            return round((ser[end] / v - 1) * 100, 1)
    return None


def match_estimate(end, hist):
    """hist: [[dd.mm.yyyy, est, rep, surprise%], ...] -> הרשומה הראשונה שאחרי סוף הרבעון (עד 100 יום)."""
    best = None
    for h in hist or []:
        try:
            d = dt.datetime.strptime(h[0], "%d.%m.%Y").date()
        except (ValueError, TypeError):
            continue
        if 0 < (d - end).days <= 100 and (best is None or d < best[0]):
            best = (d, h)
    return best


def split_adjust(facts, splits):
    """רווח למניה שדווח לפני פיצול — מחולק ביחס הפיצול (SNDK 8:1 ב-19.11: 52.60 → 6.58). דוחות שהוגשו אחרי הפיצול כבר מותאמים."""
    if not splits:
        return facts
    import copy
    f = copy.deepcopy(facts)
    ents = f.get("facts", {}).get("us-gaap", {}).get(EPS_CONCEPT, {}).get("units", {}).get("USD/shares", [])
    for e in ents:
        try:
            filed, end = _d(e.get("filed", "")), _d(e["end"])
        except (KeyError, ValueError, TypeError):
            continue
        for sd, ratio in splits:
            if filed < sd and end < sd:
                e["val"] = float(e["val"]) / ratio
    return f


def yahoo_quarters(t):
    """גיבוי כשה-API של SEC (companyfacts) עוד לא קלט דוח שכבר פורסם (CEG רבעון 3 הוגש 09.11 ולא נקלט): {סוף רבעון: (הכנסות, רווח מדולל)}."""
    try:
        import yfinance as yf
        q = yf.Ticker(t).quarterly_income_stmt
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    if q is None or getattr(q, "empty", True):
        return out
    for col in q.columns:
        try:
            rk = next((k for k in ("Total Revenue", "Operating Revenue") if k in q.index), None)  # CEG: רק Operating Revenue
            rev = q.loc[rk, col] if rk else None
            eps = q.loc["Diluted EPS", col] if "Diluted EPS" in q.index else None
            rev = float(rev) if rev is not None and rev == rev else None
            eps = float(eps) if eps is not None and eps == eps else None
            if rev or eps is not None:
                out[col.date()] = (rev, eps)
        except Exception:  # noqa: BLE001
            continue
    return out


def build_rows(facts, hist, n=4, splits=None, yq=None):
    facts = split_adjust(facts, splits)
    rev = pick_series(facts, REV_CONCEPTS, "USD")
    eps = pick_series(facts, (EPS_CONCEPT,), "USD/shares")
    src = {}
    last = max(set(rev) | set(eps)) if (rev or eps) else None
    for en, (rv, ep) in sorted((yq or {}).items()):
        if last is None or (en - last).days > 60:  # רבעון חדש שעוד לא ב-SEC
            if rv:
                rev[en] = rv
            if ep is not None:
                eps[en] = ep
            src[en] = "yahoo"
    ends = sorted(set(rev) | set(eps))[-n:]
    rows = []
    for en in ends:
        r = {"q": en.isoformat(), **({"src": src[en]} if en in src else {})}
        if en in rev:
            r["rev"] = rev[en]
            r["rev_yoy"] = yoy(rev, en)
        if en in eps:
            r["eps"] = round(eps[en], 2)
            r["eps_yoy"] = yoy(eps, en)
        m = match_estimate(en, hist)
        if m:
            d, h = m
            est, rep = h[1], h[2]
            r["rep_date"] = d.isoformat()
            if est is not None and rep is not None:
                r["eps_est"], r["eps_adj"] = est, rep
                if est:
                    r["eps_surprise"] = round((rep - est) / abs(est) * 100, 1)
        rows.append(r)
    return rows[::-1]


def needs_fallback(facts, hist):
    """דוח שיאהו כבר רשמה (תאריך דיווח) אחרי הרבעון האחרון ב-SEC + 30 יום → חסר רבעון ב-companyfacts."""
    ends = set(pick_series(facts, REV_CONCEPTS, "USD")) | set(pick_series(facts, (EPS_CONCEPT,), "USD/shares"))
    if not ends or not hist:
        return False
    last = max(ends)
    for h in hist:
        try:
            d = dt.datetime.strptime(h[0], "%d.%m.%Y").date()
        except (ValueError, TypeError):
            continue
        if (d - last).days > 100:
            return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/earnings.json")
    ap.add_argument("--research", default="data/research.json")
    a = ap.parse_args()
    outp = ROOT / a.out
    try:
        prev = json.loads(outp.read_text(encoding="utf-8")).get("tickers", {})
    except Exception:  # noqa: BLE001
        prev = {}
    try:
        research = json.loads((ROOT / a.research).read_text(encoding="utf-8")).get("tickers", {})
    except Exception:  # noqa: BLE001
        research = {}
    errors, res = [], dict(prev)
    try:
        ciks = cr.sec_cik_map()
    except Exception as e:  # noqa: BLE001
        print("SEC ticker map failed:", e, file=sys.stderr)
        return 0
    for t in cr.load("config/tickers.json")["portfolio"]:
        cik = ciks.get(t.upper())
        if not cik:
            continue
        try:
            facts = json.loads(cr.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json", cr.SEC_UA))
            hist = ((research.get(t) or {}).get("earnings") or {}).get("history")
            yq = yahoo_quarters(t) if needs_fallback(facts, hist) else None
            rows = build_rows(facts, hist, splits=cr.splits_of(t), yq=yq)
            if rows:
                res[t] = rows
        except Exception as e:  # noqa: BLE001
            errors.append(f"{t}: {e}")
        time.sleep(0.15)
    if res:
        out = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
               "src": "SEC EDGAR (XBRL) + Yahoo Finance", "tickers": res, "errors": errors[:30]}
        outp.parent.mkdir(parents=True, exist_ok=True)
        tmp = outp.with_suffix(".tmp")
        tmp.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        tmp.replace(outp)
    print("earnings:", sorted(res), "errors:", len(errors), errors[:5])
    return 0


if __name__ == "__main__":
    sys.exit(main())
