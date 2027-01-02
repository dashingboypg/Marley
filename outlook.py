"""
outlook.py - "what happened before", for the Outlook screen.

Nothing here predicts. Every number is a count over past daily candles, with the number of cases behind it:

  similar past days   days whose volatility, last-7-day move and distance below the 30-day high were closest
                      to today's (at least 5 days apart, so one episode is not counted many times), and what
                      followed them over 7, 30 and 90 days: the spread of the return, the deepest dip,
                      the chance of touching the Bottom, of falling 5 / 10 / 20 / 30 %, against all days
  support / resistance  price zones where swing highs and lows piled up, with how often price held or broke
  ranges              how wide the 30-day range usually was, and what came after it
  Bollinger / NW      what followed a touch of the lower / upper band, against a normal day
                      (the Nadaraya-Watson envelope here uses only candles up to each day: it never repaints)
  gaps                how far the open jumped from the previous close, in grid steps
  stress test         the worst past falls applied to today's price and the user's grid
  best step           the step that would have returned most on the last 90 days of 1 hour candles

Candles are tuples (ts, open, high, low, close), oldest first.
"""
import math
from typing import List, Optional

from formulas import cycles_net, keep_at_least, level_count, max_capital, paper_loss_at, range_cycles

MIN_CASES = 20
HORIZONS = (7, 30, 90)
DROPS = (5, 10, 20, 30)
SEPARATION = 5                      # days between two "similar" days
MAX_LEVELS_BEST = 4000


def pct(values: List[float], q: float) -> Optional[float]:
    """Percentile q (0-100) with linear steps between the sorted values."""
    v = sorted(values)
    if not v:
        return None
    if len(v) == 1:
        return v[0]
    pos = (len(v) - 1) * q / 100.0
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def _r(x, n=4):
    return None if x is None else round(x, n)


def atr(candles, period: int = 14, end: Optional[int] = None) -> float:
    """Average true range (price units) of the `period` candles ending at index `end`."""
    end = len(candles) - 1 if end is None else end
    trs = []
    for i in range(max(1, end - period + 1), end + 1):
        _, _, h, l, _ = candles[i]
        pc = candles[i - 1][4]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs) / len(trs) if trs else 0.0


def _features(candles):
    """Per day: (volatility of the last 20 daily moves, 7-day move, distance from the 30-day high) or None."""
    n = len(candles)
    cl = [c[4] for c in candles]
    out = [None] * n
    for i in range(30, n):
        rets = [math.log(cl[j] / cl[j - 1]) for j in range(i - 19, i + 1) if cl[j - 1] > 0 and cl[j] > 0]
        if len(rets) < 15:
            continue
        m = sum(rets) / len(rets)
        vol = math.sqrt(sum((x - m) ** 2 for x in rets) / (len(rets) - 1))
        hi30 = max(c[2] for c in candles[i - 29:i + 1])
        out[i] = (vol, cl[i] / cl[i - 7] - 1, cl[i] / hi30 - 1)
    return out


def _outcome(candles, i: int, h: int):
    c0 = candles[i][4]
    seg = candles[i + 1:i + h + 1]
    return (candles[i + h][4] / c0 - 1, min(x[3] for x in seg) / c0 - 1, max(x[2] for x in seg) / c0 - 1)


def _summary(outs, bottom_ratio: Optional[float]):
    """Spread of what followed a set of days. outs = [(return, deepest dip, highest rise), ...]."""
    if not outs:
        return None
    rets, dips = [o[0] for o in outs], [o[1] for o in outs]
    n = len(outs)
    s = {"cases": n,
         "ret": {"p10": _r(pct(rets, 10)), "p50": _r(pct(rets, 50)), "p90": _r(pct(rets, 90))},
         "dip": {"p10": _r(pct(dips, 10)), "p50": _r(pct(dips, 50)), "p90": _r(pct(dips, 90)), "worst": _r(min(dips))},
         "up_share": _r(sum(1 for x in rets if x > 0) / n),
         "drop": {str(d): _r(sum(1 for x in dips if x <= -d / 100.0) / n) for d in DROPS}}
    if bottom_ratio is not None and 0 < bottom_ratio < 1:
        s["reach_bottom"] = _r(sum(1 for x in dips if x <= bottom_ratio - 1) / n)
    return s


