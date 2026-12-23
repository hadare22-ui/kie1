"""עסקאות בעלי עניין (טופס 4 ב-SEC) — רכישות ומכירות בשוק הפתוח בלבד (קודים P/S), 90 יום אחרונים.
דטרמיניסטי, בלי מודל. כל טופס נשלף פעם אחת לעולם: הפרסור נשמר לפי מספר הגשה ב-data/insiders.json (רק מוסיפים, לא מוחקים).
גבולות: ≤10 בקשות לשנייה (השהיה 0.15), ≤80 טפסים חדשים לכל מניה בריצה (ו-600 בסך הכול), החדשים קודם."""
import argparse
import datetime as dt
import json
import pathlib
import re
import sys
import time
import xml.etree.ElementTree as ET  # noqa: N817

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import collect_research as cr  # noqa: E402

ROOT = cr.ROOT
DAYS = 90
HIST_DAYS = 365  # 23.12: שנה אחורה לגרף (סימוני קנייה/מכירה); הסיכום והטבלה — 90 יום כמו קודם. נאסף בהדרגה (MAX_DOCS לריצה)
MAX_DOCS = 80
SLEEP = 0.15
FORM_V = 3  # 3: מנפיק (icik) ותוכנית מניות לעובדים (ESPP) נשמרים. גרסת הפרסור במטמון; רשומה בגרסה ישנה בתוך החלון נשלפת מחדש (המספר נשאר, לא נמחק)
MAX_TOTAL = 600  # תקרת טפסים לריצה (כל הטפסים נשלפים פעם אחת בלבד, אז זו עלות חד-פעמית)
SUFFIX = {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv", "v"}
ORG = re.compile(r"\b(inc|llc|l\.?p|ltd|trust|fund|capital|partners|holdings|corp|co|group|foundation|company|n\.?v)\b\.?", re.I)
TITLES = [(r"chief executive|\bceo\b", "מנכ״ל"), (r"chief financial|\bcfo\b", "סמנכ״ל כספים"), (r"general counsel", "יועץ משפטי ראשי"),
          (r"chief operating|\bcoo\b", "סמנכ״ל תפעול"), (r"chief technology|\bcto\b", "סמנכ״ל טכנולוגיות"),
          (r"chief accounting|controller", "חשב ראשי"), (r"chair", "יו״ר הדירקטוריון"), (r"(?<!vice )(?<!vp, )\bpresident\b(?! and chief)", "נשיא"),
          (r"\b(evp|svp|vp|vice president)\b", "סמנכ״ל"), (r"director", "דירקטור")]


def role_he(title, is_director, is_ten):
    """התפקיד לפי officerTitle (תרגום לעברית); בלי כותרת — לפי הדגלים."""
    t = (title or "").strip().lower()
    for pat, he in TITLES:
        if re.search(pat, t):
            return he
    if t:
        return "נושא משרה"
    if is_director:
        return "דירקטור"
    return "בעל מניות 10%" if is_ten else "בעל עניין"


def fix_name(raw):
    """SEC: "Kress Colette" / "TETER TIMOTHY S." / "Doe, Jane" → "Colette Kress" / "Timothy S. Teter" / "Jane Doe". גופים (Inc, LLC...) — כמות שהם."""
    n = " ".join((raw or "").replace(",", " ").split())
    if not n or ORG.search(n):
        return " ".join(w.capitalize() if w.isupper() else w for w in n.split())
    parts = [w.capitalize() if (w.isupper() and len(w) > 2) or w.islower() else w for w in n.split()]
    suf = [parts.pop()] if len(parts) > 2 and parts[-1].lower() in SUFFIX else []
    return " ".join(parts[1:] + parts[:1] + suf)


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def parse_form4(xml_text):
    """טופס 4 → {v, owner, role, tx:[[date, code, shares, price, after, plan]]}. רק P/S מטבלת הנגזרות-הלא; מענקים/מימוש/ניכוי מס (A/M/F/G...) מתעלמים.
    plan = תוכנית 10b5-1: סימון aff10b5One בטופס, או הערת שוליים של העסקה שמזכירה 10b5-1."""
    x = ET.fromstring(xml_text)
    owner = fix_name(x.findtext(".//reportingOwner/reportingOwnerId/rptOwnerName") or "")
    rel = x.find(".//reportingOwner/reportingOwnerRelationship")
    on = lambda e, k: e is not None and (e.findtext(k) or "").strip().lower() in ("1", "true")  # noqa: E731
    role = role_he(rel.findtext("officerTitle") if rel is not None else "", on(rel, "isDirector"), on(rel, "isTenPercentOwner"))
    flag = (x.findtext("aff10b5One") or "").strip().lower() in ("1", "true")
    notes = {f.get("id"): (f.text or "") for f in x.findall(".//footnotes/footnote")}
    icik = (x.findtext(".//issuer/issuerCik") or "").strip()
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
        after = _f(t.findtext("postTransactionAmounts/sharesOwnedFollowingTransaction/value"))
        fn = " ".join(notes.get(e.get("id"), "") for e in t.iter("footnoteId"))
        plan = flag or bool(re.search(r"10b5-?1", fn, re.I))
        # רכישה במסגרת תוכנית מניות לעובדים (TSM: 98 "קניות" כאלה, 16.12) — לא קנייה בשוק הפתוח
        espp = code == "P" and bool(re.search(r"employee stock purchase|\bESPP\b|employee share purchase", fn, re.I))
        tx.append([d, code, sh, px, after, plan, espp])
    return {"v": FORM_V, "owner": owner, "role": role, "tx": tx, **({"icik": int(icik)} if icik.isdigit() else {})}


def summarize(filings, ticker, today, days=DAYS, splits=None):
    """מהמטמון: כל עסקאות השוק הפתוח של מניה ב-days הימים האחרונים (בלי קיצוץ — הסיכום והטבלה מאותה קבוצה).
    אותה עסקה בשני טפסים (מגישים משותפים) נספרת פעם אחת. שורות הטבלה מצטברות לפי (יום, בעל עניין, כיוון)."""
    since = (today - dt.timedelta(days=days)).isoformat()
    seen, trades = set(), []
    for acc in sorted(filings):
        f = filings[acc]
        if f.get("t") != ticker or f.get("other"):
            continue
        for k, tx in enumerate(f.get("tx", [])):
            d, code, sh, px = tx[:4]
            after, plan = (tx[4] if len(tx) > 4 else None), (bool(tx[5]) if len(tx) > 5 else False)
            if d < since or d > today.isoformat() or (len(tx) > 6 and tx[6]):
                continue
            for sd, ratio in (splits or []):  # עסקה לפני פיצול — במונחי המניה אחרי הפיצול (SNDK 8:1)
                if d < sd.isoformat():
                    sh, px = sh * ratio, px / ratio
                    after = after * ratio if after else after
            # "after" מבדיל בין שורת אחזקה ישירה לעקיפה באותו טופס (ANT: שלוש קניות של Liddell, שתיים זהות במספר ובמחיר)
            key = (d, f.get("owner"), code, round(sh), round(px, 4), round(after) if after else None)
            if key in seen:
                continue
            seen.add(key)
            trades.append((d, f.get("owner", ""), f.get("role", ""), "buy" if code == "P" else "sell", sh, sh * px, after, plan, (acc, k)))
    if not trades:
        nf = sum(1 for f in filings.values() if f.get("t") == ticker and f.get("filed", "") >= since)
        return {"days": days, "buy": 0, "sell": 0, "net": 0, "nb": 0, "ns": 0, "n": 0, "none": nf, "rows": []} if nf else None  # נסרקו טפסים ואין קנייה/מכירה בשוק הפתוח
    trades.sort(key=lambda z: (z[0], z[8]))
    g = {}
    for d, who, role, kind, sh, v, after, plan, _ in trades:
        a = g.setdefault((d, who, kind), {"d": d, "who": who, "role": role, "k": kind, "sh": 0.0, "v": 0.0, "after": None, "pl": [], "n": 0})
        a["sh"] += sh; a["v"] += v; a["n"] += 1; a["pl"].append(plan)
        if after is not None:
            a["after"] = after  # השורה האחרונה ביום — היתרה אחרי העסקה האחרונה
    rows = []
    for a in g.values():
        rows.append({"d": a["d"], "who": a["who"], "role": a["role"], "k": a["k"], "sh": round(a["sh"]), "v": round(a["v"]),
                     "px": round(a["v"] / a["sh"], 2), "after": None if a["after"] is None else round(a["after"]), "plan": all(a["pl"]), "n": a["n"]})
    rows.sort(key=lambda r: (r["d"], r["v"]), reverse=True)
    people = {}
    for r in rows:
        p = people.setdefault(r["who"], {"who": r["who"], "role": r["role"], "buy": 0, "sell": 0, "n": 0})
        p[r["k"]] += r["v"]; p["n"] += r["n"]
    ppl = sorted(people.values(), key=lambda p: (-(p["buy"] + p["sell"]), p["who"]))
    buy = sum(r["v"] for r in rows if r["k"] == "buy")
    sell = sum(r["v"] for r in rows if r["k"] == "sell")
    tot = buy + sell
    return {"days": days, "buy": buy, "sell": sell, "net": buy - sell,
            "nb": len({r["who"] for r in rows if r["k"] == "buy"}), "ns": len({r["who"] for r in rows if r["k"] == "sell"}), "n": sum(r["n"] for r in rows),
            "plan": round(sum(r["v"] for r in rows if r["plan"]) / tot, 3) if tot else 0, "people": ppl, "rows": rows}


def fetch_ticker(t, cik, filings, today, getter=cr.get, sleep=SLEEP, max_docs=MAX_DOCS, days=DAYS, budget=None):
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
        if (filings.get(acc) or {}).get("v") == FORM_V:
            continue
        if n >= max_docs or (budget is not None and budget[0] <= 0):
            break
        if budget is not None:
            budget[0] -= 1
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
        if p.get("icik") and p["icik"] != int(cik):
            filings[acc]["other"] = True  # טופס על מנפיק אחר שהחברה מגישה כבעלת עניין (HOOD → Robinhood Ventures Fund, 16.12)
    return n


def run(tickers, cik_of, path, today=None, getter=cr.get, sleep=SLEEP):
    today = today or dt.date.today()
    try:
        old = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        old = {}
    filings = dict(old.get("filings") or {})
    errors, budget = [], [MAX_TOTAL]
    for t in tickers:
        cik = cik_of(t)
        if not cik:
            continue
        try:
            fetch_ticker(t, cik, filings, today, getter, sleep, budget=budget, days=HIST_DAYS)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{t}: {e}")
    sp = {t: cr.splits_of(t) for t in tickers} if getter is cr.get else {}
    out = {t: s for t in tickers if (s := summarize(filings, t, today, splits=sp.get(t)))}
    for t in out:  # היסטוריה של שנה, שורות מקוצרות — לסימונים על הגרף
        h = summarize(filings, t, today, days=HIST_DAYS, splits=sp.get(t))
        if h and h.get("rows"):
            out[t]["hist"] = [{k: r[k] for k in ("d", "who", "role", "k", "sh", "v", "plan")} for r in h["rows"]]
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
