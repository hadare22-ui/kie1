#!/usr/bin/env python3
"""מצב הקרדיטים ב-API של Anthropic: data/api_credit.json = {"ok": false|true, "at": ..., "msg": ...}.
נכתב ע"י scripts/auto_brief.py (ask) כשהשגיאה "credit balance is too low", ומתנקה בקריאה המוצלחת הבאה.
qa_check מציג ממנו פריט "חשוב"; collect-data מעביר אותו לנתיב ההתראות הקיים (self-heal → issue) דרך:
  python3 scripts/api_credit.py --report   (רושם ב-.run_problems.json כשהמצב נכשל בשלוש השעות האחרונות)"""
import datetime as dt
import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
MSG_CRIT = "נגמרו הקרדיטים ב-API של Anthropic — הטקסטים באתר לא מתעדכנים"
NEEDLE = "credit balance is too low"


def path():
    return pathlib.Path(os.environ.get("API_CREDIT_FILE") or ROOT / "data/api_credit.json")


def read():
    try:
        return json.loads(path().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _write(obj):
    try:
        path().parent.mkdir(parents=True, exist_ok=True)
        path().write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:  # noqa: BLE001 — כשל בכתיבת הסימון לא מפיל את הריצה
        pass


def mark_out(msg=""):
    _write({"ok": False, "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "msg": str(msg)[:300]})


def mark_ok():
    """מנקה סימון קודם (רק אם היה כשל) — קריאה מוצלחת הוכיחה שהיתרה חזרה."""
    if read().get("ok") is False:
        _write({"ok": True, "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "msg": ""})


def is_out():
    return read().get("ok") is False


def report(now=None, hours=3):
    """רושם ב-.run_problems.json כשל "מפתח" שמסווג כ-account → issue עם אזכור. מחזיר True אם נרשם."""
    st = read()
    if st.get("ok") is not False:
        return False
    try:
        age = ((now or dt.datetime.now(dt.timezone.utc)) - dt.datetime.fromisoformat(st["at"])).total_seconds() / 3600
    except Exception:  # noqa: BLE001
        age = 0
    if age > hours:
        return False
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import run_step
    run_step.record("קרדיטים ב-API של Anthropic", ["api_credit"], 1, f"API 400: Your {NEEDLE} — {st.get('msg', '')}")
    return True


if __name__ == "__main__":
    if "--report" in sys.argv:
        print("נרשם להתראה" if report() else "אין התראה")
