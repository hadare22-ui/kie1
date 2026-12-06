"""הערכת שווי — חישוב בקוד בלבד, מקלט עם מקורות (content/val/<T>.json) → data/valuation.json

כל חברה: עד ארבע שיטות, כל אחת עם תרחיש נמוך / בסיס / גבוה (שווי הוגן למניה, בשקלים):
  bank   — מכפיל הון מוצדק: (תשואה על ההון − צמיחה) / (מחיר ההון − צמיחה) × הון למניה
  dcf    — היוון תזרים חופשי: 5 שנות צמיחה, 5 שנות דעיכה לצמיחה לטווח ארוך, ערך סופי בגורדון, פחות חוב נטו, חלקי מספר המניות
  nav    — שווי נכסי נטו (EPRA) למניה × (1 − הנחה/פרמיה)
  peers  — מכפיל המתחרות (רבעון תחתון / חציון / רבעון עליון) × הנתון למניה (רווח, הון, FFO)
מטבע: דוחות בדולר מומרים לשקלים בשער דולר-שקל מ-data/fx.json (אותו שער לכל השיטות).
המחיר להשוואה — הסגירה האחרונה מ-data/israel.json (בעמוד: מחיר חי).

בדיקות (פריט שנכשל לא מוצג; נרשם ב-missing):
  - כל קלט מספרי חיובי וסביר; מחיר ההון גדול מהצמיחה; תאריך הקלט עד 150 יום (ישן — מסומן stale ונרשם).
  - שווי בסיס בין עשירית לפי 10 מהמחיר — אחרת השיטה נפסלת (טעות יחידות, אגורות/שקלים/דולרים).
מחיר: מניות ישראל — data/israel.json (₪); מניות התיק — data/stocks.json ($). מטבע לכל שיטה: cur = "site" (כבר במטבע המסחר),
"USD"/"ILS" (מטבע הדוחות — מומר לשקלים כשהמניה נסחרת בת״א ומדווחת בדולר).
  hist — המכפיל הנוכחי (data/research.json, מתעדכן בכל איסוף) מול חציון/טווח היסטורי: שווי = מחיר × (מכפיל יעד ÷ מכפיל נוכחי).
שימוש: python3 scripts/valuation.py [--out data/valuation.json]
"""
import argparse
import datetime as dt
import json
import pathlib
import statistics
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
MAX_AGE = 150
SANE = (0.1, 10.0)  # שווי בסיס מחוץ לטווח הזה = כמעט תמיד טעות יחידות (אגורות/שקלים/דולרים)
SCEN = ("lo", "base", "hi")


class ValError(Exception):
    pass


def num(x, name, lo=None, hi=None):
    try:
        v = float(x)
    except (TypeError, ValueError):
        raise ValError(f"{name}: חסר או לא מספר")
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        raise ValError(f"{name}={v} מחוץ לטווח {lo}–{hi}")
    return v


def trio(x, name, lo=None, hi=None):
    if not isinstance(x, (list, tuple)) or len(x) != 3:
        raise ValError(f"{name}: נדרשים שלושה ערכים (נמוך, בסיס, גבוה)")
    return [num(v, name, lo, hi) for v in x]


def justified_pb(roe, coe, g):
    if coe <= g:
        raise ValError("מחיר ההון חייב להיות גבוה מהצמיחה")
    return (roe - g) / (coe - g)


def m_bank(p, fx):
    bvps = num(p["bvps"], "הון למניה", 0.01) * fx
    roe, coe, g = trio(p["roe"], "תשואה על ההון", 0, 0.5), trio(p["coe"], "מחיר ההון", 0.03, 0.3), num(p["g"], "צמיחה", 0, 0.08)
    # נמוך: תשואה נמוכה ומחיר הון גבוה; גבוה: להפך
    vals = [bvps * justified_pb(roe[0], coe[2], g), bvps * justified_pb(roe[1], coe[1], g), bvps * justified_pb(roe[2], coe[0], g)]
    grid = {"rows": [round(c * 100, 1) for c in sorted(set(coe))], "cols": [round(r * 100, 1) for r in sorted(set(roe))],
            "rlabel": "מחיר ההון", "clabel": "תשואה על ההון",
            "v": [[round(bvps * justified_pb(r, c, g), 1) for r in sorted(set(roe))] for c in sorted(set(coe))]}
    return vals, grid, {"bvps": round(bvps, 2)}


