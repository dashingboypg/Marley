"""
Superbot runner.

    python superbot_run.py --config superbot_config.json            # demo account (testnet)
    python superbot_run.py --config superbot_config.json --live     # real money

Keys come from AWS Secrets Manager (JSON with "api_key" and "api_secret"); the instrument list
and spacing come from the config file. The bot only touches instruments listed there.
"""
import argparse, json, logging, os, subprocess, time

from superbot_core import Engine, FillRouter, InstrumentConfig, Ledger, Scoped, SpacingRule
from reinvest import ReinvestEngine
from delta_adapter import DeltaClient, DeltaExchange, PROD, TESTNET
from botstore import read_settings, ACCOUNT_ROW, is_key_row

log = logging.getLogger("superbot")


def load_secret(secret_id, region):
    import boto3
    s = boto3.client("secretsmanager", region_name=region).get_secret_value(SecretId=secret_id)
    d = {k.lower(): v for k, v in json.loads(s["SecretString"]).items()}
    return d["api_key"], d["api_secret"], d


def load_bot(name, region, base=None):
    """(api_key, api_secret, rows) for a bot. New layout: settings from state-NAME/settings.json, keys from the
    account secret named in it. Old layout (not migrated yet): everything from the secret called NAME."""
    base = base or os.path.dirname(os.path.abspath(__file__))
    s = read_settings(base, name)
    if s is None:
        return load_secret(name, region)
    key, sec, d = load_secret(s.get(ACCOUNT_ROW) or name, region)
    rows = {}                                                      # the account secret supplies the keys only
    rows.update({k.lower(): v for k, v in s.items() if k != ACCOUNT_ROW})
    rows["api_key"], rows["api_secret"] = key, sec
    return key, sec, rows


ROWS = ("API_Key", "API_Secret", "Symbol", "Step", "Counter_Step", "Order_Size", "Max_Position", "Leverage",
        "Max_Open_Orders", "Order_Range_Pct", "Compound", "Floor_Price", "Stop_After_Lots", "Top_Price")      # every row the bot reads


def conf_from_secret(d, name):
    """Build the runner config from a secret (row names are not case-sensitive).
    Required: Symbol, Step, Max_Position. Optional: Counter_Step (default = Step), Order_Size (1),
    Leverage (1), Max_Open_Orders (90), Order_Range_Pct (10; 0 = keep orders at every distance),
    Compound (false), Floor_Price (no buying below it). Any other row is ignored and listed in the log."""
    d = {k.lower(): v for k, v in d.items()}
    g = lambda k, dflt=None: d.get(k.lower(), dflt)
    for k in ("Symbol", "Step", "Max_Position"):
        if g(k) in (None, ""):
            raise SystemExit(f"secret {name} is missing field {k}")
    step = float(g("Step")); cstep = float(g("Counter_Step") or step)
    sym = g("Symbol")
    compound = str(g("Compound", "false")).lower() == "true"
    rules = [{"price_min": 0, "price_max": 1e9, "buy_step": step, "sell_step": cstep}]
    ic = {
        "armed": True, "autostart": True,
        "sync_position": True, "auto_split": True,          # always follow the real Delta position
        "order_range_pct": float(g("Order_Range_Pct", 10)),
        "leverage": float(g("Leverage", 1)),
        "total_capital": 1e12, "max_deploy_frac": 1.0,       # Max_Position is the size limit, not capital
        "order_qty": int(g("Order_Size", 1)), "start_lots": 1,
        "max_inventory": int(g("Max_Position")),
        "live_buys": 10**6, "max_live_sells": 10_000,
        "max_pending": int(g("Max_Open_Orders", 90)),
        "rules": rules, "compound": compound,
        "fee_rate": 0.0002 * 1.18,                           # 0.02% maker + 18% GST, per side
        "reinvest": {"enabled": False, "rules": rules},
    }
    if compound:
        ic["sweep_pct"] = 1.0                                # profit pot that buys the extra lots
    if g("Floor_Price") not in (None, ""):
        ic["floor_price"] = float(g("Floor_Price"))
    if g("Stop_After_Lots") not in (None, "") and int(float(g("Stop_After_Lots"))) > 0:
        ic["stop_after_lots"] = int(float(g("Stop_After_Lots")))      # blank = never stops by itself
    if g("Top_Price") not in (None, ""):
        ic["top_price"] = float(g("Top_Price"))
    ignored = sorted(k for k in d if k not in {r.lower() for r in ROWS})
    return {"secret_id": name, "poll_seconds": 3, "scan_seconds": 30, "ignored_rows": ignored,
            "instruments": {sym: ic}}


