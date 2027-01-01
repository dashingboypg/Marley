"""
One-time order ladder: put a set of limit orders on Delta ONCE, and leave them. No bot runs, nothing is re-placed when
an order fills, and nothing is bought or sold again afterwards.

    buy ladder   Top down to Bottom, every Step, N lots per level   (limit buys below the price)
    sell ladder  From up to To, every Step, N lots per level        (limit sells above the price, REDUCE-ONLY: they can
                                                                     only close lots you already hold, never sell short)

Prices are rounded to a unit you choose (0.2 by default), and never to less than the instrument's tick.
The orders carry their own tag ("so-"), so the bots never touch them and one button cancels exactly these.

`build_plan` is pure (no network). `RealOneTime` talks to Delta; the API server injects a fake one in tests.
"""
from __future__ import annotations
import math, time
from typing import Dict, List, Optional

from formulas import keep_at_least

TAG = "so-"                       # client order id prefix of one-time orders (bots use "sb-")
MAX_LOTS_PER_LEVEL = 10000
HARD_MAX_ORDERS = 200
DEFAULT_ROUND = 0.2
EPS = 1e-9


def snap(p: float, unit: float) -> float:
    """p moved to the nearest multiple of unit."""
    return round(math.floor(p / unit + 0.5 + EPS) * unit, 8)


def unit_for(rounding: float, tick: float) -> float:
    """The rounding unit actually used: the chosen one, but never finer than the tick (a blank or 0 means the tick)."""
    r = rounding if rounding and rounding > 0 else tick
    return max(r, tick)


def ladder_prices(start: float, end: float, step: float, unit: float, descending: bool) -> List[float]:
    """Levels from `start` to `end` every `step` (inclusive), rounded to `unit`, without repeats, nearest-to-start first."""
    out: List[float] = []
    if step <= 0 or start <= 0 or end <= 0:
        return out
    n = int(math.floor(abs(end - start) / step + EPS)) + 1
    for i in range(n):
        p = snap(start - i * step if descending else start + i * step, unit)
        if p > 0 and p not in out:
            out.append(p)
    return out


def _num(v, name: str) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number")
    if not math.isfinite(x):
        raise ValueError(f"{name} must be a number")
    return x


def parse_side(d, kind: str) -> Optional[dict]:
    """A ladder from the phone, or None when that side is left empty. Raises ValueError with a plain message."""
    if not d or all(str(v).strip() == "" for v in d.values()):
        return None
    a_key, b_key = ("top", "bottom") if kind == "buy" else ("from", "to")
    a, b = _num(d.get(a_key), a_key.capitalize()), _num(d.get(b_key), b_key.capitalize())
    step = _num(d.get("step"), "Step")
    lots = int(_num(d.get("lots", 1), "Lots"))
    if a <= 0 or b <= 0 or step <= 0:
        raise ValueError(f"The {kind} prices and step must be above 0")
    if not (1 <= lots <= MAX_LOTS_PER_LEVEL):
        raise ValueError("Lots per level must be a whole number of 1 or more")
    if kind == "buy" and b > a:
        raise ValueError("Buy: Bottom must not be above Top")
    if kind == "sell" and b < a:
        raise ValueError("Sell: To must not be below From")
    return {"a": a, "b": b, "step": step, "lots": lots}


def build_plan(buy: Optional[dict], sell: Optional[dict], rounding: float, *, price: float, tick: float, contract: float,
               leverage: float, position: int, open_sell_lots: int, open_orders: int, free_margin: Optional[float],
               cap: int, entry: Optional[float] = None) -> dict:
    """The orders a ladder would place and whether they may be placed at all. `errors` empty means it is safe to place."""
    unit = unit_for(rounding, tick)
    errors: List[str] = []
    notes: List[str] = []
    buys: List[List[float]] = []
    sells: List[List[float]] = []
    if buy is None and sell is None:
        errors.append("Fill in the buy ladder, the sell ladder or both.")
    if buy:
        allp = ladder_prices(buy["a"], buy["b"], buy["step"], unit, descending=True)
        buys = [[p, buy["lots"]] for p in allp if p < price - EPS]
        cut = len(allp) - len(buys)
        if cut:
            notes.append(f"{cut} buy level{'s' if cut != 1 else ''} at or above the price {price:g} left out: a buy there would fill at once.")
    if sell:
        allp = ladder_prices(sell["a"], sell["b"], sell["step"], unit, descending=False)
        sells = [[p, sell["lots"]] for p in allp if p > price + EPS]
        cut = len(allp) - len(sells)
        if cut:
            notes.append(f"{cut} sell level{'s' if cut != 1 else ''} at or below the price {price:g} left out: a sell there would fill at once.")
    if (buy or sell) and not buys and not sells:
        errors.append("No order is left to place. Every level is on the wrong side of the price.")
    n = len(buys) + len(sells)
    limit = min(cap, HARD_MAX_ORDERS)
    if open_orders + n > limit:
        errors.append(f"That is {n} orders and {open_orders} are already open: the limit is {limit}. Use a bigger step or fewer levels.")
    sell_lots = sum(q for _, q in sells)
    room = max(0, position - open_sell_lots)
    if sell_lots > room:
        errors.append(f"The sell ladder needs {sell_lots} lots but you hold {position} and {open_sell_lots} are already on sale, "
                      f"so only {room} can still be sold. Sells are reduce-only: they can never open a short.")
    margin = sum(p * q for p, q in buys) * contract / (leverage if leverage and leverage > 0 else 1.0)
    margin = round(margin, 2)
    if buys and free_margin is not None and margin > free_margin:
        errors.append(f"The buys need about ${margin:,.2f} of margin and ${free_margin:,.2f} is free: ${margin - free_margin:,.2f} short.")
    if buys and free_margin is None:
        notes.append("Could not read your free margin from Delta, so it is not checked.")
    risk = risk_numbers(buys, position, entry, contract, leverage, free_margin)
    if risk["short"] and not errors:
        notes.append(f"Free margin ${free_margin:,.2f} is below the ${risk['keep']:,.2f} to keep: the orders can be placed, but a fall to {risk['bottom']:g} could liquidate you.")
    return {"buys": buys, "sells": sells, "orders": n, "unit": unit, "margin": margin, "free_margin": free_margin, "risk": risk,
            "buy_lots": sum(q for _, q in buys), "sell_lots": sell_lots, "errors": errors, "notes": notes, "ok": not errors}


