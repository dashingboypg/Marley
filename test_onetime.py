import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import onetime as ot
import test_marley_api as t
m = t.m


def plan(buy=None, sell=None, rnd=0.2, price=10.0, tick=0.001, position=0, open_sell=0, open_orders=0, free=1000.0, cap=90, lev=10.0, entry=None):
    return ot.build_plan(buy and ot.parse_side(buy, "buy"), sell and ot.parse_side(sell, "sell"), rnd, price=price, tick=tick,
                         contract=1.0, leverage=lev, position=position, open_sell_lots=open_sell, open_orders=open_orders,
                         free_margin=free, cap=cap, entry=entry)


def test_prices_round_to_point_two_and_never_repeat():
    p = plan(buy={"top": 9.9, "bottom": 9.0, "step": 0.15, "lots": 1})
    prices = [x for x, _ in p["buys"]]
    assert all(abs(x / 0.2 - round(x / 0.2)) < 1e-6 for x in prices)
    assert len(prices) == len(set(prices)) and prices == sorted(prices, reverse=True)


def test_rounding_is_never_finer_than_the_tick_and_blank_means_tick():
    assert ot.unit_for(0.01, 0.05) == 0.05
    assert ot.unit_for(0, 0.05) == 0.05
    assert ot.unit_for(0.2, 0.05) == 0.2


def test_buys_only_below_price_sells_only_above_and_it_says_so():
    p = plan(buy={"top": 10.4, "bottom": 9.4, "step": 0.2, "lots": 2}, sell={"from": 9.6, "to": 10.6, "step": 0.2, "lots": 1}, position=50)
    assert max(x for x, _ in p["buys"]) < 10.0 and min(x for x, _ in p["sells"]) > 10.0
    assert len(p["notes"]) == 2 and p["ok"]


def test_sells_are_limited_to_lots_held_no_short_selling():
    p = plan(sell={"from": 10.2, "to": 11.0, "step": 0.2, "lots": 2}, position=5)          # 5 levels x 2 = 10 lots
    assert not p["ok"] and "reduce-only" in p["errors"][0]
    assert plan(sell={"from": 10.2, "to": 11.0, "step": 0.2, "lots": 2}, position=10)["ok"]
    assert not plan(sell={"from": 10.2, "to": 11.0, "step": 0.2, "lots": 2}, position=10, open_sell=2)["ok"]


def test_margin_shortfall_and_order_limit_stop_everything():
    p = plan(buy={"top": 9.8, "bottom": 9.0, "step": 0.2, "lots": 10}, free=20.0)
    assert not p["ok"] and "short" in p["errors"][0] and p["margin"] > 20
    p = plan(buy={"top": 9.8, "bottom": 5.0, "step": 0.2, "lots": 1}, cap=10)
    assert not p["ok"] and "limit" in p["errors"][0]
    assert not plan(buy={"top": 9.8, "bottom": 9.0, "step": 0.2, "lots": 1}, open_orders=88, cap=90)["ok"]


def test_bad_input_is_a_plain_error():
    for bad in ({"top": "x", "bottom": 1, "step": 1}, {"top": 5, "bottom": 9, "step": 1}, {"top": 9, "bottom": 5, "step": 0}):
        try:
            ot.parse_side(bad, "buy")
            assert False
        except ValueError:
            pass
    assert ot.parse_side({"top": "", "bottom": "", "step": ""}, "buy") is None


class FakeDelta:
    def __init__(self, position=20):
        self.position, self.placed, self.cancelled = position, [], 0
        self.mine = [{"id": 1, "side": "buy", "price": 9.0, "lots": 1}]

    def state(self, key, secret, sym):
        return {"price": 10.0, "tick": 0.001, "contract": 1.0, "position": self.position, "open_sell_lots": 0,
                "open_orders": 3, "mine": self.mine}

    def place(self, key, secret, sym, buys, sells, batch):
        self.placed.append((sym, buys, sells))
        return {"placed": len(buys) + len(sells), "failed": [], "stopped_early": False, "not_tried": 0}

    def cancel(self, key, secret, sym):
        self.cancelled += 1
        return {"cancelled": 1, "failed": 0}


