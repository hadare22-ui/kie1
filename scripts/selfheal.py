"""מסווג כשל לאחד משלושה סוגים — ומזה נקבע הטיפול האוטומטי (.github/workflows/self-heal.yml):
  account   — דורש פעולה של בעל החשבון (יתרה, הרשאה, טוקן). רק כאן נשלחת התראה.
  transient — תקלה חולפת (רשת, חסימה רגעית, שרת עמוס). ריצה חוזרת אחרי המתנה.
  code      — באג בקוד. סוכן מתקן, הבדיקה המלאה רצה, ואם ירוקה — התיקון נכנס.
שימוש: python3 scripts/selfheal.py <קובץ לוג>   → מדפיס את הסוג
"""
import re
import sys

ACCOUNT = [
    r"credit balance is too low", r"insufficient[_ ]credit", r"billing", r"invalid x-api-key", r"authentication_error",
    r"Bad credentials", r"HTTP 401", r"\b401 Unauthorized", r"Resource not accessible by integration",
    r"Authentication error \[code: 10000\]", r"Invalid API Token", r"API token .* (invalid|expired)",
    r"spending limit", r"minutes? (quota|limit)", r"exceeded .*actions", r"account (is )?(suspended|locked)",
    r"permission_error", r"rate limit exceeded for installation",
]
TRANSIENT = [
    r"\b429\b", r"Too Many Requests", r"timed? ?out", r"Timeout", r"Connection (reset|refused|aborted)", r"RemoteDisconnected",
    r"Temporary failure in name resolution", r"Name or service not known", r"\b50[234]\b", r"Bad Gateway", r"Service Unavailable",
    r"overloaded_error", r"\b529\b", r"SSL: ", r"EOF occurred", r"IncompleteRead", r"rejected because the remote contains work",
    r"cannot lock ref", r"failed to push some refs", r"YFRateLimitError", r"No price data found", r"possibly delisted",
]


def classify(text):
    t = text or ""
    if any(re.search(p, t, re.I) for p in ACCOUNT):
        return "account"
    # שגיאת קוד מובהקת גוברת על סימני רשת שמופיעים באותו לוג
    code_markers = re.search(r"Traceback \(most recent call last\)|SyntaxError|NameError|TypeError|KeyError|ValueError|"
                             r"AttributeError|IndexError|ZeroDivisionError|AssertionError|FAIL: null|VERIFY FAIL|LIVE FAIL", t)
    transient = any(re.search(p, t, re.I) for p in TRANSIENT)
    if transient and not (code_markers and not re.search(r"(urllib|http|socket|ssl|requests|yfinance)", t[-3000:], re.I)):
        return "transient"
    return "code"


if __name__ == "__main__":
    print(classify(open(sys.argv[1], encoding="utf-8", errors="replace").read() if len(sys.argv) > 1 else sys.stdin.read()))