def analogues(candles, bottom_ratio: Optional[float] = None, feats=None, horizons=HORIZONS) -> dict:
    """What followed past days that looked like today, and what followed any day (the normal odds).
    `feats` may be the features of these very candles worked out earlier (a day's features use only that day and before)."""
    n = len(candles)
    feats = feats[:n] if feats is not None else _features(candles)
    now = feats[n - 1] if n else None
    if now is None:
        return {"ok": False, "reason": "not enough history (about 40 days are needed)"}
    valid = [f for f in feats if f]
    sd = []
    for k in range(3):
        col = [f[k] for f in valid]
        m = sum(col) / len(col)
        sd.append(math.sqrt(sum((x - m) ** 2 for x in col) / max(1, len(col) - 1)) or 1.0)
    out = {"ok": True, "today": {"vol": _r(now[0]), "move7": _r(now[1]), "below_high30": _r(now[2])}, "horizons": {}}
    for h in horizons:
        elig = [i for i in range(n - h) if feats[i]]
        if len(elig) < 10:
            continue
        dist = sorted((sum(((feats[i][k] - now[k]) / sd[k]) ** 2 for k in range(3)), i) for i in elig)
        want = max(MIN_CASES, int(0.15 * len(elig)))
        chosen = []
        for _, i in dist:
            if all(abs(i - j) >= SEPARATION for j in chosen):
                chosen.append(i)
                if len(chosen) >= want:
                    break
        sim = _summary([_outcome(candles, i, h) for i in chosen], bottom_ratio)
        base = _summary([_outcome(candles, i, h) for i in elig], bottom_ratio)
        out["horizons"][str(h)] = {"similar": sim, "all": base, "few": len(chosen) < MIN_CASES}
    return out


def regime(candles) -> dict:
    """Calm / normal / wild today, by the volatility of the last 20 days against all of the history."""
    feats = _features(candles)
    vols = [f[0] for f in feats if f]
    if not vols or feats[-1] is None:
        return {"label": None}
    cur = feats[-1][0]
    rank = sum(1 for v in vols if v <= cur) / len(vols)
    label = "calm" if rank < 0.25 else "wild" if rank > 0.75 else "normal"
    a = atr(candles)
    return {"label": label, "percentile": _r(rank * 100, 0), "daily_move_pct": _r(100 * cur, 2),
            "atr": _r(a, 6), "atr_pct": _r(100 * a / candles[-1][4], 2) if candles[-1][4] else None}


def ranges(candles) -> dict:
    """How wide 30-day ranges were, where price sits in today's, and what the next 30 days did to a finished range."""
    n = len(candles)
    if n < 70:
        return {"ok": False}
    widths, after = [], {"up": 0, "down": 0, "inside": 0}
    for i in range(29, n):
        lo = min(c[3] for c in candles[i - 29:i + 1])
        hi = max(c[2] for c in candles[i - 29:i + 1])
        widths.append((hi - lo) / lo if lo else 0)
        if i + 30 < n:
            c30 = candles[i + 30][4]
            after["up" if c30 > hi else "down" if c30 < lo else "inside"] += 1
    tot = sum(after.values()) or 1
    lo = min(c[3] for c in candles[-30:])
    hi = max(c[2] for c in candles[-30:])
    last = candles[-1][4]
    return {"ok": True, "width_pct": {"p10": _r(100 * pct(widths, 10), 1), "p50": _r(100 * pct(widths, 50), 1), "p90": _r(100 * pct(widths, 90), 1)},
            "now": {"low": lo, "high": hi, "width_pct": _r(100 * (hi - lo) / lo, 1) if lo else None,
                    "position": _r((last - lo) / (hi - lo), 2) if hi > lo else None},
            "after_30d": {k: _r(v / tot, 2) for k, v in after.items()}, "cases": tot}