def onetime_app(fake, running=False):
    m.save_users({"bhavu": {"pw": m.hash_pw("correct horse battery"), "bots": ["BhavuSox"], "tv": 0},
                  "me": {"pw": m.hash_pw("another long password"), "bots": ["SKSNXX"], "tv": 0}})
    app = m.create_app(secrets_client=t.FakeSecrets(), sign_key="test-key", active=lambda n: running, price=lambda s: 10.0,
                       account_view=lambda k, s: {"asset": "USD", "balance": 500.0, "available": 420.0}, onetime=fake,
                       symbol_ok=lambda s: s in {"ETHUSD", "SNXXBUSD"})
    c = app.test_client()
    return c, t.login(c)[1]


BODY = {"buy": {"top": 9.8, "bottom": 9.0, "step": 0.2, "lots": 1}, "sell": {"from": 10.2, "to": 10.6, "step": 0.2, "lots": 1}, "round": "0.2"}


def test_preview_places_nothing_and_place_needs_confirm():
    f = FakeDelta()
    c, h = onetime_app(f)
    r = c.post("/api/onetime/BhavuSox/preview", headers=h, json=BODY).get_json()
    assert r["ok"] and r["orders"] == 8 and f.placed == []
    assert c.post("/api/onetime/BhavuSox/place", headers=h, json=BODY).status_code == 400
    assert f.placed == []
    out = c.post("/api/onetime/BhavuSox/place", headers=h, json={**BODY, "confirm": True}).get_json()
    assert out["placed"] == 8 and len(f.placed) == 1 and len(f.placed[0][2]) == 3


def test_refused_while_a_bot_runs_on_the_instrument():
    f = FakeDelta()
    c, h = onetime_app(f, running=True)
    r = c.post("/api/onetime/BhavuSox/preview", headers=h, json=BODY).get_json()
    assert not r["ok"] and "running" in r["errors"][0]
    assert c.post("/api/onetime/BhavuSox/place", headers=h, json={**BODY, "confirm": True}).status_code == 400
    assert f.placed == []


def test_sells_beyond_the_position_are_refused_by_the_server():
    f = FakeDelta(position=1)
    c, h = onetime_app(f)
    r = c.post("/api/onetime/BhavuSox/place", headers=h, json={**BODY, "confirm": True})
    assert r.status_code == 400 and f.placed == []


def test_other_users_bot_and_cancel():
    f = FakeDelta()
    c, h = onetime_app(f)
    assert c.post("/api/onetime/SKSNXX/preview", headers=h, json=BODY).status_code == 404
    assert c.post("/api/onetime/BhavuSox/cancel", headers=h).get_json()["cancelled"] == 1 and f.cancelled == 1
    s = c.get("/api/onetime/BhavuSox", headers=h).get_json()
    assert s["round"] == 0.2 and s["mine"] == f.mine and s["blocked"] is False


def test_a_second_bot_on_the_same_account_and_instrument_cannot_start_or_restart():
    c, sec, calls = t.setup(tmp_bots=("BhavuSox", "Twin"), active=lambda n: n == "BhavuSox")
    sec.d["Twin"] = dict(sec.d["BhavuSox"])
    _, h = t.login(c)
    for act in ("start", "restart", "repair", "fresh"):
        r = c.post(f"/api/bots/Twin/{act}", headers=h, json={})
        assert r.status_code == 409 and "same Delta account" in r.get_json()["error"], act
    assert calls == []
    assert c.post("/api/bots/BhavuSox/restart", headers=h, json={}).status_code == 200      # itself is not its own twin


def test_fresh_grid_is_an_action_and_only_one_command_runs_per_bot():
    c, _, calls = t.setup()
    _, h = t.login(c)
    assert c.post("/api/bots/BhavuSox/fresh", headers=h, json={}).status_code == 200 and calls[-1][0] == "fresh"
    c2, _, calls2 = t.setup()
    _, h2 = t.login(c2)
    import threading
    started, release = threading.Event(), threading.Event()
    def slow(cmd, name, extra=None):
        started.set(); release.wait(5); return 0, "ok"
    app = m.create_app(secrets_client=t.FakeSecrets(), bot_runner=slow, active=lambda n: False, price=lambda s: 1.0,
                       sign_key="test-key", contract=lambda s: 0.1)
    cc = app.test_client()
    hh = t.login(cc)[1]
    out = {}
    th = threading.Thread(target=lambda: out.update(first=cc.post("/api/bots/BhavuSox/restart", headers=hh, json={}).status_code))
    th.start(); started.wait(5)
    assert cc.post("/api/bots/BhavuSox/restart", headers=hh, json={}).status_code == 409         # the second tap
    release.set(); th.join()
    assert out["first"] == 200