def dcf_value(fcf0, growth, wacc, tg, net_debt, shares, years=5, fade=5):
    """שלב 1: צמיחה קבועה ל-years שנים; שלב 2: דעיכה ליניארית לצמיחה לטווח ארוך במשך fade שנים; ואז ערך סופי (גורדון)."""
    if wacc <= tg:
        raise ValError("שיעור ההיוון חייב להיות גבוה מהצמיחה לטווח ארוך")
    pv, f = 0.0, fcf0
    rates = [growth] * years + [growth + (tg - growth) * k / (fade + 1) for k in range(1, fade + 1)]
    years = len(rates)
    for y, gy in enumerate(rates, 1):
        f *= 1 + gy
        pv += f / (1 + wacc) ** y
    tv = f * (1 + tg) / (wacc - tg) / (1 + wacc) ** years
    return (pv + tv - net_debt) / shares, tv / (pv + tv)


def m_dcf(p, fx):
    fcf0, nd, sh = num(p["fcf0"], "תזרים חופשי בסיס"), num(p["net_debt"], "חוב נטו"), num(p["shares"], "מספר מניות", 1)
    gr, w, tg = trio(p["growth"], "צמיחת התזרים", -0.2, 0.5), trio(p["wacc"], "שיעור היוון", 0.04, 0.2), num(p["tg"], "צמיחה לטווח ארוך", 0, 0.05)
    if fcf0 <= 0:
        raise ValError("תזרים בסיס שלילי — היוון תזרים לא מתאים")
    lo, tvs = dcf_value(fcf0, gr[0], w[2], tg, nd, sh)
    base, tv_share = dcf_value(fcf0, gr[1], w[1], tg, nd, sh)
    hi, _ = dcf_value(fcf0, gr[2], w[0], tg, nd, sh)
    ws, gs = sorted(set(w)), sorted(set(gr))
    grid = {"rows": [round(x * 100, 1) for x in ws], "cols": [round(x * 100, 1) for x in gs], "rlabel": "שיעור היוון", "clabel": "צמיחה שנתית (5 שנים)",
            "v": [[round(dcf_value(fcf0, g_, w_, tg, nd, sh)[0] * fx, 1) for g_ in gs] for w_ in ws]}
    return [lo * fx, base * fx, hi * fx], grid, {"tv_share": round(tv_share * 100), "fcf_yield_base": None}


def m_nav(p, fx):
    nav = num(p["nav_ps"], "שווי נכסי נטו למניה", 0.01) * fx
    d = trio(p["disc"], "הנחה/פרמיה", -1, 0.8)  # חיובי = הנחה; שלילי = פרמיה
    vals = sorted([nav * (1 - x) for x in d])
    return vals, None, {"nav_ps": round(nav, 2)}


def m_hist(p, fx, ctx=None):
    cur = (ctx or {}).get("cur_mult", {}).get(p["key"])
    if not cur or cur <= 0:
        raise ValError(f"אין מכפיל נוכחי ({p['key']})")
    px = ctx["price"]
    mn, md, mx = num(p["min"], "מינימום"), num(p["med"], "חציון"), num(p["max"], "מקסימום")
    return [px * (mn + md) / 2 / cur, px * md / cur, px * (md + mx) / 2 / cur], None, {"cur_mult": round(cur, 2)}


def m_peers(p, fx):
    per = num(p["per_share"], "נתון למניה", 0.0001) * fx
    mults = [num(x[1], f"מכפיל {x[0]}", 0.1, 200) for x in p["peers"]]
    if len(mults) < 3:
        raise ValError("נדרשות לפחות 3 מתחרות")
    q = statistics.quantiles(mults, n=4, method="inclusive")
    return [per * q[0], per * statistics.median(mults), per * q[2]], None, {"per_share": round(per, 2), "median": round(statistics.median(mults), 2)}


METHODS = {"bank": m_bank, "dcf": m_dcf, "nav": m_nav, "peers": m_peers, "hist": m_hist}


def age_days(d, today):
    return (today - dt.datetime.strptime(d, "%d.%m.%Y").date()).days


