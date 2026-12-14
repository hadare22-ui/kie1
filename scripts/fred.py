"""FRED: הממשק הרשמי (api.stlouisfed.org, מפתח FRED_API_KEY) כשיש מפתח; אחרת קובץ ה-CSV הציבורי.
14.12.2026: ה-CSV הציבורי לא ענה משרתי GitHub כמה ימים ברצף (timeout בכל 5 הסדרות) — הממשק הרשמי יציב."""
import csv
import io
import json
import os
import urllib.parse
import urllib.request

UA = {"User-Agent": "Mozilla/5.0 (kie1 research collector)"}


def _get(url, timeout):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def rows(sid, since, timeout=45, get=_get):
    """רשימת (תאריך ISO, ערך כמחרוזת) מ-since ואילך. ערך חסר מסומן '.' (כמו ב-CSV)."""
    key = os.environ.get("FRED_API_KEY", "").strip()
    if key:
        q = urllib.parse.urlencode({"series_id": sid, "api_key": key, "file_type": "json", "observation_start": since})
        obs = json.loads(get("https://api.stlouisfed.org/fred/series/observations?" + q, timeout)).get("observations", [])
        return [(o.get("date", ""), o.get("value", ".")) for o in obs]
    txt = get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd={since}", timeout)
    out = []
    for r in csv.reader(io.StringIO(txt)):
        if len(r) >= 2 and r[0][:1].isdigit():
            out.append((r[0], r[1]))
    return out


def source():
    return "api" if os.environ.get("FRED_API_KEY", "").strip() else "csv"