def zones(candles, span: float = 0.35, each_side: int = 5) -> dict:
    """Price zones where swing highs and lows piled up, and how often price held or broke through them."""
    n = len(candles)
    if n < 40:
        return {"ok": False, "zones": []}
    a = atr(candles)
    last = candles[-1][4]
    tol = max(0.4 * a, 0.004 * last)
    piv = []
    for i in range(3, n - 3):
        hi = candles[i][2]
        lo = candles[i][3]
        if hi >= max(c[2] for c in candles[i - 3:i + 4]):
            piv.append((hi, i))
        if lo <= min(c[3] for c in candles[i - 3:i + 4]):
            piv.append((lo, i))
    piv.sort()
    clusters, cur = [], []
    for p, i in piv:
        if cur and p - sum(x[0] for x in cur) / len(cur) > tol:
            clusters.append(cur)
            cur = []
        cur.append((p, i))
    if cur:
        clusters.append(cur)
    found = []
    for cl in clusters:
        if len(cl) < 3:
            continue
        lo_z, hi_z = min(x[0] for x in cl), max(x[0] for x in cl)
        if abs((lo_z + hi_z) / 2 - last) / last > span:
            continue
        held = broke = 0
        touches, gap_until = 0, -1
        for i in range(1, n - 3):
            if i <= gap_until:
                continue
            _, _, h, l, c = candles[i]
            if l <= hi_z and h >= lo_z:
                touches += 1
                gap_until = i + 2
                prev = candles[i - 1][4]
                if prev < lo_z:                                   # came from below: resistance test
                    if max(x[4] for x in candles[i:i + 4]) > hi_z:
                        broke += 1
                    else:
                        held += 1
                elif prev > hi_z:                                 # came from above: support test
                    if min(x[4] for x in candles[i:i + 4]) < lo_z:
                        broke += 1
                    else:
                        held += 1
        mid = (lo_z + hi_z) / 2
        found.append({"low": _r(lo_z, 6), "high": _r(hi_z, 6), "mid": _r(mid, 6), "touches": touches, "held": held, "broke": broke,
                      "side": "support" if mid < last else "resistance", "pivots": len(cl)})
    below = sorted([z for z in found if z["side"] == "support"], key=lambda z: -z["mid"])[:each_side]
    above = sorted([z for z in found if z["side"] == "resistance"], key=lambda z: z["mid"])[:each_side]
    return {"ok": True, "price": last, "zones": above[::-1] + below}


def _touch_stats(candles, mid, signal_days, side: str, base_days) -> dict:
    """What followed `signal_days` (a touch of a band), against `base_days` (a normal day on that side of the middle line)."""
    def stats(days, h):
        rows = []
        for i in days:
            if i + h >= len(candles):
                continue
            c0 = candles[i][4]
            seg = candles[i + 1:i + h + 1]
            ret = candles[i + h][4] / c0 - 1
            reach = any((x[4] >= mid[i]) if side == "lower" else (x[4] <= mid[i]) for x in seg)
            rows.append((ret, reach))
        if not rows:
            return None
        n = len(rows)
        good = sum(1 for r in rows if (r[0] > 0 if side == "lower" else r[0] < 0))
        return {"cases": n, "median_ret": _r(pct([r[0] for r in rows], 50)), "bounce": _r(good / n, 2),
                "reach_mid": _r(sum(1 for r in rows if r[1]) / n, 2)}
    spaced, last = [], -10
    for i in signal_days:
        if i - last >= 3:
            spaced.append(i)
            last = i
    return {f"{h}d": {"touch": stats(spaced, h), "normal": stats(base_days, h)} for h in (3, 7)}


def bollinger(candles, period: int = 20, mult: float = 2.0) -> dict:
    n = len(candles)
    if n < period + 30:
        return {"ok": False}
    cl = [c[4] for c in candles]
    mid, up, lo, bw = [None] * n, [None] * n, [None] * n, [None] * n
    for i in range(period - 1, n):
        w = cl[i - period + 1:i + 1]
        m = sum(w) / period
        sd = math.sqrt(sum((x - m) ** 2 for x in w) / period)
        mid[i], up[i], lo[i] = m, m + mult * sd, m - mult * sd
        bw[i] = (up[i] - lo[i]) / m if m else 0
    days = range(period - 1, n)
    low_days = [i for i in days if candles[i][3] <= lo[i]]
    up_days = [i for i in days if candles[i][2] >= up[i]]
    res = {"ok": True,
           "lower": _touch_stats(candles, mid, low_days, "lower", [i for i in days if cl[i] < mid[i]]),
           "upper": _touch_stats(candles, mid, up_days, "upper", [i for i in days if cl[i] > mid[i]])}
    # squeeze: narrowest 10% of the band widths, and how far price moved in the next 7 days
    widths = sorted(bw[i] for i in days)
    cut = widths[int(0.1 * len(widths))]
    sq = [i for i in days if bw[i] <= cut and i + 7 < n]
    allm = [abs(cl[i + 7] / cl[i] - 1) for i in days if i + 7 < n]
    sqm = [abs(cl[i + 7] / cl[i] - 1) for i in sq]
    res["squeeze"] = {"cases": len(sqm), "median_move7": _r(pct(sqm, 50)), "normal_move7": _r(pct(allm, 50))} if sqm else None
    i = n - 1
    res["now"] = {"lower": _r(lo[i], 6), "middle": _r(mid[i], 6), "upper": _r(up[i], 6),
                  "pos": "at the lower band" if candles[i][3] <= lo[i] else "at the upper band" if candles[i][2] >= up[i] else "inside",
                  "pct_b": _r((cl[i] - lo[i]) / (up[i] - lo[i]), 2) if up[i] > lo[i] else None,
                  "squeeze": bool(bw[i] <= cut)}
    return res


