"""
formulas.py - Meryl's money maths, in one place.

app_logic.js holds the very same formulas for the app; the tests keep the two equal.
Symbols: s = step, L = lots per level, c = lot size (contract value), N = number of levels.

  levels          N = floor((Top - Bottom) / s) + 1                       lots = N * L
  lots worth      c*L * sum of the N level prices   = c*L*(N*Top - s*N*(N-1)/2)
  paper loss      c*L * sum of (level - Bottom)     = c*L*(N*(Top-Bottom) - s*N*(N-1)/2)
  keep at least   (paper loss + lots valued at Bottom / leverage) * (1 + 10%)
  one cycle       gross = s*c*L   fees = (buy price + sell price)*c*L*FEE_RATE   net = gross - fees
  est. profit     sum of the net of every finished cycle (cycle_vol = the sum of buy + sell prices)
  max capital     c*L * the buy prices of the most lots held at once
  return %        est. profit / max capital * 100, for the period looked at
  per day         est. profit / days of history really available

The replay walks every candle open -> low -> high -> close (green) or open -> high -> low -> close (red),
buys a lot each time the price falls through a level below the start price, and sells that lot one step
above where it was bought. Bigger candles hide moves inside them, so they can only count fewer cycles.
"""
import math
from typing import Optional

FEE_RATE = 0.0002 * 1.18            # 0.02% maker + 18% GST, per side, the same for every instrument (same as the bot)
CUSHION = 0.10
CANDLE_SIZES = ("3m", "5m", "15m", "1h", "1d")
DEFAULT_CANDLE = "3m"               # the plan replays on Strategy always use this size
EPS = 1e-9


def level_count(top: float, bottom: float, step: float) -> int:
    return int(math.floor((top - bottom) / step + EPS)) + 1


def lots_worth(top: float, step: float, levels: int, contract: float, lots_per_level: int = 1) -> float:
    return contract * lots_per_level * (levels * top - step * levels * (levels - 1) / 2)


def paper_loss(top: float, bottom: float, step: float, levels: int, contract: float, lots_per_level: int = 1) -> float:
    return contract * lots_per_level * (levels * (top - bottom) - step * levels * (levels - 1) / 2)


def keep_at_least(loss: float, value_at_bottom: float, leverage: float, cushion: float = CUSHION) -> float:
    """Money to keep so the account rides down to the bottom: the loss taken, plus the margin on the lots
    still held (valued at the bottom price), plus a cushion."""
    margin = value_at_bottom / leverage if leverage > 0 else value_at_bottom
    return (loss + margin) * (1 + cushion)


def one_pass_net(top: float, step: float, levels: int, contract: float, lots_per_level: int = 1) -> float:
    """Every level bought once and sold one step higher, fees at the prices really traded:
    the buy and sell prices of all levels add up to 2*N*Top - s*N*(N-2)."""
    if levels <= 0 or step <= 0:
        return 0.0
    vol = 2 * levels * top - step * levels * (levels - 2)
    return lots_per_level * (levels * step * contract - vol * contract * FEE_RATE)


def cycles_net(cycles: int, vol: float, step: float, contract: float, lots_per_level: int = 1) -> float:
    """Profit of finished cycles whose buy and sell prices added up to `vol` (fees at the prices really traded)."""
    return lots_per_level * (cycles * step * contract - vol * contract * FEE_RATE)


def grid_capital(anchor: float, step: float, lots: int, contract: float, lots_per_level: int = 1) -> float:
    """Cost of `lots` levels held below `anchor`, one buy per level, each at its own price."""
    if not (step > 0) or not (lots > 0):
        return 0.0
    return contract * lots_per_level * (lots * anchor - step * lots * (lots + 1) / 2)


def return_pct(profit: float, capital: float) -> Optional[float]:
    return round(100 * profit / capital, 2) if capital and capital > 0 else None


def per_day(profit: float, days: float) -> Optional[float]:
    return profit / days if days and days > 0 else None


def history_days(candles, resolution_seconds: int) -> float:
    """Days of price history the candles really cover (may be shorter than the days asked for)."""
    if not candles:
        return 0.0
    return (candles[-1][0] - candles[0][0] + resolution_seconds) / 86400


def simulate_grid(candles, size: float, bucket: Optional[int] = None, anchor: Optional[float] = None,
                  max_levels: Optional[int] = None) -> dict:
    """Replay a long-only grid on the candles, along open-low-high-close paths.

    The grid starts at the first price (the anchor). It buys one lot at every level below the anchor
    as the price falls through it (the first level is one step below, as the bot does), and sells that
    lot one step above where it was bought. Nothing is ever bought above the anchor, so climbs above it
    earn nothing, exactly as the bot behaves. Because the lots held are always the levels 1..m below
    the anchor, one number (m) is enough.
    Returns the number of buys and sells (in time buckets when `bucket` seconds are given), the finished
    cycles, the most lots held at once and the lots still held at the end."""
    anchor = candles[0][1] if anchor is None else anchor
    m = peak = cycles = moves = 0
    vol = 0.0                                              # buy price + sell price, added up over every finished cycle (for fees)
    out, cur, n = [], None, 0
    for t, o, h, l, c in candles:
        if bucket:
            b = t - t % bucket
            if cur is None:
                cur = b
            if b != cur:
                out.append([cur, n])
                cur, n = b, 0
        for p in ([o, l, h, c] if c >= o else [o, h, l, c]):
            d = (anchor - p) / size
            down = int(math.floor(d + EPS))
            if max_levels is not None:
                down = min(down, max_levels)               # the plan's range ends here: nothing is bought below it
            if down > m:                                   # price fell through new levels: buy those lots
                moves += down - m
                n += down - m
                m = down
                peak = max(peak, m)
            else:
                keep = max(0, int(math.ceil(d - EPS)))     # price rose: lots whose sell level is reached are sold
                if keep < m:
                    moves += m - keep
                    n += m - keep
                    cycles += m - keep
                    vol += (m - keep) * 2 * anchor - size * (m * m - keep * keep)
                    m = keep
    if bucket and cur is not None:
        out.append([cur, n])
    return {"buckets": out, "moves": moves, "cycles": cycles, "max_lots": peak, "held_end": m, "anchor": anchor,
            "cycle_vol": vol}


def replay_plan(candles, step: float, max_levels: Optional[int] = None, bottom: Optional[float] = None) -> dict:
    """The same grid the bot would run: starts at the first price, buys no lower than `bottom` and holds
    at most `max_levels` levels. Strategy and Analyze both come through here."""
    anchor = candles[0][1]
    cap = max_levels
    if bottom:
        down_to_bottom = max(0, int(math.floor((anchor - bottom) / step + EPS)))
        cap = down_to_bottom if cap is None else min(cap, down_to_bottom)
    return simulate_grid(candles, step, None, anchor=anchor, max_levels=cap)