# Delta's own error codes, in words anyone can read
FRIENDLY = (
    ("only_reduce_only_orders_allowed", "Delta allows only closing orders on this market right now, so buys are "
     "refused. Sells keep working; buys resume by themselves when Delta lifts it (see Delta's notices)."),
    ("insufficient_margin", "Not enough margin on Delta to place a buy."),
    ("ip_not_whitelisted", "Delta does not accept this server's IP. Whitelist 13.201.138.94 on the API key."),
    ("invalid_api_key", "Delta does not accept the API key."),
    ("order_size_exceeds", "The order is larger than Delta allows for this market."),
    ("price_band", "The order price is outside Delta's allowed price band."),
    ("rate_limited", "Delta is limiting requests; the bot is waiting."),
)


def friendly_error(e) -> str:
    t = f"{type(e).__name__}: {e}"
    for code, msg in FRIENDLY:
        if code in t.lower():
            return msg
    return t


class Runner:
    def __init__(self, conf, client, state_dir="state"):
        self.conf, self.client, self.dir = conf, client, state_dir
        os.makedirs(state_dir, exist_ok=True)
        self.units = {}
        for sym, ic in conf["instruments"].items():
            if ic.get("armed"):
                self.units[sym] = self._build(sym, ic)

    # ---- per-instrument setup
    def _paths(self, sym):
        return (os.path.join(self.dir, f"{sym}.ledger.json"), os.path.join(self.dir, f"{sym}.meta.json"))

    def _rpath(self, sym):
        return os.path.join(self.dir, f"{sym}.reinvest.json")

    def _mode(self, sym):
        """Controls: state/control.json, e.g. {"SNXXBUSD": "pause"} (run | pause | stop).
        The Android app will write this through the control API."""
        p = os.path.join(self.dir, "control.json")
        try:
            return json.load(open(p)).get(sym, "run")
        except (OSError, ValueError):
            return "run"

    def _reinvest(self, sym, u, price):
        rc, eng, ex = u["ic"].get("reinvest"), u["eng"], u["ex"]
        if not (rc and rc.get("enabled") and eng):
            return []
        rpath = self._rpath(sym)
        if u["rein"] is None and (eng.L.reinvest_balance > 0 or os.path.exists(rpath)):
            start = u["meta"].get("reinvest_start") or rc.get("start_price") or \
                eng.rnd(rc.get("start_pct", 0.5) * max([price] + [o.price for o in eng._open()]))
            u["meta"]["reinvest_start"] = start          # frozen, so the ladder never chases price
            rcfg = InstrumentConfig(
                symbol=sym, tick=ex.tick, contract_size=ex.contract_value,
                rules=[SpacingRule(**r) for r in rc["rules"]], order_qty=rc.get("order_qty", 1),
                start_lots=0, live_buys=rc.get("live_buys", 40), max_pending=rc.get("max_pending", 30),
                max_inventory=rc.get("max_inventory", 1000), fee_rate=u["cfg"].fee_rate,
                leverage=u["cfg"].leverage)
            ledger = Ledger.from_json(open(rpath).read()) if os.path.exists(rpath) else None
            u["rein"] = ReinvestEngine(rcfg, Scoped(u["router"], f"sb-R-{sym}-"), start, eng, ledger,
                                       merge_group=rc.get("merge_group", 5),
                                       keep_near=rc.get("keep_near", 3))
        if u["rein"] is None:
            return []
        u["rein"].L.mode = u.get("effective_mode", self._mode(sym))
        acts = u["rein"].tick(price)
        self._write(rpath, u["rein"].L.to_json())
        return acts

    CFG_KEYS = ("order_qty", "start_lots", "total_capital", "leverage", "max_live_sells", "grow_pct", "inventory_cap", "ceiling_price", "flat_sells", "compound", "sync_position", "auto_split", "order_range_pct", "max_deploy_frac", "live_buys",
                "max_pending", "max_inventory", "fee_rate", "sweep_pct", "adopt_lots")

    def _apply(self, cfg, ic):
        """Copy settings from the app/config into a live InstrumentConfig (takes effect next tick)."""
        for k in self.CFG_KEYS:
            if k in ic:
                setattr(cfg, k, ic[k])
        cfg.rules = [SpacingRule(**r) for r in ic["rules"]]
        cfg.adopt_enabled = bool(ic.get("adopt_manual", True))

    def _build(self, sym, ic):
        ex = DeltaExchange(self.client, sym)
        router = FillRouter(ex)                        # lets main + reinvest engines share one account feed
        mex = Scoped(router, f"sb-{sym}-")
        cfg = InstrumentConfig(symbol=sym, tick=ex.tick, contract_size=ex.contract_value,
                               rules=[SpacingRule(**r) for r in ic["rules"]])
        self._apply(cfg, ic)
        lpath, mpath = self._paths(sym)
        meta = json.load(open(mpath)) if os.path.exists(mpath) else {}
        if meta.pop("idle", None):                     # a Start after a "grid complete" that could not switch itself off
            meta.pop("complete", None)
            self.set_mode(sym, "run")
        if not meta:                                   # first run: ignore everything bought before now
            meta = {"since_us": int(time.time() * 1e6), "anchor": ic.get("anchor")}
        ledger = None
        if os.path.exists(lpath):
            try:
                ledger = Ledger.from_json(open(lpath).read())
            except Exception as e:                     # never lay a new grid over a record we cannot read
                raise SystemExit(f"{sym}: the bot's record ({lpath}) is damaged ({type(e).__name__}); not starting, "
                                 "so nothing is placed. Restore it from state-backups or ask for help.")
        fresh_mark = os.path.join(self.dir, f"{sym}.fresh_grid")     # written by "Start fresh grid": lay a new grid at today's price
        old_mark = os.path.join(self.dir, f"{sym}.keep_grid")        # older repairs left this one; it means nothing now
        fresh = os.path.exists(fresh_mark) and ledger is not None
        eng = None
        if ledger or meta.get("anchor"):
            eng = Engine(cfg, mex, meta["anchor"], ledger)
            if ledger:
                eng.catch_up()                         # settle fills that happened while we were down
                px = None
                if fresh and cfg.sync_position and not eng._mine():        # only when you asked for it
                    pos = ex.position()
                    if pos is not None:
                        px = ex.price()
                        n = eng.rebuild_from_position(pos[0], px, pos[1])
                        meta["anchor"] = eng.anchor
                        cfg.max_inventory = max(cfg.max_inventory, pos[0])
                        log.info("%s: fresh grid laid from %s held lots (average entry %s) at today's price %s", sym, pos[0], pos[1], px)
                    else:
                        log.warning("%s: could not read the position; kept the saved grid", sym)
                else:                                                     # every other start keeps the saved grid and its prices
                    try:
                        px = ex.price()
                        moved = eng.check_step(px)                        # Step changed since the grid was laid: the whole grid follows
                        if moved:
                            log.info("%s: Step changed, %s sell(s) laid again on the new step", sym, moved)
                    except Exception as e:
                        log.warning("%s: could not check the step (%s); kept the saved grid", sym, e)
                    if not eng._mine():                                   # nothing live: bring the record in line with Delta's lots
                        pos = ex.position()
                        if pos is not None and px is not None:
                            if pos[0] > eng.held():                       # lots bought by hand: they get their sells
                                n = eng.adopt_extra(pos[0] - eng.held(), px, pos[1])
                                cfg.max_inventory = max(cfg.max_inventory, pos[0])
                                log.info("%s: %s lot(s) bought outside the bot got their sells", sym, n)
                            elif pos[0] < eng.held():                     # lots sold by hand: their highest sells go
                                n = eng.retire_extra(pos[0])
                                log.info("%s: %s lot(s) sold outside the bot; their highest sells were dropped", sym, n)
                        log.info("%s: start, orders are laid at the saved prices (no new grid)", sym)
        elif ic.get("autostart") and ic.get("adopt_position"):
            ap = dict(ic["adopt_position"])            # trade lots you already hold
            if ap.get("auto"):
                pos = ex.position()
                if pos is None or pos[0] < 1:
                    raise SystemExit(f"{sym}: cannot read an open long position from Delta (got {pos}); "
                                     "not starting, so no stray buy is placed")
                ap["lots"], ap["cost"] = pos[0], (ap.get("cost") or pos[1])
                cfg.max_inventory = max(cfg.max_inventory, pos[0])
            meta["anchor"] = ex.price()
            eng = Engine(cfg, mex, meta["anchor"])
            n = eng.adopt_position(ap["lots"], ap["cost"], meta["anchor"], ap.get("per_level", 1))
            log.info("%s: adopted %s existing lots (cost %s) as sells above %s", sym, n, ap["cost"], meta["anchor"])
        elif ic.get("autostart") and not ic.get("adopt_position"):   # start with a market buy at today's price
            meta["anchor"] = ic.get("ceiling_price") or ex.price()   # ceiling is on the grid lattice
            eng = Engine(cfg, mex, meta["anchor"])
            if cfg.sync_position:                      # no market buy: take over the lots you hold
                pos = ex.position()
                if pos and pos[0] > 0:
                    n = eng.adopt_extra(pos[0], ex.price(), pos[1])
                    cfg.max_inventory = max(cfg.max_inventory, pos[0])
                    log.info("%s: took over %s lots held on Delta (average entry %s)", sym, n, pos[1])
        for mk in (fresh_mark, old_mark):              # used once
            if os.path.exists(mk):
                try:
                    os.remove(mk)
                except OSError:
                    pass
        return {"cfg": cfg, "ex": ex, "mex": mex, "router": router, "eng": eng, "rein": None,
                "meta": meta, "next_scan": 0, "ic": ic}

    @staticmethod
    def _write(path, text):
        """Write a file so that a crash or power cut leaves the old one whole, never half of the new one."""
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def _save(self, sym, u):
        lpath, mpath = self._paths(sym)
        if u["eng"]:
            self._write(lpath, u["eng"].L.to_json())
        self._write(mpath, json.dumps(u["meta"]))

    # ---- one pass
    def step(self, sym, u):
        ex, cfg = u["ex"], u["cfg"]
        if cfg.adopt_enabled and time.time() >= u["next_scan"]:   # look for manual purchases
            u["next_scan"] = time.time() + self.conf.get("scan_seconds", 15)
            try:
                buys = ex.manual_buys(u["meta"]["since_us"])
            except Exception as e:                     # a failed scan must never stop trading
                log.warning("%s: manual-buy scan failed: %s", sym, e)
                buys = []
            for b in buys:
                u["meta"]["since_us"] = max(u["meta"]["since_us"], b["ts"])
                if b["qty"] != cfg.adopt_lots or not cfg.adopt_enabled:
                    log.info("%s: manual buy of %s lot(s) ignored (needs exactly %s)",
                             sym, b["qty"], cfg.adopt_lots)
                    continue
                if u["eng"] is None:                   # the purchase price defines the grid anchor
                    u["meta"]["anchor"] = b["price"]
                    u["eng"] = Engine(cfg, u["mex"], b["price"])
                if u["eng"].adopt_manual(f"manual-{b['id']}", b["qty"], b["price"]):
                    log.info("%s: adopted manual lot at %s", sym, b["price"])
        if u["eng"] is None:
            return                                     # armed, waiting for a manual 1-lot buy
        price = ex.price()
        mode = self._mode(sym)
        floor = u["ic"].get("floor_price")             # safety: no new buys below this market price
        if mode == "run" and floor and price < floor:
            mode = "pause"
            u["eng"]._alert(f"price {price} below floor {floor}: buying paused")
        u["eng"].L.mode = mode
        u["effective_mode"] = mode
        acts = u["eng"].tick(price) + self._reinvest(sym, u, price)
        for a in acts:
            log.info("%s: %s", sym, a)
        if cfg.sync_position and time.time() >= u.get("next_sync", 0):   # manual buys / sells on the account
            u["next_sync"] = time.time() + self.conf.get("sync_seconds", 5)
            pos = ex.position()
            if pos is not None:
                for a in u["eng"].reconcile(pos[0], price):
                    log.info("%s: %s", sym, a)
        self._grid_complete(sym, u, price)
        self._save(sym, u)

    # ---- stop when sold out
    def _systemd_stop(self):
        """Stop this bot's own service so it stays off. Returns True when that worked."""
        name = self.conf.get("secret_id")
        try:
            if subprocess.run(["sudo", "-n", "true"], timeout=20).returncode != 0:
                return False
            subprocess.Popen(["sudo", "-n", "systemctl", "disable", "--now", f"superbot@{name}"])
            return True
        except Exception:
            return False

    def _grid_complete(self, sym, u, price):
        """Stop_After_Lots: once the bot has held that many lots at once ("armed") and later holds none while the
        price is at or above the grid's top (Top_Price, else the price it started at), cancel every order and stop."""
        ic, eng, meta = u["ic"], u["eng"], u["meta"]
        n = int(ic.get("stop_after_lots") or 0)
        if not eng or (n <= 0 and not meta.get("complete")):
            return
        held = eng.held()
        if meta.get("complete"):                       # cancelling: mode is "stop" until nothing is left on Delta
            if eng._mine():
                return
            if meta.get("idle"):
                return
            return self._finish_complete(sym, u)
        if held >= n:
            meta["armed_stop"] = True
        level = ic.get("top_price") or meta.get("anchor")
        if meta.get("armed_stop") and held == 0 and level and price >= level:
            meta["complete"] = True
            self.set_mode(sym, "stop")
            eng._alert(f"Grid complete: everything is sold and the price {price} is at the top ({level}). "
                       f"Banked {eng.L.net:+.2f}. Orders cancelled; the bot stops.")
            log.info("%s: grid complete, cancelling orders and stopping", sym)

    def _finish_complete(self, sym, u):
        meta = u["meta"]
        stopper = getattr(self, "disable", None) or self._systemd_stop
        meta.pop("complete", None)
        meta.pop("armed_stop", None)
        self.set_mode(sym, "run")                      # so a later Start trades again from a clean slate
        self._save(sym, u)
        if not stopper():                              # could not switch the service off: stay idle, never rebuy
            meta["complete"] = meta["idle"] = True
            self.set_mode(sym, "stop")
            log.warning("%s: grid complete but the service could not be stopped; staying idle. Use: bot stop %s",
                        sym, self.conf.get("secret_id"))
            self._save(sym, u)

    # ---- management (used by the control API)
    def tick_all(self):
        for sym, u in list(self.units.items()):
            try:
                self.step(sym, u)
                problem = u["eng"].last_error if u.get("eng") else None
                u["error"] = friendly_error(problem) if problem else None
            except Exception as e:
                u["error"] = friendly_error(e)
                self._report(sym, u, e, trace=not type(e).__name__ == "DeltaError")
                continue
            if u["error"]:
                self._report(sym, u, None)
                if u["eng"]:
                    u["eng"]._alert(u["error"])
            else:
                u.pop("last_report", None)

    def _report(self, sym, u, exc, trace=False):
        """One plain line per problem (again every 5 minutes), not a traceback every few seconds."""
        key, now = u["error"], time.time()
        last = u.get("last_report")
        if last and last[0] == key and now - last[1] < 300:
            return
        u["last_report"] = (key, now)
        if trace:
            log.error("%s: step failed, will retry: %s", sym, key, exc_info=exc)
        else:
            log.warning("%s: %s", sym, key)

    def set_mode(self, sym, mode):
        assert mode in ("run", "pause", "stop")
        p = os.path.join(self.dir, "control.json")
        try:
            d = json.load(open(p))
        except (OSError, ValueError):
            d = {}
        d[sym] = mode
        tmp = p + ".tmp"
        json.dump(d, open(tmp, "w"))
        os.replace(tmp, p)

    def sync(self, instruments):
        """Make the running units match the saved instrument settings (add / update / remove)."""
        self.conf["instruments"] = instruments
        for sym, ic in instruments.items():
            u = self.units.get(sym)
            if u:
                u["ic"] = ic
                self._apply(u["cfg"], ic)
                if u.get("eng"):                       # Step changed while running: the whole grid follows, at once
                    try:
                        moved = u["eng"].check_step(u["ex"].price())
                        if moved:
                            log.info("%s: Step changed, %s sell(s) laid again on the new step", sym, moved)
                            self._save(sym, u)
                    except Exception as e:
                        log.warning("%s: could not apply the new step yet (%s)", sym, e)
                if u["rein"]:
                    u["rein"].merge_group = (ic.get("reinvest") or {}).get("merge_group", 5)
            elif ic.get("armed"):
                self.units[sym] = self._build(sym, ic)
        for sym in list(self.units):
            if sym not in instruments:
                self.remove(sym)

    def remove(self, sym):
        """Cancel the bot's open orders for the instrument and stop managing it.
        Lots already bought stay on the account (and in the saved ledger) untouched."""
        u = self.units.get(sym)
        if not u:
            return
        self.set_mode(sym, "stop")
        try:
            self.step(sym, u)
        except Exception:
            log.exception("%s: cleanup failed", sym)
        self.units.pop(sym, None)

    def status(self):
        out = {}
        for sym, u in self.units.items():
            e, r = u["eng"], u["rein"]
            row = {"mode": self._mode(sym), "effective_mode": u.get("effective_mode"),
                   "started": e is not None, "error": u.get("error")}
            if e:
                s = e.summary()
                row.update(s)
                row["open_orders"] = len(e._mine())
                row["cycles_done"] = sum(o.done for o in e.L.obls.values())
            if r:
                rs = r.summary()
                row["reinvest"] = {"held_lots": rs["held_lots"], "realised_net": rs["realised_net"],
                                   "open_orders": len(r._mine()), "funds": round(r.funds(), 4)}
            out[sym] = row
        return out

    def run(self):
        while True:
            self.tick_all()
            time.sleep(self.conf.get("poll_seconds", 5))