def nw_envelope(candles, bandwidth: float = 8.0, window: int = 100, mult: float = 2.5) -> dict:
    """Nadaraya-Watson envelope from candles up to each day only (no repainting): a kernel-weighted average of the
    last `window` closes, with bands `mult` x the mean error of the last `window` estimates."""
    n = len(candles)
    if n < window + 40:
        return {"ok": False}
    cl = [c[4] for c in candles]
    w = [math.exp(-(d * d) / (2 * bandwidth * bandwidth)) for d in range(window)]
    est = [None] * n
    for i in range(window - 1, n):
        num = sum(w[d] * cl[i - d] for d in range(window))
        est[i] = num / sum(w)
    mae, up, lo = [None] * n, [None] * n, [None] * n
    for i in range(2 * window - 2, n):
        e = sum(abs(cl[j] - est[j]) for j in range(i - window + 1, i + 1)) / window
        mae[i], up[i], lo[i] = e, est[i] + mult * e, est[i] - mult * e
    days = [i for i in range(2 * window - 2, n)]
    low_days = [i for i in days if candles[i][3] <= lo[i]]
    up_days = [i for i in days if candles[i][2] >= up[i]]
    i = n - 1
    return {"ok": True,
            "lower": _touch_stats(candles, est, low_days, "lower", [j for j in days if cl[j] < est[j]]),
            "upper": _touch_stats(candles, est, up_days, "upper", [j for j in days if cl[j] > est[j]]),
            "now": {"lower": _r(lo[i], 6), "middle": _r(est[i], 6), "upper": _r(up[i], 6),
                    "pos": "at the lower envelope" if candles[i][3] <= lo[i] else "at the upper envelope" if candles[i][2] >= up[i] else "inside"}}


def gaps(candles, step: Optional[float] = None) -> dict:
    """How far each day's open jumped from the previous close, and how many grid steps that is."""
    g = [(candles[i][1] / candles[i - 1][4] - 1, candles[i][1] - candles[i - 1][4]) for i in range(1, len(candles)) if candles[i - 1][4] > 0]
    if len(g) < 20:
        return {"ok": False}
    ab = [abs(x[0]) for x in g]
    res = {"ok": True, "days": len(g), "median_pct": _r(100 * pct(ab, 50), 2), "p95_pct": _r(100 * pct(ab, 95), 2), "worst_down_pct": _r(100 * min(x[0] for x in g), 2),
           "worst_up_pct": _r(100 * max(x[0] for x in g), 2)}
    if step and step > 0:
        down = [-x[1] / step for x in g if x[1] < 0]
        res.update({"step": step, "over_one_step": _r(sum(1 for x in g if abs(x[1]) > step) / len(g), 3),
                    "worst_down_steps": _r(max(down), 1) if down else 0.0,
                    "p95_steps": _r(pct([abs(x[1]) / step for x in g], 95), 1)})
    return res


