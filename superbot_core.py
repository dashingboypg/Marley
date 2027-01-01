"""
Superbot core: capital-light expanding grid (long-only, exchange-agnostic).

Run against SimExchange for testing. A Delta Exchange adapter only needs the
same six methods: place, market_buy, cancel, open_orders, order_status, poll_fills.
All sells are 1-lot, inventory-backed obligations (no shorting by construction).
"""
from __future__ import annotations
import json
import time
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional

EPS = 1e-9


# ------------------------------------------------------------------ config
@dataclass
class SpacingRule:
    price_min: float
    price_max: float
    buy_step: float
    sell_step: float


@dataclass
class InstrumentConfig:
    symbol: str
    tick: float = 0.01
    contract_size: float = 1.0          # notional per lot = price * contract_size
    rules: List[SpacingRule] = field(default_factory=list)
    order_qty: int = 10                 # max lots per buy order
    start_lots: int = 1                 # lots bought at start / rebase
    total_capital: float = 100.0
    leverage: float = 1.0               # margin per lot = price x contract_size / leverage
    max_deploy_frac: float = 0.3        # never commit more than this share
    live_buys: int = 2                  # nearest buy levels kept live
    max_pending: int = 40               # own budget out of exchange's 100
    max_inventory: int = 100
    fee_rate: float = 0.0               # per side, on notional
    sweep_pct: float = 1.0              # share of net profit swept to reinvest
    adopt_enabled: bool = False         # "armed" for manual 1-lot adoption
    adopt_lots: int = 1
    max_live_sells: int = 10_000        # only the nearest N sell orders are kept on the book
    flat_sells: bool = False            # every lot of a buy sells one step up (not a +1,+2,+3 ladder)
    ceiling_price: float = 0.0          # >0: no lot is bought whose sell would be above this price
    grow_pct: float = 0.0               # >0: lots allowed = (capital + realised profit) x grow_pct / lot value
    inventory_cap: int = 10**9          # hard ceiling on lots while growing
    base_capital: float = 0.0           # internal: capital you put in (profit is added on top)
    order_range_pct: float = 0.0        # >0: only orders within this % of the price stay on the exchange
    sync_position: bool = False         # follow the real position: adopt manual buys, retire manual sells
    auto_split: bool = False            # split the open-order limit between sells and buys by need
    compound: bool = False              # profit pot reaches the price of 1 lot -> buy it, sell it above the top of the grid
    base_max_inventory: int = 0         # internal: Max_Position before bonus lots

    def spacing(self, price: float) -> SpacingRule:
        for r in self.rules:
            if r.price_min <= price + EPS < r.price_max:
                return r
        raise ValueError(f"no spacing rule for {self.symbol} at {price}")


# ------------------------------------------------------------------ ledger
@dataclass
class Obl:
    """One 1-lot sell backed by one owned lot."""
    base: str
    parent: str
    price: float          # sell target
    cost: float           # actual buy price of this lot
    level: int            # buy-grid level index it belongs to
    source: str = "bot"   # bot | manual
    gen: int = 0          # bumped if the exchange order was cancelled
    done: bool = False

    def cid(self) -> str:
        return f"{self.base}~g{self.gen}"


@dataclass
class Ledger:
    obls: Dict[str, Obl] = field(default_factory=dict)
    buys: Dict[str, dict] = field(default_factory=dict)
    buy_filled: Dict[str, int] = field(default_factory=dict)
    anchor_px: Dict[str, float] = field(default_factory=dict)
    cycle: Dict[int, int] = field(default_factory=dict)
    seen: Dict[str, int] = field(default_factory=dict)
    market_n: int = 0
    market_pending: Optional[str] = None
    adopted: int = 0
    realised_gross: float = 0.0
    fees: float = 0.0
    net: float = 0.0
    reinvest_balance: float = 0.0
    alerts: List[str] = field(default_factory=list)
    mode: str = "run"                  # run | pause | stop
    anchor: Optional[float] = None     # buy-lattice origin; saved so restarts keep the same grid
    position_adopted: bool = False
    bonus_n: int = 0                   # profit-funded extra lots bought so far
    sig: Optional[list] = None         # the Step / Counter Step this grid was laid with (a change re-lays the sells)

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @staticmethod
    def from_json(s: str) -> "Ledger":
        d = json.loads(s)
        d["obls"] = {k: Obl(**v) for k, v in d["obls"].items()}
        d["cycle"] = {int(k): v for k, v in d["cycle"].items()}
        return Ledger(**d)


