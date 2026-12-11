"""JSON בטוח לדפדפן: NaN/Infinity אינם JSON תקין — הדפדפן נכשל בקובץ כולו (11.12: "ex":NaN העלים את הערכת השווי מכל עמודי המניות)."""
import json
import math


def clean(o):
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    return o


def dumps(o, **kw):
    return json.dumps(clean(o), allow_nan=False, **kw)
