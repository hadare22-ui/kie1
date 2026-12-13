#!/usr/bin/env python3
"""תדירות קריאות המודל (config/ai_schedule.json) — משנה רק מתי המודל נקרא, לא מה נשלח אליו.
שעה וריצה נקבעות לפי שעון ישראל (Asia/Jerusalem), כולל שעון קיץ.
עקיפות בסביבה: AI_NEWS_EVERY_H (מספר), AI_NEWS_ALWAYS=1 (ריצת collect-data), AI_RUN_SLOT=morning|evening (לבדיקות ו-CI)."""
import datetime as dt
import json
import os
import pathlib
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent.parent
IL = ZoneInfo("Asia/Jerusalem")
DEFAULTS = {"news_every_h": 3, "brief_runs": ["morning"], "pages_runs": ["morning"], "regulation_runs": ["morning"],
            "morning_from": 5, "morning_to": 16, "use_batch": False, "prompt_cache": True}


def config(root=None):
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(((root or ROOT) / "config/ai_schedule.json").read_text(encoding="utf-8")))
    except Exception:  # noqa: BLE001 — קובץ חסר/שבור: ברירות המחדל
        pass
    return cfg


def il_now():
    return dt.datetime.now(IL)


def news_every_h(cfg=None):
    raw = os.environ.get("AI_NEWS_EVERY_H", "").strip()
    try:
        n = int(raw) if raw else int((cfg or config()).get("news_every_h", 3))
    except (TypeError, ValueError):
        n = 3
    return max(1, n)


def slot(now=None, cfg=None):
    """'morning' / 'evening' לריצת collect-data לפי שעון ישראל."""
    forced = os.environ.get("AI_RUN_SLOT", "").strip().lower()
    if forced in ("morning", "evening"):
        return forced
    cfg = cfg or config()
    h = (now or il_now()).astimezone(IL).hour
    return "morning" if cfg["morning_from"] <= h < cfg["morning_to"] else "evening"


def run_allowed(kind, now=None, cfg=None):
    """kind: brief | pages | regulation — האם הריצה הזו (בוקר/ערב) רשאית לקרוא למודל."""
    cfg = cfg or config()
    return slot(now, cfg) in cfg.get(f"{kind}_runs", ["morning"])


def news_model_allowed(now=None, cfg=None):
    """האם ריצת חדשות זו רשאית לקרוא למודל: ריצת collect-data (AI_NEWS_ALWAYS) תמיד; אחרת רק כששעה בישראל מתחלקת ב-news_every_h."""
    if os.environ.get("AI_NEWS_ALWAYS", "").strip() in ("1", "true", "yes"):
        return True
    every = news_every_h(cfg)
    return every <= 1 or (now or il_now()).astimezone(IL).hour % every == 0
