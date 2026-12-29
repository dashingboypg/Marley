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
