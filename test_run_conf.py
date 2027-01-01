import os, json, tempfile
import pytest
from superbot_core import *
from superbot_run import conf_from_secret, friendly_error, ROWS


def sec(**kw):
    d = {"API_Key": "k", "API_Secret": "s", "Symbol": "SOXLBUSD", "Step": "1", "Max_Position": "100"}
    d.update(kw)
    return d


def test_only_known_rows_are_read_and_old_rows_are_ignored():
    old = dict(Ceiling_Price="50", Live_Buys="5", Max_Live_Sells="3", Flat_Sells="true", Grow_Pct="2", Capital="10",
               Deploy_Pct="0.1", Sweep_Pct="0", Adopt_Lots="40", Entry_Price="38", Reinvest="true", Start_Lots="9")
    plain = conf_from_secret(sec(), "X")["instruments"]["SOXLBUSD"]
    with_old = conf_from_secret(sec(**old), "X")
    assert with_old["instruments"]["SOXLBUSD"] == plain, "old rows must not change anything"
    assert set(with_old["ignored_rows"]) == {k.lower() for k in old}


def test_defaults_and_rows():
    c = conf_from_secret(sec(counter_step="0.5", order_size="2", leverage="4.5", max_open_orders="60",
                             order_range_pct="20", compound="TRUE", floor_price="30"), "X")["instruments"]["SOXLBUSD"]
    r = c["rules"][0]
    assert (r["buy_step"], r["sell_step"]) == (1.0, 0.5)
    assert c["order_qty"] == 2 and c["leverage"] == 4.5 and c["max_pending"] == 60 and c["order_range_pct"] == 20
    assert c["compound"] and c["sweep_pct"] == 1.0 and c["floor_price"] == 30 and c["max_inventory"] == 100
    assert c["sync_position"] and c["auto_split"] and not c["reinvest"]["enabled"]
    d = conf_from_secret(sec(), "X")["instruments"]["SOXLBUSD"]
    assert d["rules"][0]["sell_step"] == 1.0 and d["order_qty"] == 1 and d["order_range_pct"] == 10
    assert not d["compound"] and "floor_price" not in d


def test_missing_required_row_stops_the_bot():
    for k in ("Symbol", "Step", "Max_Position"):
        d = sec(); d.pop(k)
        with pytest.raises(SystemExit):
            conf_from_secret(d, "X")


def test_every_row_the_app_writes_is_a_known_row():
    import marley_api
    assert {k.lower() for k in marley_api.EDITABLE} <= {r.lower() for r in ROWS}


def test_friendly_error_words():
    class DeltaError(Exception):
        pass
    msg = friendly_error(DeltaError("only_reduce_only_orders_allowed {'code': 'only_reduce_only_orders_allowed'}"))
    assert "only closing orders" in msg and "resume by themselves" in msg
    assert friendly_error(RuntimeError("boom")) == "RuntimeError: boom"


class RefusingBuys(SimExchange):
    """Delta in reduce-only mode: sells work, buys are refused."""
    def place(self, cid, side, price, qty):
        if side == "B":
            raise RuntimeError("only_reduce_only_orders_allowed")
        return super().place(cid, side, price, qty)


def test_refused_buys_do_not_stop_the_sells_or_the_rest_of_the_tick():
    cfg = InstrumentConfig(symbol="SOXLBUSD", tick=0.01, contract_size=0.1,
                           rules=[SpacingRule(0, 1e9, 1.0, 1.0)], order_qty=1, start_lots=0,
                           total_capital=1e12, max_deploy_frac=1.0, leverage=4.5, max_pending=50,
                           max_inventory=110, sync_position=True, auto_split=True, live_buys=10**6,
                           max_live_sells=10**6)
    ex = RefusingBuys(39.4)
    eng = Engine(cfg, ex, anchor=39.4)
    eng.adopt_extra(20, 39.4, 38.31)
    acts = eng.tick(39.4)
    assert any(a[0] == "place" and a[2] == "S" for a in acts), "sells must still be placed"
    assert any(a[0] == "rejected" for a in acts)
    assert "only_reduce_only" in eng.last_error
    assert not [c for c, b in eng.L.buys.items() if b["source"] == "bot" and c not in eng._mine()], "no phantom buys"
    n_before = len(eng._mine())
    again = eng.tick(39.4)                                   # within the pause: no new attempts at buying
    assert not any(a[0] == "rejected" for a in again)
    ex.place = lambda cid, side, price, qty: SimExchange.place(ex, cid, side, price, qty)   # Delta lifts it
    eng._buy_pause_until = 0
    eng.tick(39.4)
    assert eng.last_error is None and len(eng._mine()) > n_before