def stress(candles, price: float, top: float, bottom: float, step: float, contract: float, lots: int = 1,
           leverage: float = 1.0, balance: Optional[float] = None, count: int = 5, horizon: int = 30) -> dict:
    """The worst falls on record (deepest low within `horizon` days of a day's close), each applied to today's price."""
    n = len(candles)
    if n < horizon + 10 or not (price > 0 and step > 0 and top > bottom > 0):
        return {"ok": False}
    falls = []
    for i in range(n - 1):
        seg = candles[i + 1:i + horizon + 1]
        falls.append((min(x[3] for x in seg) / candles[i][4], i))
    falls.sort()
    picked = []
    for r, i in falls:
        if all(abs(i - j) >= horizon for _, j in picked):
            picked.append((r, i))
        if len(picked) >= count:
            break
    levels = level_count(top, bottom, step)
    rows = []
    for r, i in picked:
        p = price * r
        loss, held = paper_loss_at(top, step, levels, max(p, bottom), contract, lots)
        value = held * contract * max(p, bottom)
        keep = keep_at_least(loss, value, leverage)
        row = {"fall_pct": _r(100 * (r - 1), 1), "price": _r(p, 6), "lots": held, "loss": _r(loss, 2), "keep": _r(keep, 2),
               "below_bottom": bool(p < bottom)}
        if balance is not None:
            row["left"] = _r(balance - loss, 2)
            row["margin_ok"] = bool(balance - loss >= value / leverage)
        rows.append(row)
    return {"ok": True, "horizon": horizon, "levels": levels, "rows": rows}


def best_step(hour_candles, atr_daily: float, contract: float, lots: int = 1, counter_ratio: Optional[float] = None) -> dict:
    """Try steps that are fractions of the daily move on the last 90 days of hourly candles; the return of each."""
    if not hour_candles or atr_daily <= 0:
        return {"ok": False}
    hi = hour_candles[0][1]
    lo = min(c[3] for c in hour_candles)
    rows = []
    seen = set()
    for f in (0.05, 0.1, 0.15, 0.25, 0.4, 0.6, 1.0):
        st = float(f"{atr_daily * f:.2g}")
        if st <= 0 or st in seen or level_count(hi, lo, st) > MAX_LEVELS_BEST:
            continue
        seen.add(st)
        k = st * counter_ratio if counter_ratio else None
        sim = range_cycles(hour_candles, hi, lo, st, k)
        profit = cycles_net(sim["cycles"], sim["cycle_vol"], st, contract, lots, k)
        cap = max_capital(sim["peak_cost"], contract, lots)
        rows.append({"step": st, "times_daily_move": f, "cycles": sim["cycles"], "profit": _r(profit, 2), "capital": _r(cap, 2),
                     "return_pct": _r(100 * profit / cap, 2) if cap > 0 else None})
    if not rows:
        return {"ok": False}
    best = max((r for r in rows if r["return_pct"] is not None), key=lambda r: r["return_pct"], default=None)
    return {"ok": True, "rows": rows, "best": best["step"] if best else None,
            "days": _r((hour_candles[-1][0] - hour_candles[0][0]) / 86400, 0),
            "note": "hourly candles hide smaller moves, so small steps are counted low"}


def grid_fit(candles, price: float, top: float, bottom: float, step: float, reg: dict, rng: dict) -> List[str]:
    """Plain notes on how the grid sits against the history."""
    notes = []
    a = reg.get("atr") if reg else None
    if a and step > 0:
        ratio = step / a
        if ratio < 0.05:
            notes.append(f"Step is {ratio:.2f} of a typical day's move: very tight, many small cycles, fees take a large share.")
        elif ratio > 0.6:
            notes.append(f"Step is {ratio:.2f} of a typical day's move: wide, few cycles.")
        else:
            notes.append(f"Step is {ratio:.2f} of a typical day's move: a normal size.")
    lo_all = min(c[3] for c in candles) if candles else None
    lo90 = min(c[3] for c in candles[-90:]) if candles else None
    if lo_all and bottom:
        if bottom > lo90:
            notes.append(f"Bottom {bottom:g} is above the lowest price of the last 90 days ({lo90:g}): a fall like that would leave the grid with no more buys.")
        if bottom > lo_all:
            notes.append(f"Bottom is above the lowest price in the history ({lo_all:g}).")
        else:
            notes.append(f"Bottom is below the lowest price in the history ({lo_all:g}).")
    if rng and rng.get("ok") and top > bottom > 0 and bottom:
        w = 100 * (top - bottom) / bottom
        p50 = rng["width_pct"]["p50"]
        notes.append(f"Your range is {w:.0f}% wide; a usual 30-day range is {p50}%, a wide one {rng['width_pct']['p90']}%.")
    return notes