def preview(conf, client):
    """Print what the grid would look like. Places NO orders."""
    from superbot_core import split_orders
    for sym, ic in conf["instruments"].items():
        ex = DeltaExchange(client, sym)
        px = ex.price(); r = ic["rules"][0]; step = r["buy_step"]
        lev = ic.get("leverage", 1)
        lot = ex.contract_value * px * ic.get("order_qty", 1) / lev      # margin per lot
        pos = ex.position() if ic.get("sync_position") else None
        held = pos[0] if pos else 0
        room = max(0, ic["max_inventory"] - held)
        rng = ic.get("order_range_pct", 0)
        if ic.get("auto_split"):
            from superbot_core import split_counts
            need_s = held if not rng else min(held, int(px * rng / 100 / max(r["sell_step"], ex.tick)))
            need_b = -(-room // max(ic.get("order_qty", 1), 1))
            if rng:
                need_b = min(need_b, int(px * rng / 100 / max(step, ex.tick)))
            ns, nb = split_counts(need_s, need_b, ic["max_pending"],
                                  ic.get("max_live_sells", 10**6), ic["live_buys"])
        else:
            ns, nb = min(held, ic.get("max_live_sells", 10**6)), min(ic["live_buys"], room)
        lv = []; p = ex.tick * round(px / ex.tick)
        for _ in range(nb):
            p = round(round((p - step) / ex.tick) * ex.tick, 8)
            if p <= 0: break
            lv.append(p)
        print(f"{sym}: price {px}  tick {ex.tick}  contract_value {ex.contract_value}")
        if ic.get("sync_position"):
            print(f"  position read from Delta: {pos}  (lots, average entry)")
        print(f"  Max_Position {ic['max_inventory']}   held {held}   room to buy {room}")
        print(f"  order limit {ic['max_pending']}" + (f", only orders within {rng:g}% of the price stay live" if rng else "")
              + f" -> {ns} live sells + {len(lv)} live buys")
        print(f"  step {step} / counter {r['sell_step']}   1 lot needs ~ {lot:.4f} USD margin at {lev:g}x")
        if lv:
            print(f"  buy levels that will be live: {len(lv)}  ({lv[0]} ... {lv[-1]})")
            print(f"  deepest live buy is {100*(px-lv[-1])/px:.1f}% below market")
        else:
            print("  no buy levels (Max_Position reached, or step too large)")
        print(f"  all {ic['max_inventory']} lots held would need ~ {ic['max_inventory'] * lot:.2f} USD margin at today's price")
        print(f"  profit per lot per cycle ~ {r['sell_step']*ex.contract_value:.4f} USD before fees")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--config")
    g.add_argument("--secret", help="bot name: settings from state-NAME/settings.json (keys from its account secret); old bots: the secret NAME")
    ap.add_argument("--region", default="ap-south-1")
    ap.add_argument("--live", action="store_true", help="use real account (default: demo/testnet)")
    ap.add_argument("--preview", action="store_true", help="show the grid, place nothing")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if a.secret:
        key, sec, d = load_bot(a.secret, a.region)
        conf = conf_from_secret(d, a.secret)
        if conf["ignored_rows"]:
            log.warning("ignored rows in secret %s (not used by the bot): %s", a.secret, ", ".join(conf["ignored_rows"]))
        state = f"state-{a.secret}"
    else:
        conf = json.load(open(a.config))
        key, sec, _ = load_secret(conf["secret_id"], conf.get("region", a.region))
        state = "state"
    client = DeltaClient(key, sec, PROD if a.live else TESTNET)
    if a.preview:
        preview(conf, client)
        raise SystemExit
    log.info("starting on %s", "PRODUCTION" if a.live else "TESTNET")
    Runner(conf, client, state).run()
