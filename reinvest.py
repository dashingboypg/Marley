"""
Reinvestment engine.

A second, fully separate Engine (own ledger, own order-id prefix, own lots and profit) that is
funded only by profit swept from the main engine. It buys on a ladder starting well below the
market and extending downward as funds grow. When the pending-order budget is tight it merges
only the FARTHEST buy orders (weighted-average price rounded down), keeps the allocation rows,
and splits them back automatically as price approaches (the plan is rebuilt every tick).
"""
import math
from typing import Dict, Optional

from superbot_core import EPS, Engine, InstrumentConfig, Ledger


class ReinvestEngine(Engine):
    rebase_enabled = False                      # never market-buys; only ladder limit buys

    def __init__(self, cfg: InstrumentConfig, ex, start_price: float, source: Engine,
                 ledger: Optional[Ledger] = None, merge_group: int = 5,
                 keep_near: int = 3):
        cfg.sweep_pct = 0.0                     # its own profit compounds inside it
        cfg.max_deploy_frac = 1.0               # budget = funds, tracked in tick()
        super().__init__(cfg, ex, anchor=start_price, ledger=ledger)
        self.prefix = f"sb-R-{cfg.symbol}-"
        self.source, self.merge_group, self.keep_near = source, merge_group, keep_near
        self.start = self.rnd(start_price)

    # funds = everything swept from the main engine + this engine's own realised profit
    def funds(self) -> float:
        return self.source.L.reinvest_balance + self.L.net

    def tick(self, price: float) -> list:
        self.cfg.total_capital = self.funds()
        return super().tick(price)

    def _ref(self, price: float) -> float:
        # ladder starts at `start` and goes down; if market falls below it, follow the market
        return min(price, self.start + self.cfg.tick)

    # ---- consolidation of the farthest buys
    def _fit(self, want: Dict[str, tuple]) -> Dict[str, tuple]:
        cfg, tick = self.cfg, self.cfg.tick
        if len(want) <= cfg.max_pending:
            return want
        sells = {c: v for c, v in want.items() if v[0] == "S"}
        buys = sorted(((c, v) for c, v in want.items() if v[0] == "B"),
                      key=lambda kv: -kv[1][1])             # nearest to market first
        keep, far = buys[:self.keep_near], buys[self.keep_near:]
        slots = cfg.max_pending - len(sells) - len(keep)
        if not far or slots < 1:
            return super()._fit(want)
        g = max(self.merge_group, -(-len(far) // slots))    # group size so merged orders fit slots
        out = dict(sells)
        out.update(dict(keep))                              # nearest buys always stay individual
        for i in range(0, len(far), g):                     # chunk from the near side: stable groups
            grp = far[i:i + g]
            if len(grp) == 1:
                out[grp[0][0]] = grp[0][1]
                continue
            qty = sum(v[2] for _, v in grp)
            avg = sum(v[1] * v[2] for _, v in grp) / qty
            price = self.rnd(math.floor(avg / tick + EPS) * tick)     # round down: never pay more
            lo, hi = self.idx(grp[-1][1][1]), self.idx(grp[0][1][1])
            cid = f"{self.prefix}C{lo}-{hi}c{self.L.cycle.get(lo, 0)}"
            out[cid] = ("B", price, qty)
            self._extra[cid] = {"level": lo,
                                "alloc": [(self.idx(v[1]), v[2]) for _, v in reversed(grp)]}
        return super()._fit(out)                           # last resort: drop farthest

    def _on_buy(self, f):
        info = self.L.buys.get(f.cid)
        k0 = self.L.buy_filled.get(f.cid, 0)
        super()._on_buy(f)
        if info and info.get("alloc"):                      # restore per-level allocation records
            levels = [lvl for lvl, q in info["alloc"] for _ in range(q)]
            for k in range(k0 + 1, k0 + f.qty + 1):
                ob = self.L.obls.get(f"{f.cid}.S{k}")
                if ob and k - 1 < len(levels):
                    ob.level = levels[k - 1]