def value_company(spec, price, usdils, today, site="ILS", cur_mult=None):
    """site — מטבע המסחר (ILS לת״א, USD לארה״ב). מטבע השיטה: m.cur או spec.cur; "site" = בלי המרה."""
    used_fx = None
    out, miss = {"t": spec["t"], "price": price, "sym": "₪" if site == "ILS" else "$", "cur_fin": spec.get("cur", site),
                 "asof": spec.get("asof"), "methods": []}, []
    ctx = {"price": price, "cur_mult": cur_mult or {}}
    if spec.get("asof") and age_days(spec["asof"], today) > MAX_AGE:
        out["stale"] = True
        miss.append(f"{spec['t']}: קלט מ-{spec['asof']} ישן מ-{MAX_AGE} יום")
    for m in spec.get("methods") or []:
        try:
            fn = METHODS[m["kind"]]
            mc = m.get("cur") or spec.get("cur") or site
            fx = 1.0 if mc in ("site", site) else usdils if (mc == "USD" and site == "ILS") else None
            if fx is None:
                raise ValError(f"המרת מטבע {mc}→{site} לא נתמכת")
            if fx != 1.0:
                used_fx = fx
            vals, grid, extra = fn(m["p"], fx, ctx) if m["kind"] == "hist" else fn(m["p"], fx)
            if not all(v > 0 for v in vals):
                raise ValError("שווי שלילי")
            r = vals[1] / price
            if not SANE[0] <= r <= SANE[1]:
                raise ValError(f"שווי בסיס {vals[1]:.1f} לעומת מחיר {price:.1f} — לא סביר (בדיקת יחידות)")
            item = {"kind": m["kind"], "label": m.get("label") or m["kind"], "w": m.get("w", 1),
                    "v": [round(v, 1) for v in vals], "assume": m.get("assume") or [], "src": m.get("src") or []}
            item.update({k: v for k, v in extra.items() if v is not None})
            if grid:
                item["grid"] = grid
            out["methods"].append(item)
        except (ValError, KeyError) as e:
            miss.append(f"{spec['t']}/{m.get('kind')}: {e}")
    if not out["methods"]:
        raise ValError("אין אף שיטה תקינה")
    out["fx"] = round(used_fx, 4) if used_fx else None
    W = sum(x["w"] for x in out["methods"])
    out["fair"] = [round(sum(x["v"][i] * x["w"] for x in out["methods"]) / W, 1) for i in range(3)]
    out["upside"] = round((out["fair"][1] / price - 1) * 100, 1)
    return out, miss


def main(argv=None, today=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/valuation.json")
    ap.add_argument("--inputs", default="content/val")
    ap.add_argument("--data", default="data")
    a = ap.parse_args(argv)
    today = today or dt.date.today()
    D = pathlib.Path(a.data)
    il = json.loads((D / "israel.json").read_text(encoding="utf-8")).get("tickers", {})
    us = json.loads((D / "stocks.json").read_text(encoding="utf-8")).get("tickers", {})
    try:
        rs = json.loads((D / "research.json").read_text(encoding="utf-8")).get("tickers", {})
    except Exception:  # noqa: BLE001
        rs = {}
    fx = json.loads((D / "fx.json").read_text(encoding="utf-8")).get("items", {})
    usdils = ((fx.get("USDILS") or {}).get("px") or {}).get("last")
    items, missing = {}, []
    for f in sorted(pathlib.Path(a.inputs).glob("*.json")):
        spec = json.loads(f.read_text(encoding="utf-8"))
        t = spec.get("t") or f.stem
        try:
            mkt = spec.get("market") or ("us" if t in us and t not in il else "il")
            src = il if mkt == "il" else us
            px = ((src.get(t) or {}).get("px") or {}).get("last")
            if not px:
                raise ValError("אין מחיר")
            if mkt == "il" and not (2 < (usdils or 0) < 6):
                raise ValError("אין שער דולר-שקל תקין")
            cm = dict(((rs.get(t) or {}).get("val") or {}))
            for m in spec.get("methods") or []:  # מכפיל הון נוכחי — מהון למניה שבקלט
                if m.get("kind") == "hist" and m["p"].get("key") == "pb" and "pb" not in cm and m["p"].get("bvps"):
                    cm["pb"] = px / m["p"]["bvps"]
            items[t], miss = value_company(spec, px, usdils, today, site="ILS" if mkt == "il" else "USD", cur_mult=cm)
            items[t]["pxDate"] = src[t].get("pxDate")
            items[t]["market"] = mkt
            missing += miss
        except Exception as e:  # noqa: BLE001
            missing.append(f"{t}: {e}")
    res = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "usdils": usdils,
           "items": items, "missing": missing}
    out = pathlib.Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print({t: (v["fair"], v["price"], v["upside"]) for t, v in items.items()}, "missing:", missing)
    return 0


if __name__ == "__main__":
    sys.exit(main())
