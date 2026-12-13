#!/usr/bin/env python3
"""Message Batches API (50% מהמחיר) לטקסטים לא דחופים: עמודי רקע, רגולציה, סיכומי חברות שבועיים.
ריצת הערב (23:30) מגישה Batch עם בדיוק אותם פרומפטים שריצת הבוקר הייתה שולחת (python3 scripts/ai_batch.py submit);
ריצת הבוקר (08:35) לא משנה דבר בקוד המודולים: ask() ב-auto_brief בודק כאן אם יש תוצאה מוכנה לאותו פרומפט (hash של ה-payload).
אין התאמה (הנתונים השתנו / חסר / שגיאה / פג תוקף) → קריאה סינכרונית רגילה. תוצאה שהתקבלה עוברת אצל הקורא את אותן בדיקות בדיוק;
נפסלה → הניסיון החוזר (פרומפט אחר) הוא קריאה סינכרונית. כיבוי מיידי: config/ai_schedule.json → "use_batch": false.
מצב: data/ai_batch.json."""
import hashlib
import json
import os
import pathlib
import sys
import threading
import datetime as dt

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
MAX_AGE_H = 36
PLAN = []
_LOCK = threading.Lock()
_RES = {"loaded": False, "by_hash": {}}


class BatchPlanned(RuntimeError):
    """ask() בשלב התכנון: הבקשה נרשמה ל-Batch ולא נשלחה."""


def state_path():
    return pathlib.Path(os.environ.get("AI_BATCH_FILE") or ROOT / "data/ai_batch.json")


def enabled():
    import ai_schedule
    return bool(ai_schedule.config().get("use_batch", False))


def planning():
    return os.environ.get("AI_BATCH_PLAN", "") == "1"


def payload_hash(payload):
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def plan(payload):
    with _LOCK:
        PLAN.append(payload)


def _read_state():
    try:
        return json.loads(state_path().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _write_state(obj):
    state_path().parent.mkdir(parents=True, exist_ok=True)
    state_path().write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def submit(key, payloads=None):
    """מגיש Batch מהבקשות שנרשמו. מחזיר את מספר הבקשות (0 = לא הוגש). קרדיט נגמר → CreditExhausted."""
    import auto_brief as B
    reqs, seen = [], {}
    for p in (PLAN if payloads is None else payloads):
        h = payload_hash(p)
        if h in seen:
            continue
        cid = "h" + h[:40]
        seen[h] = cid
        reqs.append({"custom_id": cid, "params": dict(p, thinking={"type": "disabled"})})
    if not reqs:
        return 0
    if B._CREDIT["out"]:
        raise B.CreditExhausted("API 400: " + B._CREDIT["msg"])
    res = B._http("/v1/messages/batches", key, {"requests": reqs})
    _write_state({"batch_id": res["id"], "submitted_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                  "count": len(reqs), "requests": {cid: h for h, cid in seen.items()}})
    return len(reqs)


def _load_results():
    """פעם אחת לכל תהליך: אם ה-Batch הסתיים — תוצאות שהצליחו, לפי hash של ה-payload."""
    _RES["loaded"] = True
    st = _read_state()
    if not st.get("batch_id"):
        return
    try:
        age = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(st["submitted_at"])
        if age > dt.timedelta(hours=MAX_AGE_H):
            return
        key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if not key:
            return
        import auto_brief as B
        info = B._http("/v1/messages/batches/" + st["batch_id"], key)
        if info.get("processing_status") != "ended":
            return
        raw = B._http("/v1/messages/batches/" + st["batch_id"] + "/results", key, raw=True)
        by_cid = st.get("requests", {})  # custom_id → hash
        for line in raw.decode("utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            res = r.get("result") or {}
            h = by_cid.get(r.get("custom_id"))
            if h and res.get("type") == "succeeded" and res.get("message"):
                _RES["by_hash"][h] = res["message"]
    except Exception as e:  # noqa: BLE001 — כל כשל: הכל נופל לקריאה סינכרונית
        print(f"ai_batch: results unavailable ({str(e)[:120]})", file=sys.stderr)


def lookup(payload):
    """תשובת Batch לפרומפט זהה (פעם אחת), או None."""
    if not enabled():
        return None
    with _LOCK:
        if not _RES["loaded"]:
            _load_results()
        msg = _RES["by_hash"].pop(payload_hash(payload), None)
    return dict(msg, _batch=True) if msg else None


def reset():  # לבדיקות
    PLAN.clear()
    _RES.update(loaded=False, by_hash={})


def run_plan(force=False):
    """שלב ההגשה בריצת הערב: מריץ את שלושת המודולים במצב תכנון (ask רושם ולא קורא), ומגיש."""
    import ai_schedule
    import auto_brief as B
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not enabled():
        print("ai_batch: use_batch=false — skip")
        return 0
    if not key:
        print("ai_batch: no API key — skip")
        return 0
    if ai_schedule.slot() != "evening" and not force:
        print("ai_batch: not an evening run — skip")
        return 0
    if B._CREDIT["out"]:
        print("ai_batch: credit exhausted — skip")
        return 0
    os.environ["AI_BATCH_PLAN"] = "1"
    os.environ["AI_RUN_SLOT"] = "morning"  # פותח את שערי המודל במודולים; ask לא קורא ל-API בשלב הזה
    draft = ROOT / "data/pages_draft.json"
    keep = draft.read_bytes() if draft.exists() else None
    import tempfile
    tmp = pathlib.Path(tempfile.mkdtemp())
    try:
        try:
            import auto_pages
            sys.argv = ["auto_pages.py", "--mode", "draft"]
            auto_pages.main()
        except Exception as e:  # noqa: BLE001
            print(f"ai_batch: pages plan failed: {e}", file=sys.stderr)
        finally:
            if keep is not None:
                draft.write_bytes(keep)
            elif draft.exists():
                draft.unlink()
        try:
            import collect_regulation
            collect_regulation.main(str(tmp / "reg.json"))
        except Exception as e:  # noqa: BLE001
            print(f"ai_batch: regulation plan failed: {e}", file=sys.stderr)
        try:
            import argparse
            import company_weekly
            company_weekly.OUT = tmp / "cw.json"
            company_weekly.main_portfolio(argparse.Namespace(force=False), company_weekly.dt.datetime.now(company_weekly.IL))
        except Exception as e:  # noqa: BLE001
            print(f"ai_batch: weekly plan failed: {e}", file=sys.stderr)
    finally:
        os.environ.pop("AI_BATCH_PLAN", None)
    try:
        n = submit(key)
    except B.CreditExhausted as e:
        print(f"ai_batch: credit exhausted — {str(e)[:120]}")
        return 0
    except Exception as e:  # noqa: BLE001 — כשל בהגשה לא מפיל את הריצה; הבוקר יעבוד סינכרונית
        print(f"ai_batch: submit failed: {str(e)[:200]}", file=sys.stderr)
        return 0
    print(f"ai_batch: submitted {n} requests")
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "submit":
        import ai_batch  # לא __main__: ask() ב-auto_brief מייבא את המודול בשמו, והרשימה PLAN חייבת להיות משותפת
        sys.exit(ai_batch.run_plan(force="--force" in sys.argv))
    print("usage: ai_batch.py submit [--force]")
