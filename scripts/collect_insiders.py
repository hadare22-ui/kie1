"""עסקאות בעלי עניין (טופס 4 ב-SEC) — רכישות ומכירות בשוק הפתוח בלבד (קודים P/S), 90 יום אחרונים.
דטרמיניסטי, בלי מודל. כל טופס נשלף פעם אחת לעולם: הפרסור נשמר לפי מספר הגשה ב-data/insiders.json (רק מוסיפים, לא מוחקים).
גבולות: ≤10 בקשות לשנייה (השהיה 0.15), ≤8 טפסים חדשים לכל מניה בריצה, החדשים קודם."""
import argparse
import datetime as dt
import json
import pathlib
import sys
import time
import xml.etree.ElementTree as ET  # noqa: N817

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import collect_research as cr  # noqa: E402

ROOT = cr.ROOT
DAYS = 90
MAX_DOCS = 8
SLEEP = 0.15
ROLE_HE = [("chief executive", "מנכ״ל"), ("ceo", "מנכ״ל"), ("chief financial", "סמנכ״ל כספים"), ("cfo", "סמנכ״ל כספים"),
           ("chief operating", "סמנכ״ל תפעול"), ("coo", "סמנכ״ל תפעול"), ("chief technology", "סמנכ״ל טכנולוגיות"),
           ("chairman", "יו״ר הדירקטוריון"), ("president", "נשיא"), ("director", "דירקטור")]


def role_he(title, is_director, is_ten):
    t = (title or "").strip().lower()
    for k, v in ROLE_HE:
        if k in t:
            return v
    if t:
        return "נושא משרה"
    if is_director:
        return "דירקטור"
    return "בעל 10%" if is_ten else "בעל עניין"


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def parse_form4(xml_text):
    """טופס 4 (ownershipDocument) → {owner, role, tx:[[date, code, shares, price]]}. רק P/S מטבלת הנגזרות-הלא. מענקים/מימוש אופציות (A/M/F/G...) מתעלמים."""
    x = ET.fromstring(xml_text)
    owner = (x.findtext(".//reportingOwner/reportingOwnerId/rptOwnerName") or "").strip().title()
    rel = x.find(".//reportingOwner/reportingOwnerRelationship")
    on = lambda e, k: rel is not None and (rel.findtext(k) or "").strip().lower() in ("1", "true")  # noqa: E731
    role = role_he(rel.findtext("officerTitle") if rel is not None else "", on(rel, "isDirector"), on(rel, "isTenPercentOwner"))
    tx = []
    for t in x.findall(".//nonDerivativeTable/nonDerivativeTransaction"):
        code = (t.findtext("transactionCoding/transactionCode") or "").strip().upper()
        if code not in ("P", "S"):
            continue
        sh = _f(t.findtext("transactionAmounts/transactionShares/value"))
        px = _f(t.findtext("transactionAmounts/transactionPricePerShare/value"))
        d = (t.findtext("transactionDate/value") or "")[:10]
        if not sh or sh <= 0 or not px or px <= 0 or not d:
            continue
        tx.append([d, code, sh, px])
    return {"owner": owner, "role": role, "tx": tx}


def summarize(filings, ticker, today, days=DAYS, rows_n=12):
    """מהמטמון: עסקאות של מניה ב-days הימים האחרונים. אותה עסקה בשני טפסים (מגישים משותפים) נספרת פעם אחת."""
    since = (today - dt.timedelta(days=days)).isoformat()
    seen, rows = set(), []
    for acc in sorted(filings):
        f = filings[acc]
        if f.get("t") != ticker:
            continue
        for d, code, sh, px in f.get("tx", []):
            if d < since or d > today.isoformat():
                continue
            key = (d, f.get("owner"), code, round(sh), round(px, 4))
            if key in seen:
                continue
            seen.add(key)
            rows.append({"d": d, "who": f.get("owner", ""), "role": f.get("role", ""), "k": "buy" if code == "P" else "sell",
                         "sh": round(sh), "v": round(sh * px)})
    if not rows:
        nf = sum(1 for f in filings.values() if f.get("t") == ticker and f.get("filed", "") >= since)
        return {"days": days, "buy": 0, "sell": 0, "net": 0, "nb": 0, "ns": 0, "n": 0, "none": nf, "rows": []} if nf else None  # נסרקו טפסים ואין קנייה/מכירה בשוק הפתוח
    rows.sort(key=lambda r: (r["d"], r["v"]), reverse=True)
    buy = sum(r["v"] for r in rows if r["k"] == "buy")
    sell = sum(r["v"] for r in rows if r["k"] == "sell")
    return {"days": days, "buy": buy, "sell": sell, "net": buy - sell,
            "nb": len({r["who"] for r in rows if r["k"] == "buy"}), "ns": len({r["who"] for r in rows if r["k"] == "sell"}), "n": len(rows),
            "rows": rows[:rows_n]}


def fetch_ticker(t, cik, filings, today, getter=cr.get, sleep=SLEEP, max_docs=MAX_DOCS, days=DAYS):
    """מוסיף ל-filings טפסי 4 חדשים של המניה (מהחדש לישן, עד max_docs). מחזיר מספר הטפסים שנשלפו."""
    sub = json.loads(getter(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", cr.SEC_UA))
    time.sleep(sleep)
    r = sub.get("filings", {}).get("recent", {})
    since = (today - dt.timedelta(days=days)).isoformat()
    n = 0
    for i, form in enumerate(r.get("form", [])):
        if r["filingDate"][i] < since:
            break
        if form != "4":
            continue
        acc = r["accessionNumber"][i]
        if acc in filings:
            continue
        if n >= max_docs:
            break
        n += 1
        doc = r["primaryDocument"][i].split("/")[-1]  # בלי תיקיית ה-xsl של התצוגה — זה ה-XML הגולמי
        try:
            p = parse_form4(getter(f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{doc}", cr.SEC_UA))
        except Exception as e:  # noqa: BLE001
            print(f"  {t} {acc}: {e}")
            time.sleep(sleep)
            continue
        time.sleep(sleep)
        filings[acc] = {"t": t, "filed": r["filingDate"][i], **p}
    return n


def run(tickers, cik_of, path, today=None, getter=cr.get, sleep=SLEEP):
    today = today or dt.date.today()
    try:
        old = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        old = {}
    filings = dict(old.get("filings") or {})
    errors = []
    for t in tickers:
        cik = cik_of(t)
        if not cik:
            continue
        try:
            fetch_ticker(t, cik, filings, today, getter, sleep)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{t}: {e}")
    out = {t: s for t in tickers if (s := summarize(filings, t, today))}
    doc = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "by": "scripts/collect_insiders.py",
           "src": "SEC — טופס 4", "filings": filings, "tickers": out, "errors": errors[:10]}
    pathlib.Path(path).write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return doc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/insiders.json")
    a = ap.parse_args()
    cfg = json.loads((ROOT / "config/tickers.json").read_text(encoding="utf-8"))["portfolio"]
    ciks = cr.sec_cik_map()
    syms = {t: (s.get("symbol") or t).upper() for t, s in cfg.items()}
    doc = run(list(cfg), lambda t: ciks.get(syms[t]) or ciks.get(t.upper()), ROOT / a.out)
    print(f"insiders: {len(doc['filings'])} filings cached, {len(doc['tickers'])} tickers with trades, {len(doc['errors'])} errors")


if __name__ == "__main__":
    main()