def build(candles, hour_candles, price: float, top: Optional[float], bottom: Optional[float], step: Optional[float],
          counter: Optional[float], contract: Optional[float], lots: int, leverage: float, balance: Optional[float],
          events: Optional[dict] = None, today: Optional[str] = None) -> dict:
    """Everything the Outlook screen shows."""
    price = price or candles[-1][4]
    ratio = (bottom / price) if bottom and price and bottom < price else None
    reg = regime(candles)
    rng = ranges(candles)
    out = {"price": price, "days": len(candles), "from": candles[0][0], "to": candles[-1][0],
           "regime": reg, "ranges": rng, "analogues": analogues(candles, ratio), "zones": zones(candles),
           "bollinger": bollinger(candles), "nw": nw_envelope(candles), "gaps": gaps(candles, step),
           "record": record(candles)}
    if events:
        import events as ev_mod
        out["events"] = ev_mod.study(candles, events, price, step)
        if today:
            out["events"]["upcoming"] = ev_mod.upcoming(events, today)
    if top and bottom and step and top > bottom > 0 and step > 0:
        out["fit"] = grid_fit(candles, price, top, bottom, step, reg, rng)
        if contract:
            out["stress"] = stress(candles, price, top, bottom, step, contract, lots, leverage, balance)
    if contract and hour_candles and reg.get("atr"):
        out["best_step"] = best_step(hour_candles, reg["atr"], contract, lots, (counter / step) if counter and step else None)
    out["summary"] = summary(out)
    return out


def record(candles, horizon: int = 30, every: int = 7, first: int = 250) -> dict:
    """How the engine's odds would have fared: go back in time, at each point use only the candles up to then,
    write down the odds it would have given for the next `horizon` days, and compare with what really happened.

    Two events are scored: "falls 10% or more at some point" and "ends higher". `calls` are the points where the
    odds were 50% or more (or under 50%) and the event did (or did not) happen; `brier` is the mean squared miss
    (0 is perfect) of the engine against simply quoting the normal odds of all days."""
    n = len(candles)
    feats = _features(candles)
    if n < first + horizon + 20:
        return {"ok": False, "reason": f"needs about {first + horizon + 20} days of history"}
    events = {"drop10": [], "up": []}
    for t in range(first, n - horizon - 1, every):
        a = analogues(candles[:t + 1], None, feats, (horizon,))
        hz = (a.get("horizons") or {}).get(str(horizon)) if a.get("ok") else None
        if not hz or hz["few"] or not hz["similar"] or not hz["all"]:
            continue
        ret, dip, _ = _outcome(candles, t, horizon)
        events["drop10"].append((hz["similar"]["drop"]["10"], hz["all"]["drop"]["10"], 1 if dip <= -0.10 else 0))
        events["up"].append((hz["similar"]["up_share"], hz["all"]["up_share"], 1 if ret > 0 else 0))
    out = {"ok": True, "horizon": horizon, "events": {}}
    names = {"drop10": "falls 10% or more", "up": "ends higher"}
    for k, rows in events.items():
        if len(rows) < 10:
            continue
        m = len(rows)
        right = sum(1 for p, _, a in rows if (p >= 0.5) == bool(a))
        bs = sum((p - a) ** 2 for p, _, a in rows) / m
        bb = sum((b - a) ** 2 for _, b, a in rows) / m
        bins = []
        for lo, hi in ((0, 0.2), (0.2, 0.4), (0.4, 0.6), (0.6, 0.8), (0.8, 1.01)):
            sel = [r for r in rows if lo <= r[0] < hi]
            if sel:
                bins.append({"from": lo, "to": min(hi, 1.0), "cases": len(sel), "said": _r(sum(r[0] for r in sel) / len(sel), 2),
                             "happened": _r(sum(r[2] for r in sel) / len(sel), 2)})
        out["events"][k] = {"name": names[k], "cases": m, "right": right, "right_share": _r(right / m, 2),
                            "brier": _r(bs, 3), "brier_normal_odds": _r(bb, 3), "better_than_normal": bool(bs < bb), "bins": bins}
    if not out["events"]:
        return {"ok": False, "reason": "too few past points with enough similar days"}
    return out


