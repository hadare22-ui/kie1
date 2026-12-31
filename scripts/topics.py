#!/usr/bin/env python3
"""נושאים חמים בחדשות (המשתמש, 31.12.2026: "4" — קיבוץ הידיעות לנושאים, כמה מדברים על כל נושא לאורך זמן ואילו מניות בתיק קשורות).

בלי מודל: כל נושא מוגדר במילות מפתח (עברית ואנגלית) ב-THEMES. הספירה — מכל הפידים הפתוחים (data/feedpool.json, מאות ידיעות ביום,
ארה״ב, ישראל והון סיכון), כל קישור פעם אחת. הכותרות בעברית, הטון והמניות — מהחדשות המוסברות (data/hotnews*.json, data/company_news*.json).
ההיסטוריה (hist: יום → נושא → מספר ידיעות) נשמרת ומצטברת: המאגר שומר כשבועיים, וספירה של יום שכבר יצא מהמאגר לא נמחקת ולא יורדת.

פלט: data/topics.json. שימוש: python3 scripts/topics.py
"""
import datetime as dt
import json
import pathlib
import re
from collections import Counter, defaultdict

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = "data/topics.json"
DAYS = 30
HIST_DAYS = 400

AI = r"\bAI\b|artificial intelligence|בינה מלאכותית|\bGPU|LLM|OpenAI|Anthropic|אנתרופיק|אנת׳רופיק|Nvidia|אנבידיה"
# (מזהה, שם, הסבר, ביטוי שחייב להופיע, ביטוי נוסף שחייב להופיע (או None))
THEMES = [
    ("ai_capex", "השקעות הענק בבינה מלאכותית", "מרכזי נתונים, הוצאות ההון של ענקיות הענן ותשתית ה-AI",
     r"capex|capital expenditure|data ?cent(?:er|re)s?|hyperscaler|AI infrastructure|AI spending|gigawatt|מרכז(?:י)? (?:ה)?נתונים|הוצאות (?:ה)?הון|השקעות (?:ה)?הון|תשתי(?:ת|ות) (?:ה-?)?AI|ג׳יגה-?וואט|ג'יגה-?וואט", None),
    ("ai_models", "OpenAI, אנתרופיק ומודלי ה-AI", "חברות המודלים, המוצרים שלהן, ההכנסות והגיוסים",
     r"OpenAI|Anthropic|אנתרופיק|אנת׳רופיק|ChatGPT|\bClaude\b|Gemini|\bxAI\b|\bGrok\b|Mistral|DeepSeek|מודל(?:י)? (?:ה)?שפה", None),
    ("ai_chips", "שבבי AI והתחרות", "מעבדים גרפיים, שבבים ייעודיים והתחרות בין יצרניות השבבים",
     r"\bGPUs?\b|accelerator|\bASICs?\b|\bTPUs?\b|Blackwell|Rubin|AI chips?|custom chips?|Nvidia|אנבידיה|\bAMD\b|Broadcom|ברודקום|Marvell|מרוול|TSMC|טי-אס-אם-סי|שבב(?:י)? (?:ה-?)?AI|מעבד(?:ים)? גרפי", None),
    ("memory", "מחזור הזיכרון", "מחירי DRAM ו-NAND, זיכרון HBM ויצרניות הזיכרון",
     r"\bHBM\d?\b|\bDRAM\b|\bNAND\b|memory chips?|memory prices|Micron|מיקרון|SK ?hynix|הייניקס|Sandisk|סאנדיסק|שבבי זיכרון|מחירי (?:ה)?זיכרון|יצרני(?:ות)? (?:ה)?זיכרון", None),
    ("chips_export", "מגבלות יצוא שבבים וסין", "הגבלות היצוא האמריקאיות, חוק השבבים והתגובה של סין",
     r"export controls?|export ban|export restrictions?|chip ban|entity list|Chips Act|\bH20\b|\bH200\b|מגבלות (?:ה)?יצוא|הגבלות (?:ה)?יצוא|איסור (?:ה)?יצוא|חוק השבבים|הרשימה השחורה", None),
    ("tariffs", "מכסים וסחר", "מכסים, מלחמות סחר והסכמי סחר",
     r"tariffs?|trade war|trade deal|trade talks|import dut(?:y|ies)|מכס(?:ים)?\b|מלחמת (?:ה)?סחר|הסכם (?:ה)?סחר|שיחות (?:ה)?סחר", None),
    ("fed_rates", "ריבית ואינפלציה", "החלטות הריבית, האינפלציה ותשואות האג״ח",
     r"\bFed\b|FOMC|Federal Reserve|Powell|rate cuts?|rate hikes?|interest rates?|inflation|\bCPI\b|\bPCE\b|Treasury yields?|הפדרל ריזרב|הפד\b|פאוול|הורדת (?:ה)?ריבית|העלאת (?:ה)?ריבית|אינפלציה|תשואות (?:ה)?אג״ח|תשואות (?:ה)?אג\"ח", None),
    ("power", "חשמל ואנרגיה ל-AI", "ביקוש החשמל של מרכזי הנתונים, גרעין, גז ותאי דלק",
     r"power grid|electricity|power demand|nuclear|\bSMRs?\b|fuel cells?|natural gas|utilit(?:y|ies)|Constellation|Bloom Energy|Vertiv|רשת (?:ה)?חשמל|ביקוש (?:ל)?חשמל|צריכת (?:ה)?חשמל|גרעינ|תאי דלק|גז טבעי|ורטיב|בלום אנרג", None),
    ("ai_credit", "חוב, מימון וחשש מבועה ב-AI", "איך ממומן מירוץ ה-AI: הלוואות, אג״ח, ערבויות, וחשש מבועה",
     r"bubble|credit|debt|bonds?\b|borrow|financing|backstop|loan|בועה|אשראי|חוב\b|אג״ח|הלווא|ללוות|מימון|ערבו", AI),
    ("crypto", "קריפטו", "ביטקוין, מטבעות יציבים ומניות הקריפטו",
     r"bitcoin|ביטקוין|crypto|קריפטו|stablecoins?|מטבע(?:ות)? יציב|ethereum|את׳ריום|Coinbase|קוינבייס", None),
    ("ipo_vc", "הנפקות וגיוסים", "הנפקות לציבור, סבבי גיוס ושווי של חברות פרטיות",
     r"\bIPOs?\b|initial public offering|goes public|going public|raises \$|funding round|Series [A-F]\b|valuation of|הנפקה|הנפקות|הנפקת|גייסה|גיוס של|סבב גיוס|לפי שווי|בשווי של", None),
    ("quantum", "מחשוב קוונטי", "חברות המחשוב הקוונטי והפריצות בתחום",
     r"quantum|קוונט", None),
    ("autonomy", "רכב אוטונומי ורובוטיקה", "רובוטקסי, רכב חשמלי, רובוטים ורחפנים",
     r"robotaxi|self-driving|autonomous|Waymo|humanoid|robotics?|\bEVs?\b|electric vehicles?|Tesla|טסלה|רובוטקסי|אוטונומי|רובוט|רכב חשמלי|רחפנ", None),
    ("geopolitics", "גיאופוליטיקה וביטחון", "מלחמות, סין-טייוואן, איראן ותקציבי ביטחון",
     r"\bwar\b|military|defen[cs]e|Ukraine|Russia|Iran|Taiwan|missile|ceasefire|sanctions|מלחמה|צבא|ביטחון|אוקראינה|רוסיה|איראן|טייוואן|טילים|הפסקת אש|סנקציות", None),
    ("fintech", "פינטק ומסחר קמעונאי", "בנקאות דיגיטלית, אפליקציות מסחר ושווקי תחזיות",
     r"fintech|SoFi|Robinhood|prediction markets?|neobank|retail traders?|retail investors?|פינטק|סופי\b|רובינהוד|שווקי תחזיות|משקיעים פרטיים|הבנקאות הדיגיטלית", None),
    ("il_economy", "כלכלת ישראל", "בנק ישראל, השקל, התקציב והבורסה בתל אביב",
     r"Bank of Israel|shekel|Tel Aviv Stock|TASE|בנק ישראל|הנגיד|השקל|שקל-דולר|ת״א[- ]?35|ת\"א[- ]?35|תקציב (?:ה)?מדינה|תקציב 2027|מע״מ|רשות המסים|בורסת תל אביב", None),
]
HEB = re.compile(r"[\u05d0-\u05ea]")


