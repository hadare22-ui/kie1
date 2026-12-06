"""בונה את קלט הערכת השווי (content/val/<T>.json) מיאהו פייננס + כללים אחידים (config/valuation.json).
רץ ידנית אחרי עונת דוחות (לא בכל איסוף): הקלט נשמר בריפו כדי שאפשר יהיה לבדוק כל מספר. החישוב — scripts/valuation.py.

לכל חברה (חוץ מ-model=manual, שנכתבת ביד):
  dcf / cyclical — תזרים חופשי של 4 הרבעונים האחרונים, חוב נטו, מספר מניות; צמיחה = 60% מצמיחת ההכנסות הצפויה בשנה הבאה
                   (בין 2% ל-25%); cyclical — צמיחה ‎−10%/0%/+5% (תזרים בשיא מחזור); שיעור היוון = ריבית חסרת סיכון + בטא × פרמיית סיכון.
  bank / insurer — מכפיל הון מוצדק מתשואה על ההון של 12 החודשים האחרונים (נמוך ×0.85, גבוה ×1.1).
  peers         — חציון מכפיל המתחרות (מיאהו, באותו יום) × הנתון למניה (= מחיר ÷ המכפיל של החברה עצמה — בלי בלבול מטבעות).
  hist          — המכפיל הנוכחי מול הטווח ההיסטורי של החברה (content/stocks/<T>.json, val) — מחושב כל יום ב-valuation.py.
שימוש: python3 scripts/val_inputs.py [T ...]
"""
import datetime as dt
import json
import math
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "config" / "valuation.json").read_text(encoding="utf-8"))
R = CFG["rules"]
TODAY = dt.date.today().strftime("%d.%m.%Y")
Y = "יאהו פייננס"
MKEY = {"fpe": "forwardPE", "pe": "trailingPE", "pb": "priceToBook", "ps": "priceToSalesTrailing12Months"}
MHE = {"fpe": "מכפיל רווח צפוי", "pe": "מכפיל רווח", "pb": "מכפיל הון", "ps": "מכפיל מכירות"}
BASIS = {"fpe": "רווח צפוי למניה", "pe": "רווח למניה", "pb": "הון למניה", "ps": "מכירות למניה"}
_INFO = {}


def yq(sym):
    import yfinance as yf
    if sym not in _INFO:
        t = yf.Ticker(sym)
        _INFO[sym] = (t, t.info or {})
    return _INFO[sym]


