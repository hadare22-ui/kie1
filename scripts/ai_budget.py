"""מד עלות ותקרה חודשית לקריאות המודל (המשתמש, 22.12.2026: "אני לא רוצה להוציא יותר שקל").

כל קריאה מוצלחת נרשמת ב-data/ai_spend.json לפי חודש ולפי סקריפט, לפי המחירון ב-config/ai_budget.json.
כשסך החודש מגיע לתקרה — הקריאות הבאות נחסמות (CreditExhausted): הטקסטים האחרונים נשארים באתר עד תחילת החודש הבא,
ו-capped נרשם בקובץ כדי ששומר האיסוף ישלח עדכון.
"""
import datetime as dt
import json
import os
import pathlib
import sys
import threading
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent.parent
CFG = ROOT / "config/ai_budget.json"
SPEND = ROOT / os.environ.get("AI_SPEND_FILE", "data/ai_spend.json")
TZ = ZoneInfo("Asia/Jerusalem")
_LOCK = threading.Lock()


def cfg():
    try:
        return json.loads(CFG.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"monthly_usd": 10, "prices": {}}


def _load():
    try:
        return json.loads(SPEND.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"months": {}}


def month(now=None):
    return (now or dt.datetime.now(TZ)).strftime("%Y-%m")


def price(model):
    P = cfg().get("prices", {})
    for k in sorted(P, key=len, reverse=True):  # ההתאמה הארוכה ביותר (claude-haiku-5-5 לפני claude-haiku)
        if str(model).startswith(k):
            return P[k]
    return P.get("default", {"in": 2, "out": 10, "cache_read": 0.2, "cache_write": 2.5})  # לא מוכר — מחיר גבוה, לא להמעיט


def cost(model, usage):
    p, u = price(model), usage or {}
    inp = u.get("input_tokens", 0)
    if p.get("long_from") and inp + u.get("cache_read_input_tokens", 0) > p["long_from"]:
        p = dict(p, **p.get("long", {}))
    c = (inp * p.get("in", 0) + u.get("output_tokens", 0) * p.get("out", 0)
         + u.get("cache_read_input_tokens", 0) * p.get("cache_read", 0)
         + u.get("cache_creation_input_tokens", 0) * p.get("cache_write", 0)) / 1e6
    return c * (0.5 if u.get("batch") else 1)


def spent(now=None):
    return float(_load().get("months", {}).get(month(now), {}).get("usd", 0))


def over(now=None):
    lim = float(cfg().get("monthly_usd") or 0)
    return lim > 0 and spent(now) >= lim


def record(model, usage, now=None):
    """רישום קריאה; מחזיר את העלות. כשהסך עובר את התקרה — נרשם capped (פעם אחת בחודש)."""
    now = now or dt.datetime.now(TZ)
    c = cost(model, usage)
    who = pathlib.Path(sys.argv[0]).stem or "?"
    with _LOCK:
        d = _load()
        m = d.setdefault("months", {}).setdefault(month(now), {"usd": 0, "calls": 0, "by": {}})
        m["usd"] = round(m["usd"] + c, 6)
        m["calls"] += 1
        b = m["by"].setdefault(who, {"usd": 0, "calls": 0})
        b["usd"] = round(b["usd"] + c, 6)
        b["calls"] += 1
        lim = float(cfg().get("monthly_usd") or 0)
        if lim > 0 and m["usd"] >= lim and not m.get("capped"):
            m["capped"] = now.isoformat(timespec="minutes")
        d["limit_usd"] = lim
        d["updated"] = now.isoformat(timespec="minutes")
        d["months"] = dict(sorted(d["months"].items())[-13:])  # שנה אחורה
        SPEND.parent.mkdir(parents=True, exist_ok=True)
        SPEND.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return c


if __name__ == "__main__":
    d = _load()
    m = d.get("months", {}).get(month(), {})
    print(json.dumps({"month": month(), "usd": round(m.get("usd", 0), 4), "limit": cfg().get("monthly_usd"),
                      "capped": m.get("capped"), "by": m.get("by", {})}, ensure_ascii=False, indent=1))
