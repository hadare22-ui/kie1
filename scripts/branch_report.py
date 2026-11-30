"""דוח בדיקה לענף (branch-test.yml) — מדפיס מה נאסף ומה חסר. זמני."""
import json
import pathlib

R = pathlib.Path(__file__).resolve().parent.parent


def load(p):
    try:
        return json.loads((R / p).read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return {"_err": str(e)}


st = load("data/status.json")
print("== status missing:", st.get("missing"))
ix = load("data/indices.json").get("items", {})
print("== indices:", {k: (v["px"]["last"], v.get("date")) for k, v in ix.items()})
print("== us_live:", load("data/rates.json").get("us_live"))
rs = load("data/research.json")
print("== research errors:", rs.get("errors"))
keys = ["targets", "ratings", "earnings", "val", "prof", "est", "ud", "ins", "fin", "sec", "news", "quant"]
for t, x in rs.get("tickers", {}).items():
    print(f"  {t}: missing={[k for k in keys if not x.get(k)]} val={x.get('val')}")
x = rs.get("tickers", {}).get("000660", {})
print("== 000660 earnings:", x.get("earnings"), "| ud_src:", x.get("ud_src"), "| ud:", (x.get("ud") or [])[:3], "| sec:", (x.get("sec") or [])[:3])
print("== ANT ins:", rs.get("tickers", {}).get("ANT", {}).get("ins"))
si = load("data/superinvestors.json")
print("== 13F errors:", si.get("errors"))
for f in si.get("funds", []):
    print(f"  {f.get('he')}: {f.get('period')} filed {f.get('filed')} filer {f.get('filer_cik')} stale={f.get('stale')} holdings={len(f.get('holdings', {}))}")
print("== 13F by ticker:", {t: len(v) for t, v in si.get("by_ticker", {}).items()})
mw = load("data/macro_world.json")
print("== macro errors:", mw.get("errors"), "| countries:", len(mw.get("countries", {})), "| calendar:", len(mw.get("calendar", [])))
pd = load("data/pages_draft.json")
print("== pages log:", pd.get("log"))
print("== bonds.global:", (pd.get("bonds") or {}).get("global"))
al = load("data/alerts.json")
print("== alerts:", len(al.get("items", [])), [a.get("text") for a in al.get("items", [])][:8])
print("== health:", load("data/health.json"))
cw = load("data/company_weekly.json")
print("== weekly errors:", cw.get("errors"), "| texts:", len(cw.get("texts", {})))
for t, x in list(cw.get("texts", {}).items())[:3]:
    print(f"  {t}: {x[:300]}")
log = pd.get("log") or {}
print("== pages rejected:", log.get("rejected"))
print("== pages errors:", log.get("errors"))
for k in ("regions", "macro", "sectors"):
    v = pd.get(k)
    print(f"== draft {k}:", json.dumps(v, ensure_ascii=False)[:900] if v else None)