def risk_numbers(buys, position: int, entry: Optional[float], contract: float, leverage: float, free_margin: Optional[float]) -> dict:
    """If the price falls to the lowest buy and every buy has filled: the loss on all lots held then (the new ones and the ones
    you already hold), and the money to keep so the account rides down to there (loss + margin on those lots + 10%).
    Sells are ignored on purpose: the worst case is that none of them fills."""
    if not buys:
        return {"bottom": None, "loss": 0.0, "keep": 0.0, "lots": 0, "free": free_margin, "short": False, "shortfall": 0.0}
    bottom = min(p for p, _ in buys)
    new_lots = sum(q for _, q in buys)
    loss = contract * sum(q * (p - bottom) for p, q in buys)
    held = max(0, position or 0)
    if held and entry and entry > bottom:
        loss += contract * held * (entry - bottom)
    lots = new_lots + held
    keep = keep_at_least(loss, contract * lots * bottom, leverage if leverage and leverage > 0 else 1.0)
    short = free_margin is not None and free_margin < keep
    return {"bottom": bottom, "loss": round(loss, 2), "keep": round(keep, 2), "lots": lots, "free": free_margin,
            "short": short, "shortfall": round(keep - free_margin, 2) if short else 0.0}


def batch_id() -> str:
    """Short id of one placing run, so every order of it has a distinct client id."""
    n, s = int(time.time()), ""
    while n:
        n, r = divmod(n, 36)
        s = "0123456789abcdefghijklmnopqrstuvwxyz"[r] + s
    return s


class RealOneTime:
    """Delta side. Every method takes the account's keys and the instrument symbol; nothing is kept between calls."""

    def _ex(self, key, secret, symbol):
        from delta_adapter import DeltaClient, DeltaExchange, PROD
        c = DeltaClient(key, secret, PROD)
        return c, DeltaExchange(c, symbol, prefix=TAG)

    def state(self, key: str, secret: str, symbol: str) -> dict:
        """Price, tick, lot size, held lots, lots already on sale, open orders and the one-time orders (read only)."""
        from cancel_orders import open_orders
        from delta_adapter import dec
        c, ex = self._ex(key, secret, symbol)
        pos = ex.position()
        res = open_orders(c, ex.product_id)
        sells = sum(int(float(o.get("unfilled_size", o.get("size", 0)) or 0)) for o in res if o.get("side") == "sell")
        mine = []
        for o in res:
            if dec(str(o.get("client_order_id") or "")).startswith(TAG) and o.get("limit_price"):
                mine.append({"id": o.get("id"), "side": o.get("side"), "price": float(o["limit_price"]),
                             "lots": int(float(o.get("unfilled_size", o.get("size", 0)) or 0))})
        mine.sort(key=lambda r: (r["side"], -r["price"] if r["side"] == "buy" else r["price"]))
        return {"price": ex.price(), "tick": ex.tick, "contract": ex.contract_value, "position": None if pos is None else pos[0],
                "open_sell_lots": sells, "open_orders": len(res), "mine": mine,
                "entry": None if pos is None else pos[1]}

    def place(self, key: str, secret: str, symbol: str, buys: List[list], sells: List[list], batch: str) -> dict:
        """Place the orders one by one. Returns how many went through and which were refused (and why)."""
        c, ex = self._ex(key, secret, symbol)
        placed, failed, streak = 0, [], 0
        todo = [("B", p, q, i) for i, (p, q) in enumerate(buys, 1)] + [("S", p, q, i) for i, (p, q) in enumerate(sells, 1)]
        for side, p, q, i in todo:
            cid = f"{TAG}{batch}-{side}{i}"
            try:
                r = ex.place(cid, side, p, q)
                if r != "OK":
                    raise RuntimeError("duplicate id")
                placed += 1
                streak = 0
            except Exception as e:
                failed.append({"side": "buy" if side == "B" else "sell", "price": p, "why": str(getattr(e, "code", e))[:80]})
                streak += 1
                if streak >= 3:                               # keys, margin or the market say no: stop instead of hammering
                    break
            time.sleep(0.12)
        return {"placed": placed, "failed": failed, "stopped_early": streak >= 3, "not_tried": max(0, len(todo) - placed - len(failed))}

    def cancel(self, key: str, secret: str, symbol: str) -> dict:
        """Cancel exactly the one-time orders of this instrument, never the bots' orders."""
        from delta_adapter import DeltaError
        st = self.state(key, secret, symbol)
        c, ex = self._ex(key, secret, symbol)
        done = failed = 0
        for o in st["mine"]:
            try:
                c.request("DELETE", "/v2/orders", body={"id": int(o["id"]), "product_id": ex.product_id})
                done += 1
            except DeltaError:
                failed += 1
        return {"cancelled": done, "failed": failed}
