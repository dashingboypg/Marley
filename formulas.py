"""
formulas.py - Meryl's money maths, in one place.

app_logic.js holds the very same formulas for the app; the tests keep the two equal.
Symbols: s = step (distance between buys), k = counter step (how far above its buy a lot is sold; blank = s),
L = lots per level, c = lot size (contract value), N = number of levels.

  levels          N = floor((Top - Bottom) / s) + 1                       lots = N * L
  lots worth      c*L * sum of the N level prices   = c*L*(N*Top - s*N*(N-1)/2)
  paper loss      c*L * sum of (level - Bottom)     = c*L*(N*(Top-Bottom) - s*N*(N-1)/2)
  keep at least   (paper loss + lots valued at Bottom / leverage) * (1 + 10%)
  one cycle       gross = k*c*L   fees = (buy price + sell price)*c*L*FEE_RATE   net = gross - fees
  est. profit     sum of the net of every finished cycle (cycle_vol = the sum of buy + sell prices)
  max capital     c*L * the buy prices of the lots held at the moment that cost most (peak_cost)
  return %        est. profit / max capital * 100, for the period looked at
  per day         est. profit / days of history really available

One standard walk (range_cycles) serves Strategy and Analyze. The levels are fixed from Top down to Bottom
(Strategy: the range you type; Analyze: the period's highest and lowest price, or the limits you give).
Every candle is walked open -> low -> high -> close (green) or open -> high -> low -> close (red). A lot is
bought when the price falls through a level and sold one counter step above it (k; the step when none is given) when the price rises through that;
a level can repeat. Bigger candles hide moves inside them, so they can only count fewer cycles.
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


def paper_loss_at(top: float, step: float, levels: int, price: float, contract: float, lots_per_level: int = 1):
    """Loss at today's price if the price had come down from Top: the lots at levels above the price are
    held, each at a loss. Returns (loss, lots held)."""
    if not (price > 0 and step > 0 and top > price and levels > 0):
        return 0.0, 0
    m = min(levels, int(math.ceil((top - price) / step - EPS)))
    return contract * lots_per_level * (m * (top - price) - step * m * (m - 1) / 2), m * lots_per_level


def keep_at_least(loss: float, value_at_bottom: float, leverage: float, cushion: float = CUSHION) -> float:
    """Money to keep so the account rides down to the bottom: the loss taken, plus the margin on the lots
    still held (valued at the bottom price), plus a cushion."""
    margin = value_at_bottom / leverage if leverage > 0 else value_at_bottom
    return (loss + margin) * (1 + cushion)


def one_pass_net(top: float, step: float, levels: int, contract: float, lots_per_level: int = 1,
                 counter: Optional[float] = None) -> float:
    """Every level bought once and sold one counter step higher (k; the step when none is given), fees at the prices really
    traded: the buy and sell prices of all levels add up to 2*N*Top - s*N*(N-1) + N*k (= 2*N*Top - s*N*(N-2) when k = s)."""
    k = counter if counter and counter > 0 else step
    if levels <= 0 or step <= 0:
        return 0.0
    vol = 2 * levels * top - step * levels * (levels - 1) + levels * k
    return lots_per_level * (levels * k * contract - vol * contract * FEE_RATE)


def cycles_net(cycles: int, vol: float, step: float, contract: float, lots_per_level: int = 1,
               counter: Optional[float] = None) -> float:
    """Profit of finished cycles whose buy and sell prices added up to `vol` (fees at the prices really traded).
    Each cycle earns the counter step (the step when none is given)."""
    k = counter if counter and counter > 0 else step
    return lots_per_level * (cycles * k * contract - vol * contract * FEE_RATE)


def max_capital(peak_cost: float, contract: float, lots_per_level: int = 1) -> float:
    """Cost of the lots held at the moment they cost most (peak_cost = their level prices added up, per lot of size 1)."""
    return peak_cost * contract * lots_per_level


def return_pct(profit: float, capital: float) -> Optional[float]:
    return round(100 * profit / capital, 2) if capital and capital > 0 else None


def per_day(profit: float, days: float) -> Optional[float]:
    return profit / days if days and days > 0 else None


def history_days(candles, resolution_seconds: int) -> float:
    """Days of price history the candles really cover (may be shorter than the days asked for)."""
    if not candles:
        return 0.0
    return (candles[-1][0] - candles[0][0] + resolution_seconds) / 86400


def range_cycles(candles, top: float, bottom: float, step: float, counter: Optional[float] = None) -> dict:
    """The one standard walk, used by Strategy and Analyze alike.

    The levels are fixed: Top, Top-step, ... down to Bottom (level_count of them), wherever the price
    starts. A lot is bought at a level when the price falls through it and sold one counter step higher (`counter`;
    the step when none is given) when the price rises through that; the same level can do this again and again. Nothing is held at the start:
    a level is only bought after the price has been above it (so the Top level itself needs a climb above Top first). Candles are walked along
    open-low-high-close paths (open-high-low-close when the candle closed lower).
    Returns the cycles, `cycle_vol` (buy + sell prices of every cycle added up, for the fees), the buys,
    the most lots held at once, the highest cost of the lots held at one moment (`peak_cost`, each lot at
    its level price, per lot of size 1), and what is still held at the end (`held_end`, `held_cost`)."""
    k_up = counter if counter and counter > 0 else step        # distance from a lot's buy to its sell
    n = level_count(top, bottom, step)
    held = [False] * n
    cycles, buys, vol, now, peak = 0, 0, 0.0, 0, 0
    cost = peak_cost = 0.0
    prev = candles[0][1]
    for _, o, h, l, c in candles:
        for p in ([o, l, h, c] if c >= o else [o, h, l, c]):
            if p < prev:                                   # fell: buy every free level with p <= level < prev
                k0 = max(0, int(math.floor((top - prev) / step + EPS)) + 1)
                k1 = min(n - 1, int(math.floor((top - p) / step + EPS)))
                for k in range(k0, k1 + 1):
                    if not held[k]:
                        held[k] = True
                        now += 1
                        buys += 1
                        cost += top - k * step
                if now > peak:
                    peak = now
                if cost > peak_cost:
                    peak_cost = cost
            elif p > prev:                                 # rose: sell every held lot with prev < level + counter <= p
                k0 = max(0, int(math.ceil((top - p + k_up) / step - EPS)))
                k1 = min(n - 1, int(math.ceil((top - prev + k_up) / step - EPS)) - 1)
                for k in range(k0, k1 + 1):
                    if held[k]:
                        held[k] = False
                        now -= 1
                        cycles += 1
                        lvl = top - k * step
                        cost -= lvl
                        vol += 2 * lvl + k_up
            prev = p
    return {"cycles": cycles, "buys": buys, "moves": buys + cycles, "cycle_vol": vol, "max_lots": peak,
            "peak_cost": peak_cost, "held_end": now, "held_cost": max(0.0, cost), "levels": n, "counter": k_up}