def _bound(pat):
    """31.12: מילה עברית תופסת רק בתחילת מילה (עם עד שתי אותיות שימוש) — "צבא" תפס את "קצבאות", "מכסים" את "המכסים על פירות"."""
    alts, depth, cur = [], 0, ""
    for ch in pat:  # פיצול לחלופות ברמה העליונה בלבד
        depth += ch == "("
        depth -= ch == ")"
        if ch == "|" and depth == 0:
            alts.append(cur)
            cur = ""
        else:
            cur += ch
    alts.append(cur)
    return "|".join(r"(?<![\u05d0-\u05ea])[והבלמשכ]{0,2}(?:" + a + ")" if HEB.search(a) else a for a in alts)


RX = [(i, he, desc, re.compile(_bound(a), re.I), re.compile(_bound(b), re.I) if b else None) for i, he, desc, a, b in THEMES]


def load(p, default=None):
    try:
        return json.loads((ROOT / p).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {} if default is None else default


def match(text):
    return [i for i, _, _, a, b in RX if a.search(text or "") and (b is None or b.search(text or ""))]


def iso(ddmmyyyy):
    try:
        return dt.datetime.strptime(ddmmyyyy, "%d.%m.%Y").date().isoformat()
    except (TypeError, ValueError):
        return None


def explained(portfolio):
    """ידיעות מוסברות בעברית: (תאריך iso, כותרת בעברית, קישור, מקור, טון, מניות מהתיק, טקסט לזיהוי)."""
    out = []
    for f in ("data/hotnews.json", "data/hotnews_il.json", "data/hotnews_vc.json"):
        for day in load(f).get("days", []):
            d = iso(day.get("date"))
            for it in day.get("items", []):
                he = it.get("title_he") or (it.get("title") if it.get("he") else "")
                if not he:
                    continue
                ts = [x.get("t") for x in it.get("tickers") or [] if isinstance(x, dict) and x.get("t") in portfolio]
                out.append((d, he, it.get("link", ""), it.get("src", ""), "", ts,
                            " ".join([it.get("title", ""), he, it.get("what") or ""])))
    for f in ("data/company_news.json", "data/company_news_il.json"):
        for t, v in (load(f).get("tickers") or {}).items():
            for kind in ("direct", "related"):
                for r in v.get(kind) or []:
                    if not isinstance(r, list) or len(r) < 9:
                        continue
                    ts = [t] if kind == "direct" and t in portfolio else []
                    out.append((iso(r[0]), r[1], r[6], r[5], r[3] if kind == "direct" else "", ts, " ".join([r[1], r[8] or "", r[2] or ""])))
    return [x for x in out if x[0]]


def build(now=None):
    now = now or dt.datetime.now(dt.timezone(dt.timedelta(hours=2)))
    today = now.date()
    portfolio = set(load("content/site/meta.json").get("portfolio", []))
    prev = load(OUT)
    hist = defaultdict(dict, {d: dict(v) for d, v in (prev.get("hist") or {}).items()})

    # 1. ספירה מכל הפידים (כל קישור פעם אחת)
    seen, cnt, tot = set(), defaultdict(Counter), Counter()
    for it in load("data/feedpool.json").get("items", []):
        link, d = it.get("link"), str(it.get("t", ""))[:10]
        if not link or link in seen or not d:
            continue
        seen.add(link)
        tot[d] += 1
        for th in match(" ".join([it.get("title", ""), it.get("desc", "")])):
            cnt[d][th] += 1
    for d, c in cnt.items():  # מצטבר: ספירה לא יורדת כשידיעות יוצאות מהמאגר
        for th, n in c.items():
            hist[d][th] = max(hist[d].get(th, 0), n)
    for d, n in tot.items():  # כמה ידיעות נספרו באותו יום בכלל — כדי להשוות שבועות לפי חלק מכלל החדשות, לא לפי מספר
        hist[d]["_all"] = max(hist[d].get("_all", 0), n)
    cut = (today - dt.timedelta(days=HIST_DAYS)).isoformat()
    hist = {d: v for d, v in sorted(hist.items()) if d >= cut}

    # 2. כותרות, טון ומניות מהחדשות המוסברות
    ex = explained(portfolio)
    heads, tone, tick = defaultdict(list), defaultdict(Counter), defaultdict(Counter)
    since30 = (today - dt.timedelta(days=DAYS)).isoformat()
    hseen = set()
    for d, he, link, src, tn, ts, txt in sorted(ex, key=lambda x: x[0], reverse=True):
        if d < since30:
            continue
        for th in match(txt):
            if tn in ("pos", "neg", "neu"):
                tone[th][tn] += 1
            for t in ts:
                tick[th][t] += 1
            if (th, link) not in hseen and len(heads[th]) < 5:
                hseen.add((th, link))
                heads[th].append([d, he, link, src])

    days = [(today - dt.timedelta(days=k)).isoformat() for k in range(DAYS - 1, -1, -1)]
    all_ = [hist.get(d, {}).get("_all", 0) for d in days]
    themes = []
    for i, he, desc, _, _ in RX:
        series = [[d, hist.get(d, {}).get(i, 0), hist[d]["_all"]] for d in days if hist.get(d, {}).get("_all", 0) >= 50]  # רק ימים שנספרו (המאגר התחיל ב-17.12)
        cnt_d = [hist.get(d, {}).get(i, 0) for d in days]
        n7 = sum(cnt_d[-7:])
        p7 = sum(cnt_d[-14:-7])
        # השוואה הוגנת: חלק הנושא מכלל הידיעות, ורק כשבשבוע הקודם נספרו לפחות 60% מכמות הידיעות של השבוע (המאגר התחיל ב-17.12 עם מעט פידים)
        a7, ap7 = sum(all_[-7:]), sum(all_[-14:-7])
        fair = ap7 >= 0.6 * a7 and a7 and p7 >= 5
        chg = round(((n7 / a7) / (p7 / ap7) - 1) * 100) if fair else None
        themes.append({"id": i, "he": he, "desc": desc, "n7": n7, "p7": p7 if fair else None, "share": round(100 * n7 / a7, 1) if a7 else None,
                       "chg": chg, "days": series,
                       "tone": dict(tone[i]), "tickers": tick[i].most_common(8), "heads": heads[i]})
    themes.sort(key=lambda x: -x["n7"])
    return {"generated": now.isoformat(timespec="minutes"), "window": DAYS, "items_counted": len(seen),
            "themes": themes, "hist": hist}


def main():
    out = build()
    (ROOT / OUT).write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print({t["id"]: t["n7"] for t in out["themes"]}, "items", out["items_counted"])


if __name__ == "__main__":
    main()
