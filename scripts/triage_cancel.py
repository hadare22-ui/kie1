#!/usr/bin/env python3
"""החלטה על ריצת collect-data שבוטלה (נקרא מ-self-heal.yml; בלי רשת, כדי שאפשר לבדוק אותו).

ביטול בלי ריצה חדשה יותר = חריגה מ-timeout-minutes — האיסוף לא רץ ויש לחזור עליו.
ביטול כשיש ריצה חדשה יותר = concurrency החליף אותה — מתעלמים.
בלם: לכל היותר איסוף חוזר אחד (dispatch) ב-6 השעות האחרונות; ביטול נוסף אחריו = התראה.

שימוש: triage_cancel.py <run_id> <runs.json> [עכשיו ISO]
  runs.json: רשימת {id, created_at, event} של ריצות collect-data האחרונות (כל סטטוס).
פלט: redispatch | limit | ignore
"""
import datetime as dt
import json
import sys

BRAKE_HOURS = 6


def _t(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def decide(run_id, runs, now):
    me = next((r for r in runs if str(r["id"]) == str(run_id)), None)
    if me is None:
        return "ignore"
    mine = _t(me["created_at"])
    if any(str(r["id"]) != str(run_id) and _t(r["created_at"]) > mine for r in runs):
        return "ignore"  # הוחלפה בריצה חדשה יותר (concurrency)
    since = now - dt.timedelta(hours=BRAKE_HOURS)
    if any(r.get("event") == "workflow_dispatch" and _t(r["created_at"]) >= since for r in runs):
        return "limit"
    return "redispatch"


if __name__ == "__main__":
    rid, path = sys.argv[1], sys.argv[2]
    now = _t(sys.argv[3]) if len(sys.argv) > 3 else dt.datetime.now(dt.timezone.utc)
    print(decide(rid, json.load(open(path, encoding="utf-8")), now))