@dataclass
class Fill:
    fill_id: str
    cid: str
    side: str      # 'B' | 'S'
    price: float
    qty: int


@dataclass
class Order:
    cid: str
    side: str
    price: float
    qty: int


def split_orders(held: int, room: int, order_qty: int, limit: int, max_sells: int, max_buys: int) -> tuple:
    """Share an open-order limit between sells and buys in proportion to what is needed:
    one sell per held lot, one buy order per `order_qty` lots of room under Max_Position."""
    return split_counts(held, -(-room // max(order_qty, 1)), limit, max_sells, max_buys)


def split_counts(need_s: int, need_b: int, limit: int, max_sells: int, max_buys: int) -> tuple:
    lim = max(limit, 2)
    if need_s + need_b <= lim:
        ns, nb = need_s, need_b
    else:
        ns = int(round(lim * need_s / (need_s + need_b)))
        if need_s and ns < 1:
            ns = 1
        if need_b and ns > lim - 1:
            ns = lim - 1
        nb = lim - ns
    return min(ns, max_sells), min(nb, max_buys)


# ------------------------------------------------------------------ engine
class Engine:
    rebase_enabled = True

    def __init__(self, cfg: InstrumentConfig, ex, anchor: float,
                 ledger: Optional[Ledger] = None):
        self.cfg, self.ex = cfg, ex
        self.L = ledger or Ledger()
        # fixed buy-grid lattice origin; a saved ledger always wins so a restart never shifts the grid
        self.anchor = self.rnd(self.L.anchor if self.L.anchor is not None else anchor)
        self.L.anchor = self.anchor
        self.prefix = f"sb-{cfg.symbol}-"
        self._extra: Dict[str, dict] = {}     # extra ledger info for merged orders
        self._rc_d, self._rc_n = 0, 0         # position-sync confirmation (not saved)
        self.last_error: Optional[str] = None     # last order the exchange refused (cleared when buys work again)
        self._buy_pause_until = 0.0               # after a refused buy, wait before trying buys again
        if self.L.sig is None:
            self.L.sig = self.grid_sig()          # first run, or a record from before this was kept: take today's as the baseline
        self._sell_pause: Dict[str, float] = {}   # a refused sell (e.g. outside Delta's price band) is retried a minute later

    # ---- helpers
    def grid_sig(self) -> list:
        return [[float(r.price_min), float(r.price_max), float(r.buy_step), float(r.sell_step)] for r in self.cfg.rules]

    def check_step(self, price: float) -> int:
        """Step or Counter Step changed since this grid was laid: the whole grid follows the new step. The anchor and the
        lots stay; each sell is laid again on the new steps (the lowest sell stays where it is). Returns the lots moved."""
        new = self.grid_sig()
        if self.L.sig is None or self.L.sig == new:
            self.L.sig = new
            return 0
        self.L.sig = new
        return self.regrid(price)

    def regrid(self, price: float) -> int:
        opens = sorted(self._open(), key=lambda o: (o.price, o.base))
        if not opens:
            return 0
        groups: List[List[Obl]] = []
        for o in opens:                                    # lots that shared one sell price keep sharing one
            if groups and abs(groups[-1][0].price - o.price) < EPS:
                groups[-1].append(o)
            else:
                groups.append([o])
        p = self.rnd(groups[0][0].price)
        if p <= price + EPS:
            lvl = self.level_at_or_below(price)
            p = self.rnd(lvl + self.cfg.spacing(lvl).sell_step)
            while p <= price + EPS:
                p = self.rnd(p + self.cfg.spacing(p).sell_step)
        for grp in groups:
            for o in grp:
                o.price = p
                o.gen += 1                                 # a new exchange order id for the new price
                if isinstance(o.level, int) and o.level > -10**6:   # market and profit lots carry no grid level
                    o.level = self.idx(self.level_at_or_below(o.cost))
            p = self.rnd(p + self.cfg.spacing(p).sell_step)
        return len(opens)

    def retire_extra(self, pos_lots: int) -> int:
        """Delta holds fewer lots than the record (sold by hand): the highest sells go, at once."""
        d = self.held() - pos_lots
        if d <= 0:
            return 0
        for o in sorted(self._open(), key=lambda o: (-o.price, o.base))[:d]:
            o.done = True
        return d

    def rnd(self, x: float) -> float:
        t = self.cfg.tick
        return round(round(x / t) * t, 8)

    def idx(self, p: float) -> int:
        return int(round(p / self.cfg.tick))

    def _open(self) -> List[Obl]:
        return [o for o in self.L.obls.values() if not o.done]

    def held(self) -> int:
        return len(self._open())

    def _mine(self) -> Dict[str, Order]:
        return {c: o for c, o in self.ex.open_orders().items()
                if c.startswith(self.prefix)}

    def _alert(self, msg: str):
        if not self.L.alerts or self.L.alerts[-1] != msg:
            self.L.alerts.append(msg)

    # ---- buy lattice (anchored, so extending never moves existing levels)
    def _up(self, p): return self.cfg.spacing(p).buy_step
    def _dn(self, p): return self.cfg.spacing(max(p - self.cfg.tick, self.cfg.tick)).buy_step

    def level_at_or_below(self, price: float) -> float:
        p = self.anchor
        while self.rnd(p + self._up(p)) <= price + EPS:
            p = self.rnd(p + self._up(p))
        while p > price + EPS:
            p = self.rnd(p - self._dn(p))
        return p

    def levels_below(self, price: float, n: int) -> List[float]:
        p = self.level_at_or_below(price - self.cfg.tick / 2)
        out = []
        while len(out) < n and p > self.cfg.tick:
            out.append(p)
            p = self.rnd(p - self._dn(p))
        return out

    def buy_cid(self, lvl: int) -> str:
        return f"{self.prefix}B{lvl}c{self.L.cycle.get(lvl, 0)}"

    # ---- fills
    def catch_up(self):
        """After a restart: settle anything that filled while the bot was down, before planning."""
        pend = [c for c, i in self.L.buys.items() if self.L.buy_filled.get(c, 0) < i["qty"]]
        pend += [o.cid() for o in self._open()]
        for c in pend:
            self.ex.order_status(c)               # makes the adapter read these orders' history
        self._ingest()

    def _ingest(self):
        # buys first: a lot bought and sold while we were away needs its obligation before its sell
        for f in sorted(self.ex.poll_fills(), key=lambda x: x.side != "B"):
            if f.fill_id in self.L.seen or not f.cid.startswith(self.prefix):
                continue
            self.L.seen[f.fill_id] = 1
            (self._on_buy if f.side == "B" else self._on_sell)(f)

    def _on_buy(self, f: Fill):
        L, cfg = self.L, self.cfg
        info = L.buys.get(f.cid)
        if info is None:
            return
        if info["price"] is None:                       # market buy
            anchor = L.anchor_px.setdefault(f.cid, f.price)
            if info["level"] is None:
                if not self._open():                    # fresh start from zero lots: the grid is
                    self.anchor = self.rnd(f.price)     # empty, so it re-centres on this fill and
                    L.anchor = self.anchor              # every level and sell target stays on one lattice
                info["level"] = self.idx(self.level_at_or_below(f.price))
        else:
            anchor = info["price"]
        sell_ref = info.get("sell_base", anchor)          # bonus lots sell above the top of the grid
        if info.get("source") == "bonus":
            L.reinvest_balance = max(0.0, L.reinvest_balance - f.price * f.qty * cfg.contract_size)
        k0 = L.buy_filled.get(f.cid, 0)
        for k in range(k0 + 1, k0 + f.qty + 1):         # ladder continues across partial fills
            base = f"{f.cid}.S{k}"
            tp = self.rnd(sell_ref + (1 if cfg.flat_sells else k) * cfg.spacing(anchor).sell_step)
            L.obls[base] = Obl(base, f.cid, tp, f.price, info["level"],
                               info.get("source", "bot"))
        L.buy_filled[f.cid] = k0 + f.qty
        if L.buy_filled[f.cid] >= info["qty"]:
            if info["price"] is None:
                L.market_pending = None
                if info.get("source") == "bonus":
                    L.bonus_n += 1
                else:
                    L.market_n += 1
            else:
                L.cycle[info["level"]] = L.cycle.get(info["level"], 0) + 1

    def _on_sell(self, f: Fill):
        L, cfg = self.L, self.cfg
        ob = L.obls.get(f.cid.rsplit("~g", 1)[0])
        if ob is None or ob.done:
            return
        ob.done = True
        gross = (f.price - ob.cost) * cfg.contract_size
        fees = (ob.cost + f.price) * cfg.contract_size * cfg.fee_rate
        net = gross - fees
        L.realised_gross += gross
        L.fees += fees
        L.net += net
        if cfg.compound:
            L.reinvest_balance += net * cfg.sweep_pct   # the profit pot: a loss on an old lot counts against it
        elif net > 0:
            L.reinvest_balance += net * cfg.sweep_pct   # profit leaves main budget

    def adopt_position(self, lots: int, cost: float, price: float, per_level: int = 1) -> int:
        """Take over `lots` lots you already hold. They become sells on the grid lattice just above
        `price`, `per_level` lots per level. When a level's lots have sold, the normal grid
        buys back one step lower and sells again. `cost` is your average entry (for P&L only).
        Runs once: a second call is ignored."""
        L, cfg = self.L, self.cfg
        if L.position_adopted or self.held() or lots < 1:
            return 0
        lvl0 = self.level_at_or_below(price)
        cid = f"{self.prefix}P0"
        L.buys[cid] = {"level": self.idx(lvl0), "price": None, "qty": lots, "source": "position"}
        L.buy_filled[cid] = lots
        lvl, n = lvl0, 0
        while n < lots:
            nxt = self.rnd(lvl + cfg.spacing(lvl).sell_step)
            for _ in range(min(per_level, lots - n)):
                n += 1
                base = f"{cid}.S{n}"
                L.obls[base] = Obl(base, cid, nxt, cost, self.idx(lvl), "position")
            lvl = nxt
        L.position_adopted = True
        return n

    def adopt_manual(self, fill_id: str, qty: int, price: float) -> bool:
        """Adoption service hook: armed instrument + exactly adopt_lots only."""
        L, cfg = self.L, self.cfg
        if (not cfg.adopt_enabled or qty != cfg.adopt_lots or fill_id in L.seen
                or self.held() + qty > cfg.max_inventory):
            return False
        L.seen[fill_id] = 1
        cid = f"{self.prefix}A{L.adopted}"
        L.adopted += 1
        L.buys[cid] = {"level": self.idx(self.level_at_or_below(price)),
                       "price": None, "qty": qty, "source": "manual"}
        self._on_buy(Fill(fill_id, cid, "B", price, qty))
        return True

    # ---- follow the real position (manual buys / sells)
    CONFIRM = 3                                   # same difference seen on this many checks in a row

    def _extra_sell(self, price: float, taken: set) -> float:
        """Where the sell of ONE lot the ledger did not know goes (a lot bought by hand, or a position taken over):
        no sells yet -> the first free sell level just above the price;
        nearest sell 2 or more steps above the price -> one step below the nearest sell (fills the gap near the price);
        nearest sell less than 2 steps above the price -> one step above the farthest sell (extends the top).
        Never the price of another sell."""
        cfg = self.cfg
        if not taken:
            lvl = self.level_at_or_below(price)
            p = self.rnd(lvl + cfg.spacing(lvl).sell_step)
            while p in taken:
                p = self.rnd(p + cfg.spacing(p).sell_step)
            return p
        near, far = min(taken), max(taken)
        step = cfg.spacing(price).sell_step
        if near - price >= 2 * step - EPS:
            p = self.rnd(near - cfg.spacing(near).sell_step)
            if p > price + EPS and p not in taken:
                return p
        p = self.rnd(far + cfg.spacing(far).sell_step)
        while p in taken:
            p = self.rnd(p + cfg.spacing(p).sell_step)
        return p

    def adopt_extra(self, lots: int, price: float, cost: float) -> int:
        """`lots` lots that the ledger does not know: one sell each, placed one lot at a time by `_extra_sell`
        (so the ladder is checked again after every lot), never two at one price."""
        L = self.L
        taken = {o.price for o in self._open()}
        L.adopted += 1
        cid = f"{self.prefix}R{L.adopted}"
        L.buys[cid] = {"level": -(2 * 10**6 + L.adopted), "price": None, "qty": lots, "source": "position"}
        L.buy_filled[cid] = lots
        for n in range(1, lots + 1):
            lvl = self._extra_sell(price, taken)
            taken.add(lvl)
            base = f"{cid}.S{n}"
            L.obls[base] = Obl(base, cid, lvl, cost, -(2 * 10**6 + L.adopted), "position")
        L.position_adopted = True
        return lots

    def rebuild_from_position(self, lots: int, price: float, cost: float) -> int:
        """Fresh start from the real position: drop every open lot of the saved ledger, move the buy
        lattice to today's price, and lay one sell per lot you really hold at the current step.
        Cycles done, profit, fees and the other totals are kept. Call it only when nothing of ours
        is live on the exchange."""
        L = self.L
        for k in [k for k, o in L.obls.items() if not o.done]:
            del L.obls[k]
        for lvl in list(L.cycle):                  # new buy ids can never repeat an old one
            L.cycle[lvl] += 1
        L.market_pending = None
        self.anchor = self.rnd(price)
        L.anchor = self.anchor
        self._extra = {}
        self._rc_d = self._rc_n = 0
        return self.adopt_extra(lots, price, cost) if lots > 0 else 0

    def reconcile(self, pos_lots: int, price: float) -> list:
        """Compare the lots really held on the exchange with the ledger. A difference that stays the
        same for CONFIRM checks is a manual trade: new lots get sells above the price, lots sold by hand
        lose their highest sell orders. (The wait avoids acting on a fill the feed has not shown yet.)"""
        if not self.cfg.sync_position or self.L.market_pending or pos_lots is None or pos_lots < 0:
            return []
        d = pos_lots - self.held()
        if d == 0:
            self._rc_d = self._rc_n = 0
            return []
        key = (d, self.held())                      # the bot's own fills change held(): start counting again
        if key != self._rc_d:
            self._rc_d, self._rc_n = key, 1
            return []
        self._rc_n += 1
        if self._rc_n < (self.CONFIRM if pos_lots > 0 else self.CONFIRM * 4):   # "flat" needs longer proof
            return []
        self._rc_d = self._rc_n = 0
        if d > 0:
            n = self.adopt_extra(d, price, price)
            return [("sync", f"adopted {n} lot(s) bought outside the bot")]
        gone = sorted(self._open(), key=lambda o: (-o.price, o.base))[:-d]
        for o in gone:
            o.done = True
        return [("sync", f"{len(gone)} lot(s) sold outside the bot: their highest sells are cancelled")]

    def _split(self) -> tuple:
        """(live sells, live buys) allowed on the book. With auto_split the order limit is shared in
        proportion to what is needed: one sell per held lot, one buy per lot of room under Max_Position."""
        cfg = self.cfg
        if not cfg.auto_split:
            return cfg.max_live_sells, cfg.live_buys
        held = self.held()
        return split_orders(held, max(0, cfg.max_inventory - held), cfg.order_qty, cfg.max_pending,
                            cfg.max_live_sells, cfg.live_buys)

    # ---- planning (desired state)
    def _plan(self, price: float, live: Dict[str, Order]) -> Dict[str, tuple]:
        cfg = self.cfg
        cs = cfg.contract_size / max(cfg.leverage, 1.0)     # margin per price unit
        opens = sorted(self._open(), key=lambda o: (o.price, o.base))
        ref = self._ref(price)
        rng = cfg.order_range_pct / 100.0
        lo = ref * (1 - rng) if rng > 0 else None
        # Sells are NEVER cut by the order range: every lot you hold keeps its sell on Delta (a sell only closes a lot and
        # needs no margin). The range only decides how far below the price the buys reach.
        cap = cfg.total_capital * cfg.max_deploy_frac
        deployed = sum(o.cost * cs for o in self._open())
        held, n = self.held(), 0
        open_levels = {o.level for o in self._open()}
        if cfg.auto_split:
            room = max(0, cfg.max_inventory - held)
            n_c = 6000 if lo is None else int(min(6000, (ref - lo) / max(cfg.spacing(ref).buy_step, cfg.tick) + 3))
            cands = [] if self.L.mode != "run" else self.levels_below(ref + cfg.tick, max(n_c, 1))
            if lo is not None:
                cands = [p for p in cands if p >= lo - EPS]
            avail = sum(1 for p in cands if self.idx(p) not in open_levels and
                        not (cfg.ceiling_price and p + cfg.spacing(p).sell_step > cfg.ceiling_price + EPS))
            need_b = min(-(-room // max(cfg.order_qty, 1)), avail)
            n_sells, n_buys = split_counts(len(opens), need_b, cfg.max_pending,
                                           cfg.max_live_sells, cfg.live_buys)
        else:
            n_sells, n_buys = cfg.max_live_sells, cfg.live_buys
            cands = [] if self.L.mode != "run" else \
                self.levels_below(ref + cfg.tick, max(26, min(n_buys, 1000) * 2 + 6))
            if lo is not None:
                cands = [p for p in cands if p >= lo - EPS]
        want = {o.cid(): ("S", o.price, 1) for o in opens[:n_sells]}
        for p in cands:                                       # levels <= ref
            if n >= n_buys:
                break
            if cfg.ceiling_price and p + cfg.spacing(p).sell_step > cfg.ceiling_price + EPS:
                continue                          # above the ceiling: no trades up there
            lvl = self.idx(p)
            cid = self.buy_cid(lvl)
            if p >= ref - EPS and cid not in live:
                continue                          # new buys only strictly below price
            if lvl in open_levels and cid not in live:
                continue                          # level already holds a lot
            if cid in live:
                q = live[cid].qty
                if deployed + q * p * cs > cap + EPS or held + q > cfg.max_inventory:
                    continue                      # no longer fits: will be cancelled
            else:
                q = min(cfg.order_qty, int((cap - deployed + EPS) // (p * cs)),
                        cfg.max_inventory - held)
                if q < 1:
                    continue
            want[cid] = ("B", p, q)
            deployed += q * p * cs
            held += q
            n += 1
        return self._fit(want)

    def _ref(self, price: float) -> float:
        return price

    def _fit(self, want: Dict[str, tuple]) -> Dict[str, tuple]:
        """Keep within the pending-order budget: drop the farthest buys first."""
        buys = sorted((c for c, v in want.items() if v[0] == "B"), key=lambda c: want[c][1])
        while len(want) > self.cfg.max_pending and buys:
            del want[buys.pop(0)]
        return want

    def _cancel(self, cid: str, side: str):
        self.ex.cancel(cid)
        if side == "B" and cid in self.L.buys:
            lvl = self.L.buys[cid]["level"]
            self.L.cycle[lvl] = self.L.cycle.get(lvl, 0) + 1   # never reuse a cancelled id

    def _compound(self, price: float, live: Dict[str, Order]) -> list:
        """Profit pot >= the price of one lot: buy that lot at market and sell it one step above the
        highest sell on the book (the ceiling does not apply: profit always buys its lot). It never
        blocks a grid level and Max_Position grows by it. Repeats whenever the pot reaches the price again."""
        cfg, L = self.cfg, self.L
        if not cfg.compound or L.mode != "run" or L.market_pending:
            return []
        if L.reinvest_balance + EPS < price * cfg.contract_size:
            return []
        cs = cfg.contract_size / max(cfg.leverage, 1.0)
        reserved = sum(o.price * o.qty * cs for o in live.values() if o.side == "B")
        deployed = sum(o.cost * cs for o in self._open()) + reserved
        if deployed + price * cs > cfg.total_capital * cfg.max_deploy_frac + EPS:
            return []
        cid = f"{self.prefix}X{L.bonus_n}"
        if self.ex.order_status(cid) is not None:
            return []
        top = max([o.price for o in self._open()] + [price])
        L.buys[cid] = {"level": -(10**6 + L.bonus_n), "price": None, "qty": 1,
                       "source": "bonus", "sell_base": self.rnd(top)}
        L.market_pending = cid                     # intent recorded before the call
        self.ex.market_buy(cid, 1)
        self._ingest()
        return [("bonus", cid, 1, price)]

    def _rebase(self, price: float, live: Dict[str, Order]) -> list:
        """No inventory left (start, or price ran up through the ladder): buy a fresh lot."""
        cfg, L = self.cfg, self.L
        cs = cfg.contract_size / max(cfg.leverage, 1.0)
        cap = cfg.total_capital * cfg.max_deploy_frac
        acts = []

        def qty(lv):
            reserved = sum(o.price * o.qty * cs for o in lv.values() if o.side == "B")
            return min(cfg.start_lots, cfg.order_qty,
                       int((cap - reserved + EPS) // (price * cs)),
                       cfg.max_inventory - self.held())

        q = qty(live)
        if q < 1 and any(o.side == "B" for o in live.values()):
            for c, o in live.items():
                if o.side == "B":
                    self._cancel(c, "B")
                    acts.append(("cancel", c))
            q = qty(self._mine())
        if q < 1:
            self._alert("capital-limited: cannot afford a rebase lot")
            return acts
        cid = f"{self.prefix}M{L.market_n}"
        L.buys[cid] = {"level": None, "price": None, "qty": q, "source": "bot"}
        L.market_pending = cid                     # intent recorded before the call
        self.ex.market_buy(cid, q)
        acts.append(("market", cid, q, price))
        self._ingest()
        return acts

    # ---- one reconcile pass (idempotent)
    def tick(self, price: float) -> list:
        L = self.L
        acts: list = []
        self._ingest()
        cfg = self.cfg
        if cfg.grow_pct > 0:                        # inventory grows with realised profit, not with price
            cfg.base_capital = cfg.base_capital or cfg.total_capital
            eq = cfg.base_capital + L.net
            cfg.total_capital = eq
            cfg.max_inventory = max(self.held(), min(cfg.inventory_cap,
                                    int(eq * cfg.grow_pct / (max(price, self.anchor) * cfg.contract_size))))   # a fall never adds lots
        if cfg.compound:                            # profit raises the budget and the lot cap
            cfg.base_capital = cfg.base_capital or cfg.total_capital
            cfg.base_max_inventory = cfg.base_max_inventory or cfg.max_inventory
            cfg.total_capital = cfg.base_capital + max(L.net, 0.0)
            cfg.max_inventory = cfg.base_max_inventory + sum(1 for o in self._open() if o.source == "bonus")
        if L.mode == "stop":                       # cancel everything, keep ledger
            for c, o in self._mine().items():
                self._cancel(c, o.side)
                acts.append(("cancel", c))
            return acts
        live = self._mine()
        if L.market_pending and self.ex.order_status(L.market_pending) is None:
            L.buys.pop(L.market_pending, None)     # never reached the exchange
            L.market_pending = None
        if (not self._open() and not L.market_pending and L.mode == "run"
                and self.rebase_enabled and not self.cfg.ceiling_price
                and not self.cfg.sync_position):
            acts += self._rebase(price, live)
            live = self._mine()
        if cfg.compound:
            acts += self._compound(price, live)
        for ob in self._open():                    # repair: order cancelled outside the bot
            if ob.cid() not in live and self.ex.order_status(ob.cid()) == "cancelled":
                ob.gen += 1
        want = self._plan(price, live)
        if not any(v[0] == "B" and c not in live for c, v in want.items()):
            self.last_error = None                 # nothing to buy, so nothing is being refused
        for c, o in live.items():
            if c not in want:
                self._cancel(c, o.side)
                acts.append(("cancel", c))
        for c, (s, p, q) in sorted(want.items(), key=lambda kv: (kv[1][0] != "S", kv[1][1])):
            if c in live:
                continue
            if s == "B" and time.time() < self._buy_pause_until:
                continue                           # the exchange refused buys a moment ago
            if s == "S" and time.time() < self._sell_pause.get(c, 0.0):
                continue                           # the exchange refused this sell a moment ago
            if s == "B":
                L.buys[c] = {"level": self.idx(p), "price": p, "qty": q, "source": "bot",
                             **self._extra.get(c, {})}
            try:
                res = self.ex.place(c, s, p, q)
            except Exception as e:                 # one refused order must not stop the rest of the tick
                if s == "B":
                    L.buys.pop(c, None)
                    self._buy_pause_until = time.time() + 30
                else:
                    self._sell_pause[c] = time.time() + 60
                self.last_error = f"{type(e).__name__}: {e}"
                acts.append(("rejected", c, s, p, q, str(e)))
                continue
            if s == "B":
                self.last_error = None
            acts.append(("place", c, s, p, q, res))
            if res == "DUPLICATE" and s == "B":
                L.cycle[self.idx(p)] = L.cycle.get(self.idx(p), 0) + 1
        self._ingest()
        live2 = self._mine()
        missing = [c for c in want if c not in live2 and self.ex.order_status(c) != "filled"]
        if missing:
            self._alert(f"unverified orders: {len(missing)}")
        return acts

    def summary(self) -> dict:
        cfg, L = self.cfg, self.L
        cs = cfg.contract_size / max(cfg.leverage, 1.0)
        inv = sum(o.cost * cs for o in self._open())
        res = sum(o.price * o.qty * cs for o in self._mine().values() if o.side == "B")
        return {"held_lots": self.held(), "deployed": round(inv + res, 4),
                "spare": round(cfg.total_capital - inv - res, 4),
                "realised_net": round(L.net, 6), "fees": round(L.fees, 6),
                "reinvest_balance": round(L.reinvest_balance, 6),
                "bonus_lots": sum(1 for o in self._open() if o.source == "bonus"),
                "alerts": L.alerts[-3:]}


# ------------------------------------------------------------------ simulator
class SimExchange:
    def __init__(self, price: float, fill_chunk: Optional[int] = None):
        self.price, self.chunk = price, fill_chunk
        self.orders: Dict[str, Order] = {}
        self.status: Dict[str, str] = {}
        self._fills: List[Fill] = []
        self._n = 0
        self.duplicates = 0

    def _emit(self, cid, side, price, qty):
        self._n += 1
        self._fills.append(Fill(f"t{self._n}", cid, side, price, qty))

    def place(self, cid, side, price, qty):
        if cid in self.status:
            self.duplicates += 1
            return "DUPLICATE"
        self.orders[cid] = Order(cid, side, price, qty)
        self.status[cid] = "open"
        return "OK"

    def market_buy(self, cid, qty):
        if cid in self.status:
            self.duplicates += 1
            return "DUPLICATE"
        self.status[cid] = "filled"
        self._emit(cid, "B", self.price, qty)
        return "OK"

    def cancel(self, cid):
        if self.orders.pop(cid, None):
            self.status[cid] = "cancelled"

    kill = cancel   # external cancellation

    def open_orders(self):
        return {c: Order(o.cid, o.side, o.price, o.qty) for c, o in self.orders.items()}

    def order_status(self, cid):
        return self.status.get(cid)

    def poll_fills(self):
        out, self._fills = self._fills, []
        return out

    def move_to(self, new: float, hook):
        """Walk price to `new`, filling every crossed order in sequence; hook runs after each fill."""
        direction = -1 if new < self.price - EPS else (1 if new > self.price + EPS else 0)
        while True:
            if direction < 0:
                c = [o for o in self.orders.values()
                     if o.side == "B" and new - EPS <= o.price <= self.price + EPS]
                pick = max(c, key=lambda o: o.price) if c else None
            elif direction > 0:
                c = [o for o in self.orders.values()
                     if o.side == "S" and self.price - EPS <= o.price <= new + EPS]
                pick = min(c, key=lambda o: o.price) if c else None
            else:
                pick = None
            if pick is None:
                break
            self.price = pick.price
            q = min(pick.qty, self.chunk) if self.chunk else pick.qty
            pick.qty -= q
            self._emit(pick.cid, pick.side, pick.price, q)
            if pick.qty == 0:
                del self.orders[pick.cid]
                self.status[pick.cid] = "filled"
            hook(self.price)
        self.price = new
        hook(new)


# ------------------------------------------------------------------ several engines, one account
class FillRouter:
    """One exchange feed shared by several engines: each engine only sees its own fills."""
    def __init__(self, base):
        self.base, self.q = base, {}

    def register(self, prefix: str):
        self.q.setdefault(prefix, [])

    def drain(self, prefix: str):
        for f in self.base.poll_fills():
            for p in sorted(self.q, key=len, reverse=True):
                if f.cid.startswith(p):
                    self.q[p].append(f)
                    break
        out, self.q[prefix] = self.q[prefix], []
        return out


class Scoped:
    """View of the exchange limited to one engine's order-id prefix."""
    def __init__(self, router: FillRouter, prefix: str):
        self.r, self.prefix = router, prefix
        router.register(prefix)

    def place(self, *a): return self.r.base.place(*a)
    def market_buy(self, *a): return self.r.base.market_buy(*a)
    def cancel(self, cid): return self.r.base.cancel(cid)
    def order_status(self, cid): return self.r.base.order_status(cid)

    def open_orders(self):
        return {c: o for c, o in self.r.base.open_orders().items() if c.startswith(self.prefix)}

    def poll_fills(self):
        return self.r.drain(self.prefix)
