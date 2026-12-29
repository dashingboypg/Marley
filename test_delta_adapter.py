from superbot_core import Engine, InstrumentConfig, SpacingRule
from delta_adapter import DeltaError, DeltaExchange, dec, enc, sign


class FakeDelta:
    """Tiny in-memory stand-in for the documented Delta REST endpoints."""
    def __init__(self, price=2.26):
        self.orders, self.n, self.price, self.posted = {}, 0, price, []

    def request(self, method, path, params=None, body=None):
        ok = lambda r: {"success": True, "result": r}
        if path.startswith("/v2/products/"):
            return ok({"id": 7, "tick_size": "0.01", "contract_value": "1",
                       "contract_type": "perpetual_futures"})
        if method == "POST" and path == "/v2/orders":
            cid = body["client_order_id"]
            if any(o["client_order_id"] == cid for o in self.orders.values()):
                raise DeltaError("duplicate_client_order_id")
            self.posted.append(body)
            self.n += 1
            o = {"id": self.n, "client_order_id": cid, "size": body["size"],
                 "unfilled_size": body["size"], "side": body["side"], "state": "open",
                 "limit_price": body.get("limit_price"), "average_fill_price": None,
                 "updated_at": str(self.n)}
            if body["order_type"] == "market_order":
                o.update(unfilled_size=0, average_fill_price=str(self.price), state="closed")
            self.orders[self.n] = o
            return ok(dict(o))
        if method == "DELETE":
            for o in self.orders.values():
                if o["client_order_id"] == body["client_order_id"] and o["state"] == "open":
                    o["state"] = "cancelled"
                    return ok(dict(o))
            raise DeltaError("order_not_found")
        if path == "/v2/orders":
            return ok([dict(o) for o in self.orders.values() if o["state"] == "open"])
        if path == "/v2/orders/history":
            return ok([dict(o) for o in self.orders.values() if o["state"] != "open"])
        raise AssertionError(path)

    def fill(self, cid_plain, qty, price):
        o = next(o for o in self.orders.values() if dec(o["client_order_id"]) == cid_plain)
        prev = o["size"] - o["unfilled_size"]
        prev_avg = float(o["average_fill_price"] or 0)
        o["unfilled_size"] -= qty
        o["average_fill_price"] = str(round((prev_avg * prev + price * qty) / (prev + qty), 8))
        if o["unfilled_size"] == 0:
            o["state"] = "closed"


def make():
    fake = FakeDelta()
    ex = DeltaExchange(fake, "SNXXBUSD")
    ex.min_refresh = 0
    cfg = InstrumentConfig(symbol="SNXXBUSD", tick=ex.tick,
                           rules=[SpacingRule(0, 3, 0.10, 0.01)], order_qty=3, start_lots=1,
                           total_capital=100, max_deploy_frac=0.3, live_buys=2, adopt_enabled=True)
    return fake, ex, Engine(cfg, ex, anchor=2.26)


def test_signature_matches_openssl():  # docs sample signature is illustrative; openssl agrees with this value
    sig = sign("7b6f39dcf660ec1c7c664f612c60410a2bd0c258416b498bf0311f94228f",
               "GET", "1542110948", "/v2/orders", "?product_id=1&state=open", "")
    assert sig == "4e38dda3e6477092f360ba70399266d8145630b22bcc34c0ec7f804d5746877a", sig


def test_id_roundtrip():
    cid = "sb-SNXXBUSD-B216c0.S1~g0"
    assert dec(enc(cid)) == cid and "." not in enc(cid) and "~" not in enc(cid)


def test_start_partial_fill_ladder_and_sells_reduce_only():
    fake, ex, eng = make()
    eng.tick(2.26)
    assert eng.held() == 1                                     # started with one lot
    buy = next(c for c, o in eng._mine().items() if o.side == "B" and o.price == 2.16)
    fake.fill(buy, 1, 2.16); eng.tick(2.2)                     # first slice
    fake.fill(buy, 2, 2.16); eng.tick(2.16)                    # rest
    targets = sorted(o.price for o in eng._open() if o.cost == 2.16)
    assert targets == [2.17, 2.18, 2.19], targets
    sells = [b for b in fake.posted if b["side"] == "sell"]
    assert sells and all(b["reduce_only"] for b in sells)      # never opens a short
    ids = [o["client_order_id"] for o in fake.orders.values()]
    assert len(ids) == len(set(ids))                           # no duplicate ids
    assert eng.tick(2.16) == []                                # idempotent