def summary(out: dict) -> dict:
    """The short verdict on top of the screen: how the grid stands (from numbers that can be checked) and a soft
    direction lean (only when several signals agree AND the engine's own past odds beat normal odds)."""
    res = {"grid": {"label": None, "reasons": [], "needs": []}, "lean": {"label": "No lean", "score": 0, "for": [], "reason": None},
           "actions": []}
    flags = []                                              # (level 1 = caution, 2 = risky, text, action or None)
    g = res["grid"]
    hz = ((out.get("analogues") or {}).get("horizons") or {}).get("30") or {}
    sim = hz.get("similar")
    have_grid = "fit" in out
    if have_grid:
        rb = (sim or {}).get("reach_bottom")
        if rb is not None:
            lvl = 2 if rb >= 0.30 else 1 if rb >= 0.10 else 0
            if lvl:
                flags.append((lvl, f"In past days like today, price touched your Bottom within 30 days {round(100 * rb)}% of the time.",
                              "Raise the Bottom, or keep more money free for the deeper levels."))
        st = out.get("stress") or {}
        rows = st.get("rows") or []
        if rows and "left" in rows[0]:
            bad = [r for r in rows if not r.get("margin_ok", True)]
            thin = [r for r in rows if r["left"] < r["keep"]]
            if bad:
                flags.append((2, f"The worst fall on record ({bad[0]['fall_pct']}%) would leave too little margin for the lots held.",
                              "Add money or raise the Bottom before a fall like that."))
            elif thin:
                flags.append((1, f"The worst fall on record ({thin[0]['fall_pct']}%) would leave less than the 'keep at least' amount.", "Keep a bit more money free."))
        elif rows:
            g["needs"].append("Fill in the money in the account to test the worst falls.")
        fit = out.get("fit") or []
        if any("very tight" in x for x in fit):
            flags.append((1, "The step is very small against a normal day's move, so fees take a large share.", "Consider a bigger step."))
        if any("wide, few cycles" in x for x in fit):
            flags.append((1, "The step is large against a normal day's move: few cycles.", None))
        if any("above the lowest price of the last 90 days" in x for x in fit):
            flags.append((1, "Your Bottom is above the lowest price of the last 90 days: a repeat would leave no more buys.", "Consider a lower Bottom."))
        gp = out.get("gaps") or {}
        if gp.get("p95_steps") is not None and gp["p95_steps"] >= 3:
            flags.append((1, f"1 day in 20 opens more than {gp['p95_steps']} steps away: many levels can fill at once.", None))
    else:
        g["needs"].append("Fill in Top, Bottom and Step to get the grid verdict.")
    ev = out.get("events") or {}
    for u in (ev.get("upcoming") or []):
        k = (ev.get("kinds") or {}).get(u["kind"]) or {}
        if u["in_days"] <= 7 and (k.get("range_x") or {}).get("p50", 0) >= 1.5:
            flags.append((1, f"{u['name']} in {u['in_days']} day(s): on those days the range was usually {k['range_x']['p50']}x normal.",
                          "Make sure free margin is comfortable before that day."))
            break
    if (out.get("regime") or {}).get("label") == "wild":
        flags.append((1, "Volatility is wild compared with the history.", None))
    if have_grid or flags:
        g["label"] = "Risky" if any(f[0] == 2 for f in flags) else "Caution" if flags else "OK"
        g["reasons"] = [f[1] for f in sorted(flags, key=lambda f: -f[0])]
        res["actions"] = [f[2] for f in sorted(flags, key=lambda f: -f[0]) if f[2]]
        if g["label"] == "OK":
            g["reasons"] = ["Nothing in the history argues against this grid."]
            res["actions"] = ["Keep it running."]
    # ---- the soft lean
    votes, lean = [], res["lean"]
    if sim and not hz.get("few") and hz.get("all"):
        d_up = sim["up_share"] - hz["all"]["up_share"]
        if d_up >= 0.10 and sim["ret"]["p50"] > hz["all"]["ret"]["p50"]:
            votes.append((1, "similar past days were followed by a rise more often than normal"))
        elif d_up <= -0.10 and sim["ret"]["p50"] < hz["all"]["ret"]["p50"]:
            votes.append((-1, "similar past days were followed by a fall more often than normal"))
    for key, name, lo_word, hi_word in (("bollinger", "Bollinger", "lower band", "upper band"), ("nw", "the Nadaraya-Watson envelope", "lower envelope", "upper envelope")):
        b = out.get(key) or {}
        if not b.get("ok"):
            continue
        pos = (b.get("now") or {}).get("pos") or ""
        side, word, sgn = ("lower", lo_word, 1) if "lower" in pos else ("upper", hi_word, -1) if "upper" in pos else (None, None, 0)
        if side:
            st7 = ((b.get(side) or {}).get("7d") or {})
            t, n = st7.get("touch"), st7.get("normal")
            if t and n and t["cases"] >= 10 and t["bounce"] - n["bounce"] >= 0.08:
                votes.append((sgn, f"price is at {name}'s {word}, where a turn back has been more common than normal"))
    z = out.get("zones") or {}
    a = (out.get("regime") or {}).get("atr") or 0
    px0 = out.get("price") or 0
    for zz in (z.get("zones") or []):
        if a and zz["touches"] >= 4 and zz["held"] >= 2 * max(1, zz["broke"]):
            if zz["side"] == "support" and 0 <= px0 - zz["high"] <= a:
                votes.append((1, f"price sits just above a support zone ({zz['low']} to {zz['high']}) that held {zz['held']} of {zz['touches']} times"))
            if zz["side"] == "resistance" and 0 <= zz["low"] - px0 <= a:
                votes.append((-1, f"price sits just below a resistance zone ({zz['low']} to {zz['high']}) that held {zz['held']} of {zz['touches']} times"))
    lean["score"] = sum(v[0] for v in votes)
    lean["for"] = [v[1] for v in votes]
    rec = (out.get("record") or {})
    ev_up = ((rec.get("events") or {}).get("up") if rec.get("ok") else None)
    trusted = bool(ev_up and ev_up["better_than_normal"] and ev_up["right_share"] >= 0.55)
    if lean["score"] >= 2 or lean["score"] <= -2:
        if trusted:
            lean["label"] = "Up lean" if lean["score"] > 0 else "Down lean"
            lean["confidence"] = "low to moderate"
        else:
            lean["reason"] = "Several signals agree, but this engine's own past odds did not beat normal odds on this instrument, so no lean is shown."
    elif votes:
        lean["reason"] = "The signals disagree or are weak."
    else:
        lean["reason"] = "No signal stands out."
    return res


