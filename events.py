"""
events.py - scheduled US data releases and Fed decisions, and what price did on those days.

Dates come from the Federal Reserve's FOMC calendar (decision day = second day of the meeting) and the
BLS release schedules (read from bls.gov on 2027-01-02). Before late 2025 the jobs report (NFP) uses the BLS rule
"third Friday after the week that contains the 12th", which can be a day off in holiday or shutdown months;
CPI dates are exact only from 2026 on. A file `events_extra.json` next to the server (same layout as EVENTS)
adds or replaces dates, so the list can be kept up to date without a new build.

What is measured is how much price MOVED on those days against a normal day, never which way it will go.
"""
import datetime
import json
import math
import os
from typing import Dict, List, Optional

FOMC = """2021-01-27 2021-03-17 2021-04-28 2021-06-16 2021-07-28 2021-09-22 2021-11-03 2021-12-15
2022-01-26 2022-03-16 2022-05-04 2022-06-15 2022-07-27 2022-09-21 2022-11-02 2022-12-14
2023-02-01 2023-03-22 2023-05-03 2023-06-14 2023-07-26 2023-09-20 2023-11-01 2023-12-13
2024-01-31 2024-03-20 2024-05-01 2024-06-12 2024-07-31 2024-09-18 2024-11-07 2024-12-18
2025-01-29 2025-03-19 2025-05-07 2025-06-18 2025-07-30 2025-09-17 2025-10-29 2025-12-10
2026-01-28 2026-03-18 2026-04-29 2026-06-17 2026-07-29 2026-09-16 2026-10-28 2026-12-09
2027-01-27 2027-03-17 2027-04-28 2027-06-09 2027-07-28 2027-09-15 2027-10-27 2027-12-08""".split()

CPI = """2026-01-13 2026-02-13 2026-03-11 2026-04-10 2026-05-12 2026-06-10 2026-07-14 2026-08-12 2026-09-11 2026-10-14 2026-11-10 2026-12-10
2027-01-13 2027-02-11 2027-03-10 2027-11-10 2027-12-10""".split()

NFP_EXACT = """2025-12-16 2026-01-09 2026-02-11 2026-03-06 2026-04-03 2026-05-08 2026-06-05 2026-07-02 2026-08-07 2026-09-04 2026-10-02 2026-11-06 2026-12-04
2027-01-08 2027-02-05 2027-03-05""".split()

NAMES = {"fomc": "Fed rate decision (FOMC)", "cpi": "US inflation report (CPI)", "nfp": "US jobs report (NFP)"}


def _nfp_rule(year: int, month: int) -> datetime.date:
    ref = datetime.date(year, month, 12)
    end = ref + datetime.timedelta(days=(5 - ref.weekday()) % 7)        # the Saturday that ends the week holding the 12th
    return end + datetime.timedelta(days=20)


def build_events(extra: Optional[Dict[str, List[str]]] = None) -> Dict[str, List[str]]:
    nfp = [_nfp_rule(y, m).isoformat() for y in range(2021, 2026) for m in range(1, 13) if (y, m) <= (2025, 8)] + NFP_EXACT      # the shutdown months of late 2025 are listed exactly below
    ev = {"fomc": list(FOMC), "cpi": list(CPI), "nfp": nfp}
    for k, v in (extra or {}).items():
        if k in ev and isinstance(v, list):
            ev[k] = sorted(set(ev[k]) | {str(x) for x in v})
    return {k: sorted(set(v)) for k, v in ev.items()}


def load_events(folder: Optional[str] = None) -> Dict[str, List[str]]:
    extra = None
    if folder:
        try:
            extra = json.load(open(os.path.join(folder, "events_extra.json")))
        except (OSError, ValueError):
            extra = None
    return build_events(extra)


def _day(ts: int) -> str:
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%d")


def _pct(v, q):
    v = sorted(v)
    if not v:
        return None
    pos = (len(v) - 1) * q / 100.0
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def study(candles, events: Dict[str, List[str]], price: Optional[float] = None, step: Optional[float] = None) -> dict:
    """For each kind of event: how wide the day's range was against a normal day, how often it was far wider, and the next day."""
    n = len(candles)
    if n < 60:
        return {"ok": False}
    rng = [(c[2] - c[3]) / c[1] if c[1] else 0.0 for c in candles]
    med = _pct(rng, 50) or 0.0
    idx = {_day(c[0]): i for i, c in enumerate(candles)}
    out = {"ok": True, "normal_range_pct": round(100 * med, 2), "kinds": {}}
    for kind, dates in events.items():
        rows = []
        for d in dates:
            i = idx.get(d)
            if i is None or i + 1 >= n or i < 1:
                continue
            c = candles[i]
            rows.append({"ratio": rng[i] / med if med else 0.0, "next": rng[i + 1] / med if med else 0.0,
                         "ret": c[4] / candles[i - 1][4] - 1, "range": rng[i]})
        if len(rows) < 5:
            out["kinds"][kind] = {"name": NAMES[kind], "cases": len(rows), "few": True}
            continue
        ratios = [r["ratio"] for r in rows]
        k = {"name": NAMES[kind], "cases": len(rows), "few": len(rows) < 12,
             "range_x": {"p50": round(_pct(ratios, 50), 2), "p75": round(_pct(ratios, 75), 2), "p90": round(_pct(ratios, 90), 2)},
             "wider_than_1_5x": round(sum(1 for r in ratios if r > 1.5) / len(rows), 2),
             "next_day_x": round(_pct([r["next"] for r in rows], 50), 2),
             "median_range_pct": round(100 * _pct([r["range"] for r in rows], 50), 2),
             "median_abs_move_pct": round(100 * _pct([abs(r["ret"]) for r in rows], 50), 2),
             "up_share": round(sum(1 for r in rows if r["ret"] > 0) / len(rows), 2)}
        if price and step and step > 0:
            k["range_steps"] = round(_pct([r["range"] for r in rows], 50) * price / step, 1)
            k["normal_range_steps"] = round(med * price / step, 1)
        out["kinds"][kind] = k
    return out


def upcoming(events: Dict[str, List[str]], today: str, days: int = 45) -> List[dict]:
    t0 = datetime.date.fromisoformat(today)
    rows = []
    for kind, dates in events.items():
        for d in dates:
            dd = datetime.date.fromisoformat(d)
            if 0 <= (dd - t0).days <= days:
                rows.append({"date": d, "kind": kind, "name": NAMES[kind], "in_days": (dd - t0).days})
    return sorted(rows, key=lambda r: r["date"])