def test_stop_after_lots_rows_are_read():
    from superbot_run import conf_from_secret
    base = {"Symbol": "SOXLBUSD", "Step": "1", "Max_Position": "200"}
    ic = conf_from_secret(dict(base), "b")["instruments"]["SOXLBUSD"]
    assert "stop_after_lots" not in ic and "top_price" not in ic          # blank = never stops
    ic = conf_from_secret({**base, "Stop_After_Lots": "20", "Top_Price": "170"}, "b")["instruments"]["SOXLBUSD"]
    assert ic["stop_after_lots"] == 20 and ic["top_price"] == 170.0
    ic = conf_from_secret({**base, "Stop_After_Lots": ""}, "b")["instruments"]["SOXLBUSD"]
    assert "stop_after_lots" not in ic


def test_grid_complete_arms_after_n_lots_then_stops_when_sold_out_at_the_top():
    import json, os, tempfile
    from superbot_run import Runner

    class L:
        net = 12.5
        def to_json(s): return "{}"
    class Eng:
        def __init__(s): s.h, s.open, s.alerts, s.L = 0, [], [], L()
        def held(s): return s.h
        def _mine(s): return s.open
        def _alert(s, m): s.alerts.append(m)

    d = tempfile.mkdtemp()
    r = Runner({"instruments": {}, "secret_id": "bot1"}, None, state_dir=d)
    mode = lambda: json.load(open(os.path.join(d, "control.json"))).get("SYM", "run") if os.path.exists(os.path.join(d, "control.json")) else "run"
    stops = []
    r.disable = lambda: stops.append(1) or True
    e = Eng()
    u = {"ic": {"stop_after_lots": 3}, "eng": e, "meta": {"anchor": 100.0}}
    e.h = 1
    r._grid_complete("SYM", u, 150)                  # fewer lots than N: not armed
    e.h = 0
    r._grid_complete("SYM", u, 150)                  # sold out above the start, but never armed: keeps running
    assert not u["meta"].get("complete") and not stops
    e.h = 3
    r._grid_complete("SYM", u, 90)
    assert u["meta"]["armed_stop"]
    e.h = 2
    r._grid_complete("SYM", u, 150)                  # still holding: nothing
    e.h = 0
    r._grid_complete("SYM", u, 99)                   # sold out but below the top: nothing
    assert not u["meta"].get("complete")
    r._grid_complete("SYM", u, 100)                  # sold out at the top: cancel everything
    assert u["meta"]["complete"] and mode() == "stop" and e.alerts and not stops
    e.open = ["order"]
    r._grid_complete("SYM", u, 100)                  # orders still on Delta: wait
    assert not stops
    e.open = []
    r._grid_complete("SYM", u, 100)                  # nothing left: switch the service off, reset for a later Start
    assert stops == [1] and mode() == "run" and not u["meta"].get("complete") and not u["meta"].get("armed_stop")

    # top price setting wins over the start price; blank setting means it never stops
    e2 = Eng(); u2 = {"ic": {"stop_after_lots": 2, "top_price": 170.0}, "eng": e2, "meta": {"anchor": 100.0}}
    e2.h = 5; r._grid_complete("SYM", u2, 120); e2.h = 0
    r._grid_complete("SYM", u2, 150)
    assert not u2["meta"].get("complete")
    r._grid_complete("SYM", u2, 171)
    assert u2["meta"]["complete"]
    u3 = {"ic": {}, "eng": Eng(), "meta": {"anchor": 100.0}}
    u3["eng"].h = 50; r._grid_complete("SYM", u3, 120); u3["eng"].h = 0; r._grid_complete("SYM", u3, 500)
    assert u3["meta"] == {"anchor": 100.0}

    # the service could not be switched off: stay idle, never trade again until a Start
    e4 = Eng(); u4 = {"ic": {"stop_after_lots": 1}, "eng": e4, "meta": {"anchor": 10.0}}
    r2 = Runner({"instruments": {}, "secret_id": "bot2"}, None, state_dir=tempfile.mkdtemp())
    r2.disable = lambda: False
    e4.h = 1; r2._grid_complete("SYM", u4, 9); e4.h = 0
    r2._grid_complete("SYM", u4, 11); r2._grid_complete("SYM", u4, 11)
    assert u4["meta"]["idle"] and u4["meta"]["complete"]


