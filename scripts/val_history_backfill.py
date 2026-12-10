"""בנייה חד-פעמית של היסטוריית ההערכה והמעקב מתוך היסטוריית git. רצה רק כשהקובץ עדיין לא קיים; קובץ קיים לא נוגעים בו.

  python3 scripts/val_history_backfill.py [--dry-run] [--out DIR]

היסטוריה: מכל גרסה של data/valuation.json — הגרסה האחרונה בכל יום (שעון ישראל); פורמט חדש (fair סקלרי), או ישן שבו fair הוא שלושה תרחישים (נלקח הבסיס).
מעקב בתים: כל הגרסאות של content/val/analysts.json — כל הערה שהופיעה אי פעם, גם אם הוסרה מאוחר יותר."""
import datetime as dt
import json
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import val_history as H  # noqa: E402

ROOT = H.ROOT


def git(*args):
    return subprocess.check_output(["git", *args], cwd=str(ROOT), stderr=subprocess.DEVNULL)


def versions(path):
    """[(sha, commit_iso, parsed_json)] מהישן לחדש; גרסה שלא מתפענחת מדולגת."""
    try:
        shas = git("log", "--reverse", "--format=%H %cI", "--", path).decode().split("\n")
    except (subprocess.CalledProcessError, OSError):
        return []
    out = []
    for ln in shas:
        if not ln.strip():
            continue
        sha, ci = ln.split(" ", 1)
        try:
            out.append((sha, ci, json.loads(git("show", "%s:%s" % (sha, path)))))
        except (subprocess.CalledProcessError, ValueError, OSError):
            continue
    return out


def _ts(s):
    try:
        t = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)).timestamp()
    except ValueError:
        return 0.0


def build_history(vers):
    """vers: [(sha, commit_iso, valuation_json)] → {'version':1,'tickers':{T:[points]}} — הגרסה האחרונה בכל יום."""
    by_day = {}
    for _sha, ci, v in vers:
        if not isinstance(v, dict) or not isinstance(v.get("items"), dict):
            continue
        gen = v.get("generated") or ci
        day = H.il_day(gen) or H.il_day(ci)
        if not day:
            continue
        key = _ts(gen) or _ts(ci)
        if day not in by_day or key >= by_day[day][0]:
            by_day[day] = (key, v)
    hist = {"version": 1, "tickers": {}}
    for day in sorted(by_day):
        for t, it in by_day[day][1]["items"].items():
            pt = H.point_from_item(it, day, allow_list=True, mv=H.MV if by_day[day][1].get("version") == 3 and not isinstance(it.get("fair"), list) else 1)
            if pt:
                hist["tickers"].setdefault(t, []).append(pt)
    return hist


def build_track(vers, hist, closes, items=None):
    track = {"version": 1, "notes": {}}
    for _sha, ci, a in vers:
        if isinstance(a, dict):
            H.update_track(track, a, items or {}, closes, hist, H.il_day(ci) or ci[:10])
    return track


def main():
    dry = "--dry-run" in sys.argv
    out = pathlib.Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else ROOT / "data"
    hp, tp = out / "val_history.json", out / "house_track.json"
    rc = 0
    hist = None
    if hp.exists():
        print("val_history.json כבר קיים — לא נוגעים")
        hist = H.load_opt(hp)
    else:
        hist = build_history(versions("data/valuation.json"))
        print("ימים לכל מניה:", {t: len(s) for t, s in hist["tickers"].items()})
        if not dry:
            H.atomic_write(hp, hist)
    if tp.exists():
        print("house_track.json כבר קיים — לא נוגעים")
    else:
        now = dt.datetime.now(H.IL).date()
        closes = H.candle_closes((H.load_opt(ROOT / "data" / "stocks.json", {}) or {}).get("tickers"), now)
        closes.update(H.candle_closes((H.load_opt(ROOT / "data" / "israel.json", {}) or {}).get("tickers"), now))
        items = (H.load_opt(ROOT / "data" / "valuation.json", {}) or {}).get("items")
        track = build_track(versions("content/val/analysts.json"), hist, closes, items)
        print("הערות בתים:", len(track["notes"]))
        if not dry:
            H.atomic_write(tp, track)
    return rc


if __name__ == "__main__":
    sys.exit(main())
