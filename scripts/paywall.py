"""חומת תשלום: התאמה לפי מארח (host) ולא לפי תת-מחרוזת — "ft" לא יתאים ל-microsoft.com.
הרשימה: config/sources.json → paywall. רשומה בלי נקודה ("tipranks") מתאימה לתווית שלמה במארח: tipranks.com, www.tipranks.com."""
import json
import pathlib
import re
import urllib.parse

_SRC = json.loads((pathlib.Path(__file__).resolve().parent.parent / "config" / "sources.json").read_text(encoding="utf-8"))
NAMES = [x.lower() for x in _SRC.get("paywall", [])]


def collapse(x):
    return re.sub(r"[\s\-_.]", "", x.lower())


# רשומות לועזיות מקובצות לפי מארח ("seeking alpha" → seekingalpha)
DOMAINS = sorted({collapse(x) for x in NAMES if re.fullmatch(r"[a-z .\-]+", x)})


def host_of(link):
    h = urllib.parse.urlparse(link or "").hostname or ""
    return h.lower().rstrip(".")


def host_match(host, d):
    return host == d or host.endswith("." + d) or host.startswith(d + ".") or ("." + d + ".") in host


def host_pay(link):
    h = host_of(link)
    return bool(h) and any(host_match(h, d) for d in DOMAINS)