def fin(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def mult(info, m):
    v = fin(info.get(MKEY[m]))
    if m == "fpe" and v is None and fin(info.get("forwardEps")) and fin(info.get("currentPrice") or info.get("regularMarketPrice")):
        e = fin(info.get("forwardEps"))
        v = (fin(info.get("currentPrice") or info.get("regularMarketPrice")) / e) if e and e > 0 else None
    return v if v and 0.05 < v < 300 else None


def peers_method(cfg, own_info, site_px, metric, peers, label=None, w=1):
    if cfg.get("eps_usd"):  # מניה בת״א שמדווחת בדולר: מכפילי יאהו של הסימול בת״א שגויים — רווח למניה בדולר ישירות
        own = 1.0
    else:
        own = mult(own_info, metric)
    if not own:
        raise ValueError(f"אין {MHE[metric]} לחברה")
    got = []
    for p in peers:
        try:
            v = mult(yq(p)[1], metric)
            if v:
                got.append([yq(p)[1].get("shortName") or p, round(v, 2), p])
        except Exception:  # noqa: BLE001
            continue
    if len(got) < 3:
        raise ValueError(f"רק {len(got)} מתחרות עם {MHE[metric]}")
    per = site_px / own
    if cfg.get("eps_usd"):
        per = fin(own_info.get("trailingEps"))
        if not per or per <= 0:
            raise ValueError("אין רווח למניה")
        return {"kind": "peers", "label": f"{MHE[metric]} מול המתחרות", "w": w, "cur": "USD",
                "p": {"per_share": round(per, 4), "peers": [[g[0], g[1]] for g in got]},
                "assume": [f"רווח למניה {per:.2f} $ ב-12 החודשים האחרונים ({Y}), מומר לשקלים בשער היציג",
                           f"{MHE[metric]} של המתחרות: " + ", ".join(f"{g[0]} {g[1]}" for g in got) + f" ({Y}, {TODAY})"],
                "src": [[f"{Y} — מכפילים ({TODAY})", "https://finance.yahoo.com/"]]}
    return {"kind": "peers", "label": label or f"{MHE[metric]} מול המתחרות", "w": w, "cur": "site",
            "p": {"per_share": round(per, 4), "peers": [[g[0], g[1]] for g in got]},
            "assume": [f"{BASIS[metric]} {per:.2f} (המחיר חלקי {MHE[metric]} של החברה, {own:.1f})",
                       f"{MHE[metric]} של המתחרות: " + ", ".join(f"{g[0]} {g[1]}" for g in got) + f" ({Y}, {TODAY})"],
            "src": [[f"{Y} — מכפילים ({TODAY})", "https://finance.yahoo.com/"]]}


def fcf_ttm(t):
    cf = t.quarterly_cashflow
    if cf is None or "Free Cash Flow" not in cf.index:
        raise ValueError("אין תזרים חופשי רבעוני")
    row = [fin(x) for x in cf.loc["Free Cash Flow"].iloc[:4].tolist()]
    if len(row) < 4 or any(v is None for v in row):
        raise ValueError("פחות מ-4 רבעוני תזרים")
    return sum(row), cf.columns[0].strftime("%d.%m.%Y"), row


def dcf_method(model, t, info, is_il, rf, shares_src=None, gover=None):
    f, asof, row = fcf_ttm(t)
    ni = fin(info.get("netIncomeToCommon"))
    if ni is not None and ni > 0 and f < 0.5 * ni:  # השקעות הון חריגות או שפל מחזור — תזרים השנה האחרונה לא מייצג
        raise ValueError(f"תזרים חופשי ({f/1e6:,.0f} מיליון) נמוך ממחצית הרווח הנקי ({ni/1e6:,.0f} מיליון) — לא מייצג, בלי היוון")
    cur = info.get("financialCurrency") or "USD"
    div = 1e6
    nd = ((fin(info.get("totalDebt")) or 0) - (fin(info.get("totalCash")) or 0)) / div
    sh = fin(info.get("sharesOutstanding") or info.get("impliedSharesOutstanding"))
    sh_src = None
    if not sh and shares_src:  # [מספר, מקור, קישור] מ-config — כשיאהו לא מחזירה מספר מניות
        sh, sh_src = float(shares_src[0]), shares_src[1:]
    if not sh:
        raise ValueError("אין מספר מניות")
    beta = min(max(fin(info.get("beta")) or 1.0, R["beta_min"]), R["beta_max"])
    erp = R["erp_il"] if is_il else R["erp_us"]
    w = min(max(rf + beta * erp, R["wacc_min"]), R["wacc_max"])
    ww = [round(w - 0.01, 3), round(w, 3), round(w + 0.01, 3)]
    g_note = ""
    if gover:
        gg = gover[:3]
        g_note = f"צמיחת תזרים {gg[1]*100:.1f}% בשנה ל-5 שנים בבסיס ({gg[0]*100:.1f}%–{gg[2]*100:.1f}%): {gover[3]} — הנחה"
    elif model == "cyclical":
        gg = R["cyclical_growth"]
        g_note = "חברה מחזורית: התזרים של השנה האחרונה קרוב לשיא המחזור — צמיחה ‎−10% / 0% / +5% בשנה"
    else:
        try:
            re_ = t.revenue_estimate
            cg = fin(re_.loc["+1y", "growth"]) if re_ is not None and "+1y" in re_.index else None
        except Exception:  # noqa: BLE001
            cg = None
        if cg is None:
            cg = fin(info.get("revenueGrowth")) or 0.05
            src_g = "צמיחת ההכנסות ב-12 החודשים האחרונים"
        else:
            src_g = "צמיחת ההכנסות הצפויה בשנה הבאה (קונצנזוס)"
        gb = min(max(cg * R["growth_fade"], R["growth_min"]), R["growth_max"])
        gg = [round(gb * 0.5, 3), round(gb, 3), round(min(gb * 1.5, 0.35), 3)]
        g_note = f"צמיחת תזרים {gg[1]*100:.1f}% בשנה ל-5 שנים בבסיס ({gg[0]*100:.1f}%–{gg[2]*100:.1f}%): 60% מ{src_g}, {cg*100:.1f}% — כלל אחיד"
    sym = "$" if cur == "USD" else "₪" if cur == "ILS" else cur
    return {"kind": "dcf", "label": "היוון תזרים חופשי", "w": 2, "cur": cur,
            "p": {"fcf0": round(f / div, 1), "net_debt": round(nd, 1), "shares": round(sh / div, 3), "growth": gg, "wacc": ww, "tg": R["tg"]},
            "assume": [f"תזרים חופשי בסיס {f/div:,.0f} מיליון {sym}: 4 הרבעונים עד {asof} ({Y})",
                       f"חוב נטו {nd:,.0f} מיליון {sym} (חוב פחות מזומן); {sh/div:,.1f} מיליון מניות",
                       g_note,
                       f"שיעור היוון {w*100:.1f}% ({ww[0]*100:.1f}%–{ww[2]*100:.1f}%): תשואת אג״ח ממשלתי ל-10 שנים {rf*100:.2f}% + בטא {beta:.2f} × פרמיית סיכון {erp*100:.0f}% — כלל אחיד",
                       f"אחרי 5 השנים הצמיחה דועכת בהדרגה במשך 5 שנים ל-{R['tg']*100:.1f}% לטווח ארוך — הנחה"],
            "src": [[f"{Y} — תזרים מזומנים, מאזן ובטא ({TODAY})", f"https://finance.yahoo.com/quote/{t.ticker}/cash-flow/"]] + ([sh_src] if sh_src else [])}


def bank_method(model, info, site_px, is_il, rf):
    pb, roe = mult(info, "pb"), fin(info.get("returnOnEquity"))
    if not pb or not roe or roe <= 0:
        raise ValueError("אין מכפיל הון או תשואה על ההון")
    bvps = site_px / pb
    beta = min(max(fin(info.get("beta")) or 1.0, 0.8), 1.5)
    coe = round(rf + beta * (R["erp_il"] if is_il else R["erp_us"]), 3)
    g = R["bank_g"] if model == "bank" else R["insurer_g"]
    roes = [round(roe * 0.85, 4), round(roe, 4), round(roe * 1.1, 4)]
    return {"kind": "bank", "label": "מכפיל הון מוצדק", "w": 2, "cur": "site",
            "p": {"bvps": round(bvps, 4), "roe": roes, "coe": [round(coe - 0.01, 3), coe, round(coe + 0.01, 3)], "g": g},
            "assume": [f"הון למניה {bvps:.2f} (המחיר חלקי מכפיל ההון {pb:.2f}, {Y})",
                       f"תשואה על ההון {roe*100:.1f}% ב-12 החודשים האחרונים ({Y}); תרחיש נמוך ×0.85, גבוה ×1.1 — כלל אחיד",
                       f"מחיר ההון {coe*100:.1f}% (±1%): אג״ח ממשלתי ל-10 שנים {rf*100:.2f}% + בטא {beta:.2f} × פרמיית סיכון — כלל אחיד",
                       f"צמיחה לטווח ארוך {g*100:.1f}% — הנחה"],
            "src": [[f"{Y} — {info.get('symbol', '')} ({TODAY})", f"https://finance.yahoo.com/quote/{info.get('symbol', '')}/"]]}


def hist_method(t):
    try:
        v = json.loads((ROOT / "content" / "stocks" / f"{t}.json").read_text(encoding="utf-8")).get("val") or {}
    except Exception:  # noqa: BLE001
        return None
    m = v.get("metric") or ""
    key = "fpe" if "צפוי" in m else "pe" if "רווח" in m else "ps" if "מכירות" in m else "pb" if "הון" in m else None
    if not key or v.get("med") is None:
        return None
    if key == "pb":  # מכפיל הון נוכחי — מהמחיר והון למניה (יאהו)
        return {"kind": "hist", "label": f"{m} מול ההיסטוריה של החברה", "w": 1, "cur": "site", "_pb": True,
                "p": {"key": key, "min": v["min"], "med": v["med"], "max": v["max"]},
                "assume": [f"חציון {m} ב{v.get('period', 'שנים האחרונות')}: {v['med']} (טווח {v['min']}–{v['max']})",
                           "בסיס = המכפיל חוזר לחציון; נמוך/גבוה = באמצע הדרך לקצה הטווח"],
                "src": [[v.get("src") or "StockAnalysis — יחסים פיננסיים", "https://stockanalysis.com/"]]}
    return {"kind": "hist", "label": f"{m} מול ההיסטוריה של החברה", "w": 1, "cur": "site",
            "p": {"key": key, "min": v["min"], "med": v["med"], "max": v["max"]},
            "assume": [f"חציון {m} ב{v.get('period', 'שנים האחרונות')}: {v['med']} (טווח {v['min']}–{v['max']})",
                       "בסיס = המכפיל חוזר לחציון; נמוך/גבוה = באמצע הדרך לקצה הטווח. המכפיל הנוכחי מתעדכן בכל איסוף"],
            "src": [[v.get("src") or "StockAnalysis — יחסים פיננסיים", "https://stockanalysis.com/"]]}


def build(t, cfg, market, prices, rf_us, rf_il):
    is_il = market == "il"
    tk, info = yq(cfg["src"])
    site_px = prices[t]
    rf = rf_il if is_il else rf_us
    methods, errs = [], []
    try:
        if cfg["model"] in ("dcf", "cyclical"):
            methods.append(dcf_method(cfg["model"], tk, info, is_il, rf, cfg.get("shares"), cfg.get("growth")))
        elif cfg["model"] in ("bank", "insurer"):
            methods.append(bank_method(cfg["model"], info, site_px, is_il, rf))
    except Exception as e:  # noqa: BLE001
        errs.append(f"{cfg['model']}: {e}")
    # חברה דואלית בתל אביב שמדווחת בדולר — מכפילי יאהו של הסימול בת״א שגויים; המכפילים מהסימול בארה״ב (src)
    for pk, mk in (("peers", "metric"), ("peers2", "metric2")):
        if cfg.get(pk):
            try:
                methods.append(peers_method(cfg, info, site_px, cfg[mk], cfg[pk]))
            except Exception as e:  # noqa: BLE001
                errs.append(f"{pk}: {e}")
    if not is_il and cfg["model"] not in ("cyclical", "growth"):
        h = hist_method(t)
        if h:
            if h.pop("_pb", None):
                bk = next((m for m in methods if m["kind"] == "bank"), None)
                if not bk:
                    h = None
                else:
                    h["p"]["bvps"] = bk["p"]["bvps"]
            if h:
                methods.append(h)
    return {"t": t, "market": market, "model": cfg["model"], "built": TODAY, "asof": TODAY, "src_symbol": cfg["src"],
            "methods": methods}, errs


def main(argv=None):
    only = set(argv or sys.argv[1:])
    il = json.loads((ROOT / "data" / "israel.json").read_text(encoding="utf-8"))["tickers"]
    us = json.loads((ROOT / "data" / "stocks.json").read_text(encoding="utf-8"))["tickers"]
    mac = json.loads((ROOT / "data" / "israel_macro.json").read_text(encoding="utf-8"))["items"]
    rates = json.loads((ROOT / "data" / "rates.json").read_text(encoding="utf-8"))
    rf_us = next(c["y"] for c in rates["us"]["curve"] if c["col"] == "10 Yr") / 100
    rf_il = mac["il_10y"]["v"] / 100
    prices = {t: v["px"]["last"] for t, v in il.items()}
    prices.update({t: v["px"]["last"] for t, v in us.items()})
    out_dir = ROOT / "content" / "val"
    out_dir.mkdir(exist_ok=True)
    report = {}
    for market in ("il", "us"):
        for t, cfg in CFG[market].items():
            if cfg["model"] == "manual" or (only and t not in only):
                continue
            try:
                spec, errs = build(t, cfg, market, prices, rf_us, rf_il)
                if not spec["methods"]:
                    raise ValueError("; ".join(errs) or "אין שיטה")
                (out_dir / f"{t}.json").write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
                report[t] = ([m["kind"] for m in spec["methods"]], errs)
            except Exception as e:  # noqa: BLE001
                report[t] = ("FAIL", str(e)[:200])
    for t, v in report.items():
        print(t, v)


if __name__ == "__main__":
    main()