def test_risk_numbers_match_the_sums_and_include_lots_already_held():
    # 30 buys 13.8 -> 8.0 step 0.2, 1 lot each, lot size 1, 20x: loss = 0.2*(0+..+29) = 87
    p = plan(buy={"top": 13.8, "bottom": 8.0, "step": 0.2, "lots": 1}, price=13.82, lev=20.0, free=137.45)
    r = p["risk"]
    assert r["bottom"] == 8.0 and r["lots"] == 30 and r["loss"] == 87.0
    assert abs(r["keep"] - (87 + 30 * 8.0 / 20) * 1.1) < 0.02 and not r["short"] and r["shortfall"] == 0
    held = plan(buy={"top": 13.8, "bottom": 8.0, "step": 0.2, "lots": 1}, price=13.82, lev=20.0, free=137.45, position=12, entry=14.0)
    assert abs(held["risk"]["loss"] - (87 + 12 * 6.0)) < 0.01 and held["risk"]["lots"] == 42


def test_a_free_margin_below_keep_at_least_warns_but_still_allows_placing():
    p = plan(buy={"top": 13.8, "bottom": 8.0, "step": 0.2, "lots": 1}, price=13.82, lev=20.0, free=50.0)
    assert p["ok"] and p["risk"]["short"] and p["risk"]["shortfall"] > 0 and any("liquidate" in n for n in p["notes"])
    assert plan(sell={"from": 10.2, "to": 11.0, "step": 0.2, "lots": 1}, position=10)["risk"]["keep"] == 0.0


def test_any_instrument_can_be_used_and_the_running_block_follows_the_instrument():
    f = FakeDelta()
    c, h = onetime_app(f, running=True)                                  # a bot runs, on BhavuSox's own instrument
    own = c.post("/api/onetime/BhavuSox/preview", headers=h, json=BODY).get_json()
    assert not own["ok"]
    other = c.post("/api/onetime/BhavuSox/preview", headers=h, json={**BODY, "symbol": "ETHUSD", "leverage": "5"}).get_json()
    assert other["symbol"] == "ETHUSD" and other["ok"] is True          # nothing runs on ETHUSD
    out = c.post("/api/onetime/BhavuSox/place", headers=h, json={**BODY, "symbol": "ETHUSD", "confirm": True}).get_json()
    assert out["placed"] == 8 and f.placed[0][0] == "ETHUSD"
    assert c.post("/api/onetime/BhavuSox/preview", headers=h, json={**BODY, "symbol": "NOPE"}).status_code == 400
    assert c.get("/api/onetime/BhavuSox?symbol=ETHUSD", headers=h).get_json()["symbol"] == "ETHUSD"


def test_account_value_is_deltas_own_net_equity_when_it_gives_one():
    m.save_users({"bhavu": {"pw": m.hash_pw("correct horse battery"), "bots": ["BhavuSox"], "tv": 0}})
    def home(av):
        app = m.create_app(secrets_client=t.FakeSecrets(), sign_key="test-key", active=lambda n: False, price=lambda s: 10.0,
                           account_view=lambda k, s: av, delta_view=lambda k, s, sym: {"lots": 2, "entry": 10.0, "buys": [], "sells": [], "upl": -1.0, "mark": 9.5})
        c = app.test_client()
        return c.get("/api/home", headers=t.login(c)[1]).get_json()["totals"]
    d = home({"asset": "USD", "balance": 500.0, "available": 400.0, "equity": 512.34})
    assert d["equity"] == 512.34 and d["equity_from"] == "delta" and d["balance"] == 500.0
    e = home({"asset": "USD", "balance": 500.0, "available": 400.0, "equity": None})
    assert e["equity"] == 499.0 and e["equity_from"] == "estimate"
