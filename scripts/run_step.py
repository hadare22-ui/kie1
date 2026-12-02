"""מריץ שלב באיסוף עם ניסיון חוזר, ורושם כשל שלא נפתר ב-.run_problems.json — לתיקון אוטומטי (self-heal).
אין יותר "כשל שקט": כל שלב שנכשל נרשם, והמערכת מטפלת בו (ניסיון חוזר, ואם צריך — סוכן שמתקן את הקוד).

שימוש:
  python3 scripts/run_step.py "שם השלב" -- python3 scripts/x.py ...            # שלב משני: לא עוצר את הריצה
  python3 scripts/run_step.py --critical "שם השלב" -- python3 scripts/y.py ...  # שלב קריטי: נכשל = הריצה נכשלת
"""
import datetime as dt
import json
import pathlib
import subprocess
import sys
import time

PROBLEMS = pathlib.Path(".run_problems.json")  # מחוץ ל-data/ — לא נשמר במאגר ולא עולה לאתר; מועבר לתיקון האוטומטי כ-artifact
WAITS = {False: (30,), True: (60, 120)}  # שניות בין ניסיונות: משני — ניסיון חוזר אחד; קריטי — שניים


def record(step, cmd, rc, tail):
    try:
        items = json.loads(PROBLEMS.read_text(encoding="utf-8")).get("items", []) if PROBLEMS.exists() else []
    except Exception:  # noqa: BLE001
        items = []
    items.append({"step": step, "cmd": " ".join(cmd), "rc": rc, "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                  "tail": tail[-4000:]})
    PROBLEMS.parent.mkdir(parents=True, exist_ok=True)
    PROBLEMS.write_text(json.dumps({"items": items}, ensure_ascii=False, indent=1), encoding="utf-8")


def main(argv):
    critical = "--critical" in argv
    argv = [a for a in argv if a != "--critical"]
    if "--" not in argv or argv.index("--") != 1:
        print("שימוש: run_step.py [--critical] \"שם\" -- פקודה ...", file=sys.stderr)
        return 2
    step, cmd = argv[0], argv[2:]
    waits = WAITS[critical]
    out = ""
    for i in range(len(waits) + 1):
        p = subprocess.run(cmd, capture_output=True, text=True)
        sys.stdout.write(p.stdout)
        sys.stderr.write(p.stderr)
        if p.returncode == 0:
            if i:
                print(f"::notice::{step}: הצליח בניסיון {i + 1}")
            return 0
        out = (p.stdout[-2000:] + "\n" + p.stderr[-6000:]).strip()
        if i < len(waits):
            print(f"::warning::{step}: נכשל (קוד {p.returncode}) — ניסיון חוזר בעוד {waits[i]} שניות")
            time.sleep(waits[i])
    record(step, cmd, p.returncode, out)
    print(f"::warning::{step}: נכשל גם אחרי ניסיון חוזר — נרשם לתיקון אוטומטי")
    return 1 if critical else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