def test_cancelled_buy_leaves_book_and_engine_recovers():
    fake, ex, eng = make()
    eng.tick(2.26)
    victim = next(o for o in fake.orders.values() if o["side"] == "sell")
    victim["state"] = "cancelled"                              # cancelled outside the bot
    acts = eng.tick(2.26)
    assert any(a[0] == "place" and a[2] == "S" for a in acts), acts
    assert eng.tick(2.26) == []


def test_manual_buy_scan_and_adoption():
    fake, ex, eng = make()
    fake.n += 1
    fake.orders[99] = {"id": 99, "client_order_id": "", "size": 1, "unfilled_size": 0,
                       "side": "buy", "state": "closed", "average_fill_price": "2.25",
                       "updated_at": "500"}
    found = ex.manual_buys(since_us=100)
    assert [(b["qty"], b["price"]) for b in found] == [(1, 2.25)]
    assert eng.adopt_manual("manual-99", 1, 2.25)
    eng.tick(2.26)
    assert any(o.source == "manual" for o in eng._open())


def test_runner_smoke_pause_stop_and_manual_start(tmp_path=None):
    import json, os, tempfile
    from superbot_run import Runner

    class Fake2(FakeDelta):
        def request(self, method, path, params=None, body=None):
            if path.startswith("/v2/tickers/"):
                return {"success": True, "result": {"quotes": {"best_bid": str(self.price - .005),
                                                               "best_ask": str(self.price + .005)}}}
            return super().request(method, path, params, body)

    fake = Fake2()
    d = tempfile.mkdtemp()
    conf = {"instruments": {"SNXXBUSD": {
        "armed": True, "autostart": False, "total_capital": 300, "max_deploy_frac": 0.5,
        "order_qty": 1, "start_lots": 1, "live_buys": 2, "max_inventory": 40,
        "rules": [{"price_min": 0, "price_max": 1e9, "buy_step": 0.1, "sell_step": 0.1}],
        "reinvest": {"enabled": True, "start_pct": 0.5, "rules": [
            {"price_min": 0, "price_max": 1e9, "buy_step": 0.01, "sell_step": 0.01}]}}}}
    r = Runner(conf, fake, state_dir=d)
    u = r.units["SNXXBUSD"]
    u["ex"].min_refresh = 0
    r.step("SNXXBUSD", u)
    assert u["eng"] is None and not fake.orders                # armed, waiting for a manual buy
    fake.orders[50] = {"id": 50, "client_order_id": "", "size": 1, "unfilled_size": 0,
                       "side": "buy", "state": "closed", "average_fill_price": "2.25",
                       "updated_at": str(int(u["meta"]["since_us"]) + 10)}
    u["next_scan"] = 0                                         # scan runs every few seconds in real use
    r.step("SNXXBUSD", u)
    assert u["eng"] is not None and u["eng"].held() == 1       # adopted, anchor = 2.25
    assert u["meta"]["anchor"] == 2.25
    live = [o for o in fake.orders.values() if o["state"] == "open"]
    assert any(o["side"] == "sell" for o in live) and any(o["side"] == "buy" for o in live)
    json.dump({"SNXXBUSD": "stop"}, open(os.path.join(d, "control.json"), "w"))
    r.step("SNXXBUSD", u)
    assert not [o for o in fake.orders.values() if o["state"] == "open"]   # stop cancels all
    json.dump({"SNXXBUSD": "run"}, open(os.path.join(d, "control.json"), "w"))
    r.step("SNXXBUSD", u)
    assert [o for o in fake.orders.values() if o["state"] == "open"]       # restart restores orders
    assert os.path.exists(os.path.join(d, "SNXXBUSD.ledger.json"))


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