def test_repair_checks_lots_before_touching_anything():
    from superbot_core import Engine, InstrumentConfig, SpacingRule
    from test_superbot import SimExchange
    from repair_grid import assess
    cfg = InstrumentConfig(symbol="SNXXBUSD", tick=0.01, contract_size=1, rules=[SpacingRule(0, 1e9, 0.5, 0.5)],
                           order_qty=1, start_lots=0, total_capital=1e12, max_deploy_frac=1.0, leverage=1, max_pending=50,
                           max_inventory=10, sync_position=True, auto_split=True, live_buys=10**6, max_live_sells=10**6)
    eng = Engine(cfg, SimExchange(14.6), anchor=14.6)
    eng.adopt_extra(2, 14.6, 14.0)
    mine = {"id": 1, "side": "sell", "client_order_id": "sb-SNXXBUSD-R1-p-S1-g-3"}
    other = {"id": 2, "side": "sell", "client_order_id": "manual-1"}
    other2 = {"id": 3, "side": "buy", "client_order_id": None}
    ok = assess(eng.L, (2, 14.0), [mine, other, other2], "sb-SNXXBUSD-")
    assert ok["ok"] and ok["mine"] == [mine] and ok["others"] == 2 and len(ok["sells"]) == 2
    more = assess(eng.L, (3, 14.0), [], "sb-SNXXBUSD-")                        # bought by hand: allowed, they get sells
    assert more["ok"] and more["extra"] == 1 and ok["extra"] == 0
    fewer = assess(eng.L, (1, 14.0), [], "sb-SNXXBUSD-")                       # sold by hand: allowed, the highest sell goes
    assert fewer["ok"] and fewer["gone"] == 1 and fewer["extra"] == 0
    assert "could not read" in assess(eng.L, None, [], "sb-SNXXBUSD-")["why"]
    eng.L.obls.clear()
    assert "no lots" in assess(eng.L, (0, 0.0), [], "sb-SNXXBUSD-")["why"]


def _eng(step=0.5, cstep=0.5, price=14.6, **kw):
    from superbot_core import Engine, InstrumentConfig, SpacingRule
    from test_superbot import SimExchange
    cfg = InstrumentConfig(symbol="SNXXBUSD", tick=0.01, contract_size=1, rules=[SpacingRule(0, 1e9, step, cstep)],
                           order_qty=1, start_lots=0, total_capital=1e12, max_deploy_frac=1.0, leverage=1, max_pending=50,
                           max_inventory=10, sync_position=True, auto_split=True, live_buys=10**6, max_live_sells=10**6, **kw)
    return Engine(cfg, SimExchange(price), anchor=price), cfg


