"""הרכב מדדי ארה״ב מתוך קרן הסל שעוקבת אחרי כל מדד (יאהו פייננס): 10 ההחזקות הגדולות ומשקלן, חלוקה לסקטורים, ומכפילים.
נכתב ל-data/index_profiles.json. משני: מדד שנכשל שומר את הערך הקודם, ונרשם ב-missing.

בדיקות לפני שנשמר (מספר שגוי לא עולה):
- סכום המשקלות של הסקטורים בין 90% ל-101%; כל משקל בין 0 ל-100%.
- משקלות ההחזקות בין 0 ל-30%, בסדר יורד.
- מכפיל רווח בין 5 ל-80 (יאהו מחזירה את תשואת הרווח — 1/מכפיל; מומר).

שימוש: python3 scripts/collect_index_profiles.py [--out data/index_profiles.json]
"""
import argparse
import datetime as dt
import json
import pathlib
import sys

SECTORS_HE = {"technology": "טכנולוגיה", "financial_services": "פיננסים", "healthcare": "בריאות", "consumer_cyclical": "צריכה מחזורית",
              "communication_services": "תקשורת", "industrials": "תעשייה", "consumer_defensive": "צריכה בסיסית", "energy": "אנרגיה",
              "utilities": "תשתיות", "realestate": "נדל״ן", "basic_materials": "חומרי גלם"}


def ratio(x):
    """יאהו מחזירה Price/Earnings כתשואה (0.0416 = מכפיל 24). ערך שאינו בטווח סביר — None."""
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    if x <= 0:
        return None
    v = 1 / x if x < 1 else x
    return round(v, 1) if 5 <= v <= 80 else None


def profile(etf, fetch):
    """fetch(etf) -> (top: {symbol: (name, weight)}, sectors: {key: weight}, eq: {name: value})."""
    top, sectors, eq = fetch(etf)
    errs = []
    hold = [{"t": s, "name": n, "w": round(w * 100, 2)} for s, (n, w) in top.items() if w is not None]
    if not hold:
        errs.append("אין החזקות")
    if any(not 0 < h["w"] <= 30 for h in hold):
        errs.append("משקל החזקה מחוץ לטווח")
    if [h["w"] for h in hold] != sorted((h["w"] for h in hold), reverse=True):
        hold.sort(key=lambda h: -h["w"])
    sec = [{"k": k, "he": SECTORS_HE.get(k, k), "w": round(float(w) * 100, 1)} for k, w in (sectors or {}).items() if w is not None]
    sec.sort(key=lambda x: -x["w"])
    if sec:
        tot = sum(x["w"] for x in sec)
        if not 90 <= tot <= 101 or any(not 0 <= x["w"] <= 100 for x in sec):
            errs.append(f"סכום הסקטורים {tot:.1f}%")
    out = {"etf": etf, "top": hold[:10], "top10_w": round(sum(h["w"] for h in hold[:10]), 1)}
    if sec:
        out["sectors"] = sec
    pe = ratio((eq or {}).get("Price/Earnings"))
    if pe:
        out["pe"] = pe
    return errs, out


def yahoo_fetch(etf):
    import yfinance as yf
    fd = yf.Ticker(etf).funds_data
    th = fd.top_holdings
    top = {s: (str(r.get("Name", s)), float(r.get("Holding Percent"))) for s, r in th.iterrows()} if th is not None and len(th) else {}
    eq = {}
    try:
        e = fd.equity_holdings
        if e is not None and len(e.columns):
            eq = {k: v for k, v in e[e.columns[0]].to_dict().items()}
    except Exception:  # noqa: BLE001
        pass
    return top, fd.sector_weightings, eq


def main(argv=None, fetch=yahoo_fetch):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/index_profiles.json")
    ap.add_argument("--config", default="config/israel.json")
    a = ap.parse_args(argv)
    cfg = json.loads(pathlib.Path(a.config).read_text(encoding="utf-8")).get("index_etf", {})
    out_p = pathlib.Path(a.out)
    try:
        prev = json.loads(out_p.read_text(encoding="utf-8")).get("items", {}) if out_p.exists() else {}
    except Exception:  # noqa: BLE001
        prev = {}
    items, missing = {}, []
    for k, etf in cfg.items():
        if k.startswith("_"):
            continue
        try:
            errs, p = profile(etf, fetch)
            if errs:
                raise ValueError(", ".join(errs))
            p["date"] = dt.date.today().strftime("%d.%m.%Y")
            items[k] = p
        except Exception as e:  # noqa: BLE001
            if prev.get(k):
                items[k] = prev[k]
                missing.append(f"{k} ({etf}): נשאר הערך מ-{prev[k].get('date', '?')} ({str(e)[:120]})")
            else:
                missing.append(f"{k} ({etf}): {str(e)[:120]}")
    if not items:
        print("FAIL: אין אף מדד", missing, file=sys.stderr)
        return 1
    res = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "src": "Yahoo Finance — קרן הסל שעוקבת אחרי המדד", "items": items, "missing": missing}
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(res, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print({k: (v.get("pe"), v.get("top10_w"), len(v.get("sectors", []))) for k, v in items.items()}, "missing:", missing)
    return 0


if __name__ == "__main__":
    sys.exit(main())
