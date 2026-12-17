"""Compare query results, not SQL text: different SQL can be equally right."""

import math
import re
from datetime import date, datetime
from decimal import Decimal
from itertools import permutations


def norm(v):
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float, Decimal)):
        return float(v)
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    text = str(v).strip()
    # agents often write numbers as text: "1.27", "1,375,000.00", "4482511.8 AED"
    number = re.fullmatch(r"(-?\d[\d,]*(?:\.\d+)?)(?: (?:USD|GBP|EUR|INR|AED))?", text)
    return float(number[1].replace(",", "")) if number else text


def same(a, b):
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=1e-6, abs_tol=0.01)
    return a == b


def key(row):
    return tuple((v is None, isinstance(v, float), round(v, 1) if isinstance(v, float) else str(v))
                 for v in row)


def rows_equal(gold, pred, ordered):
    if not ordered:
        gold, pred = sorted(gold, key=key), sorted(pred, key=key)
    return all(all(same(x, y) for x, y in zip(g, p)) for g, p in zip(gold, pred))


def match(gold, pred, ordered=False):
    """True if pred holds the gold rows. Column order and extra columns are ignored."""
    if len(gold) != len(pred):
        return False
    if not gold:
        return True
    gold = [tuple(norm(v) for v in r) for r in gold]
    pred = [tuple(norm(v) for v in r) for r in pred]
    width = len(gold[0])
    if len(pred[0]) < width or len(pred[0]) > 8:
        return False
    return any(rows_equal(gold, [tuple(r[i] for i in cols) for r in pred], ordered)
               for cols in permutations(range(len(pred[0])), width))