def test_a_restart_keeps_the_saved_sell_prices_and_a_step_change_lays_the_sells_again():
    from superbot_core import SpacingRule, Ledger, Engine
    e, cfg = _eng()
    e.adopt_extra(3, 14.6, 14.0)
    before = sorted(o.price for o in e._open())
    assert e.check_step(13.8) == 0                                   # same step: nothing moves, even with the price far below
    assert sorted(o.price for o in e._open()) == before
    e2 = Engine(cfg, e.ex, anchor=13.0, ledger=Ledger.from_json(e.L.to_json()))   # a restart: the saved anchor and sig win
    assert e2.anchor == e.anchor and e2.check_step(13.8) == 0 and sorted(o.price for o in e2._open()) == before
    cfg.rules = [SpacingRule(0, 1e9, 0.5, 0.2)]                      # Counter Step 0.5 -> 0.2
    assert e2.check_step(13.8) == 3
    after = sorted(o.price for o in e2._open())
    assert after[0] == before[0] and all(abs((b - a) - 0.2) < 1e-6 for a, b in zip(after, after[1:]))
    assert e2.check_step(13.8) == 0                                  # done once


def test_a_step_change_never_puts_a_sell_at_or_below_the_price():
    e, cfg = _eng()
    e.adopt_extra(2, 14.6, 14.0)
    lowest = min(o.price for o in e._open())
    from superbot_core import SpacingRule
    cfg.rules = [SpacingRule(0, 1e9, 0.5, 0.25)]
    e.check_step(lowest + 1.0)                                       # price has risen past the old lowest sell
    assert min(o.price for o in e._open()) > lowest + 1.0


def test_lots_sold_by_hand_drop_the_highest_sells_at_once():
    e, _ = _eng()
    e.adopt_extra(3, 14.6, 14.0)
    hi = max(o.price for o in e._open())
    assert e.retire_extra(2) == 1 and e.held() == 2 and hi not in {o.price for o in e._open()}
    assert e.retire_extra(5) == 0


def test_order_size_and_max_position_do_not_touch_the_levels_already_placed():
    e, cfg = _eng()
    e.adopt_extra(3, 14.6, 14.0)
    before = sorted((o.base, o.price) for o in e._open())
    cfg.order_qty, cfg.max_inventory = 5, 1                           # smaller Max Position than the lots held
    e.tick(14.6)
    assert sorted((o.base, o.price) for o in e._open()) == before
    sells = {o.price for c, o in e.ex.open_orders().items() if o.side == "S"}
    assert sells == {p for _, p in before}


def test_an_old_record_without_a_step_note_takes_todays_step_as_its_baseline():
    from superbot_core import Ledger, Engine
    import json
    e, cfg = _eng()
    e.adopt_extra(2, 14.6, 14.0)
    d = json.loads(e.L.to_json()); d.pop("sig")
    e2 = Engine(cfg, e.ex, anchor=14.6, ledger=Ledger.from_json(json.dumps(d)))
    assert e2.L.sig == [[0.0, 1e9, 0.5, 0.5]] and e2.check_step(14.6) == 0


class _FakeDx:
    """What Runner._build needs from the Delta adapter, on top of the simulator."""
    pos = (3, 14.0)
    def __init__(self, client, sym, *a, **k):
        from superbot_core import SimExchange
        self.sim = _FakeDx.sim
        self.tick, self.contract_value, self.product_id = 0.01, 1.0, 1
    def __getattr__(self, n):
        return getattr(self.sim, n)
    def position(self): return _FakeDx.pos
    def price(self): return self.sim.price


def _runner(tmp, monkeypatch, price=13.8):
    import superbot_run as sr
    from superbot_core import SimExchange
    _FakeDx.sim = SimExchange(price)
    monkeypatch.setattr(sr, "DeltaExchange", _FakeDx)
    ic = {"armed": True, "autostart": False, "rules": [{"price_min": 0, "price_max": 1e9, "buy_step": 0.5, "sell_step": 0.5}],
          "sync_position": True, "max_inventory": 10, "order_qty": 1, "anchor": 14.6}
    return sr, ic


def _saved_ledger(tmp, sym="SNXXBUSD"):
    e, cfg = _eng()
    e.adopt_extra(3, 14.6, 14.0)
    open(os.path.join(tmp, f"{sym}.ledger.json"), "w").write(e.L.to_json())
    open(os.path.join(tmp, f"{sym}.meta.json"), "w").write(json.dumps({"since_us": 1, "anchor": 14.6}))
    return sorted(o.price for o in e._open())