def log_entry(out: dict, symbol: str, date: str, ts: int) -> Optional[dict]:
    """The 30-day odds just shown, as one line for the live record (None when there were no odds)."""
    hz = ((out.get("analogues") or {}).get("horizons") or {}).get("30")
    if not hz or not hz.get("similar") or hz.get("few"):
        return None
    return {"symbol": symbol, "date": date, "ts": ts, "price": out.get("price"),
            "drop10": hz["similar"]["drop"]["10"], "up": hz["similar"]["up_share"], "cases": hz["similar"]["cases"],
            "lean": {"Up lean": 1, "Down lean": -1}.get(((out.get("summary") or {}).get("lean") or {}).get("label"), 0)}


def score_log(entries: List[dict], candles_by_symbol: dict, horizon: int = 30, now: Optional[int] = None) -> dict:
    """Score the odds the app really showed: once `horizon` days have passed, look at what the price did."""
    rows, leans = [], []
    for e in entries:
        cs = candles_by_symbol.get(e["symbol"]) or []
        if not cs or not e.get("price"):
            continue
        end = e["ts"] + horizon * 86400
        if cs[-1][0] < end - 86400 or (now is not None and now < end):
            continue                                              # the 30 days are not over yet
        seg = [c for c in cs if e["ts"] < c[0] <= end]
        if len(seg) < horizon * 0.8:
            continue
        ret = seg[-1][4] / e["price"] - 1
        dip = min(c[3] for c in seg) / e["price"] - 1
        rows.append((e["drop10"], 1 if dip <= -0.10 else 0, e["up"], 1 if ret > 0 else 0))
        if e.get("lean"):
            leans.append(1 if (ret > 0) == (e["lean"] > 0) else 0)
    pending = len(entries) - len(rows)
    out = {"scored": len(rows), "waiting": pending}
    if leans:
        out["lean"] = {"cases": len(leans), "right": sum(leans)}
    if rows:
        out["drop10"] = {"right": sum(1 for p, a, _, _ in rows if (p >= 0.5) == bool(a)), "cases": len(rows),
                         "said_avg": _r(sum(r[0] for r in rows) / len(rows), 2), "happened": _r(sum(r[1] for r in rows) / len(rows), 2)}
        out["up"] = {"right": sum(1 for _, _, p, a in rows if (p >= 0.5) == bool(a)), "cases": len(rows),
                     "said_avg": _r(sum(r[2] for r in rows) / len(rows), 2), "happened": _r(sum(r[3] for r in rows) / len(rows), 2)}
    return out