def test_plain_restart_keeps_the_saved_prices_even_when_the_price_has_fallen(monkeypatch):
    tmp = tempfile.mkdtemp()
    sr, ic = _runner(tmp, monkeypatch)
    want = _saved_ledger(tmp)
    r = sr.Runner({"instruments": {}, "secret_id": "b"}, None, state_dir=tmp)
    u = r._build("SNXXBUSD", ic)
    assert sorted(o.price for o in u["eng"]._open()) == want and want[0] > 14.6       # sells untouched, far above today's 13.8
    assert u["eng"].anchor == 14.6


def test_fresh_grid_is_the_only_start_that_moves_the_grid(monkeypatch):
    tmp = tempfile.mkdtemp()
    sr, ic = _runner(tmp, monkeypatch)
    _saved_ledger(tmp)
    open(os.path.join(tmp, "SNXXBUSD.fresh_grid"), "w").write("fresh")
    r = sr.Runner({"instruments": {}, "secret_id": "b"}, None, state_dir=tmp)
    u = r._build("SNXXBUSD", ic)
    assert min(o.price for o in u["eng"]._open()) < 14.6 and u["eng"].anchor == 13.8
    assert not os.path.exists(os.path.join(tmp, "SNXXBUSD.fresh_grid"))                # used once


def test_lots_bought_and_sold_by_hand_are_settled_at_start(monkeypatch):
    tmp = tempfile.mkdtemp()
    sr, ic = _runner(tmp, monkeypatch)
    want = _saved_ledger(tmp)
    _FakeDx.pos = (4, 14.0)
    u = sr.Runner({"instruments": {}, "secret_id": "b"}, None, state_dir=tmp)._build("SNXXBUSD", ic)
    got = sorted(o.price for o in u["eng"]._open())
    assert u["eng"].held() == 4 and set(want) <= set(got) and got[0] == 14.6      # the hand-bought lot: nearest sell minus a step
    _FakeDx.pos = (2, 14.0)
    u = sr.Runner({"instruments": {}, "secret_id": "b"}, None, state_dir=tmp)._build("SNXXBUSD", ic)
    assert u["eng"].held() == 2 and sorted(o.price for o in u["eng"]._open()) == want[:2]
    _FakeDx.pos = (3, 14.0)


def test_a_damaged_record_stops_the_bot_instead_of_laying_a_new_grid(monkeypatch):
    tmp = tempfile.mkdtemp()
    sr, ic = _runner(tmp, monkeypatch)
    _saved_ledger(tmp)
    open(os.path.join(tmp, "SNXXBUSD.ledger.json"), "w").write('{"obls": {"a": ')      # cut off in the middle
    with pytest.raises(SystemExit) as e:
        sr.Runner({"instruments": {}, "secret_id": "b"}, None, state_dir=tmp)._build("SNXXBUSD", ic)
    assert "damaged" in str(e.value) and len(_FakeDx.sim.orders) == 0


def test_the_record_is_written_whole_or_not_at_all(monkeypatch):
    tmp = tempfile.mkdtemp()
    sr, ic = _runner(tmp, monkeypatch)
    _saved_ledger(tmp)
    r = sr.Runner({"instruments": {}, "secret_id": "b"}, None, state_dir=tmp)
    u = r._build("SNXXBUSD", ic)
    r._save("SNXXBUSD", u)
    assert not [f for f in os.listdir(tmp) if f.endswith(".tmp")]
    from superbot_core import Ledger
    assert Ledger.from_json(open(os.path.join(tmp, "SNXXBUSD.ledger.json")).read()).anchor == 14.6


def test_a_step_change_copes_with_lots_that_carry_no_grid_level():
    from superbot_core import SpacingRule
    e, cfg = _eng()
    e.adopt_extra(2, 14.6, 14.0)
    o = e._open()[0]
    o.level = None                                              # a market-bought lot
    cfg.rules = [SpacingRule(0, 1e9, 0.5, 0.25)]
    assert e.check_step(13.8) == 2
