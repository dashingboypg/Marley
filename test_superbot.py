from superbot_core import *


def make(chunk=None, **kw):
    cfg = InstrumentConfig(
        symbol="SNXXBUSD", tick=0.01,
        rules=[SpacingRule(0, 3, 0.10, 0.01), SpacingRule(3, 1e9, 0.50, 0.05)],
        order_qty=3, start_lots=1, total_capital=100, max_deploy_frac=0.3,
        live_buys=2, **kw)
    ex = SimExchange(2.26, fill_chunk=chunk)
    eng = Engine(cfg, ex, anchor=2.26)
    return cfg, ex, eng


def check(eng, ex):
    cfg, cs = eng.cfg, eng.cfg.contract_size
    live = eng._mine()
    sells = [o for o in live.values() if o.side == "S"]
    assert len(sells) <= eng.held(), "selling more than owned"
    assert len({o.cid for o in live.values()}) == len(live)
    s = eng.summary()
    assert s["deployed"] <= cfg.total_capital * cfg.max_deploy_frac + 1e-6, s
    assert s["spare"] >= cfg.total_capital * (1 - cfg.max_deploy_frac) - 1e-6, s


def run(eng, ex, path):
    hook = lambda p: (eng.tick(p), check(eng, ex))
    for p in path:
        ex.move_to(p, hook)


def test_capital_light_and_never_idle():
    cfg, ex, eng = make()
    eng.tick(2.26)
    s = eng.summary()
    assert s["held_lots"] == 1 and s["spare"] > 80, s          # starts small
    run(eng, ex, [2.30, 2.10, 2.40, 2.05, 2.50])               # up, crash through levels, spike
    assert eng.L.net > 0 and eng.L.reinvest_balance > 0
    assert abs(eng.L.reinvest_balance - eng.L.net) < 1e-9      # 100% sweep
    assert ex.duplicates == 0
    assert eng.held() >= 1 or eng._mine()                       # always has orders working
    print("capital-light:", eng.summary())


def test_rapid_jump_only_real_fills():
    cfg, ex, eng = make()
    eng.tick(2.26)
    run(eng, ex, [2.22])                                        # nothing at 2.22 level
    held_before = eng.held()
    run(eng, ex, [2.28])                                        # jump: sells at 2.27, 2.28 fill in order
    assert eng.L.net > 0 and eng.held() >= 1 and held_before >= 1


def test_partial_fills_keep_one_ladder():
    cfg, ex, eng = make(chunk=1)
    eng.tick(2.26)
    run(eng, ex, [2.16])
    targets = sorted(o.price for o in eng._open() if o.cost == 2.16)
    assert targets == [2.17, 2.18, 2.19], targets               # one ladder, no duplicates
    assert len({o.cid() for o in eng._open()}) == eng.held()
    assert ex.duplicates == 0


def test_repair_and_idempotency():
    cfg, ex, eng = make()
    eng.tick(2.26)
    run(eng, ex, [2.16])
    assert eng.tick(2.16) == []                                 # idempotent when grid correct
    victim = next(c for c, o in eng._mine().items() if o.side == "S")
    ex.kill(victim)                                             # external cancel
    acts = eng.tick(2.16)
    assert any(a[0] == "place" and a[2] == "S" for a in acts), acts
    assert eng.tick(2.16) == []                                 # converged again
    assert ex.duplicates == 0


def test_manual_adoption():
    cfg, ex, eng = make(adopt_enabled=True)
    eng.tick(2.26)
    h = eng.held()
    assert not eng.adopt_manual("m1", 2, 2.25)                  # only exactly 1 lot
    assert eng.adopt_manual("m1", 1, 2.25)
    assert not eng.adopt_manual("m1", 1, 2.25)                  # duplicate detection
    assert eng.held() == h + 1
    eng.tick(2.26)
    assert any(o.source == "manual" for o in eng._open())
    check(eng, ex)


def test_persistence_roundtrip():
    cfg, ex, eng = make()
    eng.tick(2.26)
    run(eng, ex, [2.16])
    eng2 = Engine(cfg, ex, anchor=2.26, ledger=Ledger.from_json(eng.L.to_json()))
    assert eng2.tick(2.16) == []                                # restart changes nothing


def test_capital_limited_never_crashes():
    cfg = InstrumentConfig(symbol="X", rules=[SpacingRule(0, 1e9, 1, 1)], total_capital=1,
                           max_deploy_frac=0.5, start_lots=1)
    ex = SimExchange(10)
    eng = Engine(cfg, ex, anchor=10)
    eng.tick(10)                                                # cannot afford 1 lot at 10
    assert eng.held() == 0 and "capital-limited" in eng.L.alerts[-1]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)


def test_compound_profit_buys_extra_lot_above_grid():
    cfg = InstrumentConfig(symbol="SNXXBUSD", tick=0.01, contract_size=1.0,
                           rules=[SpacingRule(0, 1e9, 0.30, 0.30)], order_qty=1, start_lots=0,
                           total_capital=400, max_deploy_frac=1.0, leverage=2.0, live_buys=23,
                           max_pending=70, max_inventory=23, ceiling_price=15.0, sweep_pct=1.0,
                           compound=True)
    ex = SimExchange(15.0)
    eng = Engine(cfg, ex, anchor=14.70)
    eng.tick(15.0)
    hook = lambda p: (eng.tick(p), check_c(eng, ex))

    def check_c(eng, ex):
        live = eng._mine()
        assert len({o.cid for o in live.values()}) == len(live)
        sells = [o for o in live.values() if o.side == "S"]
        prices = [o.price for o in sells]
        assert len(prices) == len(set(prices)), "two sells at one price"
        assert eng.held() <= eng.cfg.max_inventory

    for _ in range(80):                                     # swing 14.40 <-> 14.70 to book profit
        ex.move_to(14.40, hook)
        ex.move_to(14.70, hook)
    s = eng.summary()
    assert s["bonus_lots"] >= 1, s
    bonus = [o for o in eng._open() if o.source == "bonus"]
    others = [o for o in eng._open() if o.source != "bonus"]
    assert all(b.price > max(o.price for o in others) for b in bonus), "bonus sells sit above the grid top"
    assert len({b.price for b in bonus}) == len(bonus)
    assert eng.cfg.max_inventory == 23 + len(bonus)
    assert ex.duplicates == 0
    print("compound:", s, [b.price for b in bonus])


def test_compound_ignores_ceiling_and_stacks_lots():
    cfg = InstrumentConfig(symbol="SNXXBUSD", tick=0.01, contract_size=1.0,
                           rules=[SpacingRule(0, 1e9, 0.30, 0.30)], order_qty=1, start_lots=0,
                           total_capital=400, max_deploy_frac=1.0, leverage=2.0, live_buys=23,
                           max_pending=70, max_inventory=23, ceiling_price=15.0, sweep_pct=1.0,
                           compound=True)
    ex = SimExchange(15.6)                                   # price is ABOVE the ceiling
    eng = Engine(cfg, ex, anchor=14.70)
    eng.L.net = 100.0                                        # profit already booked
    eng.L.reinvest_balance = 100.0
    eng.tick(15.6)
    assert eng.summary()["bonus_lots"] == 1, eng.summary()
    b1 = [o for o in eng._open() if o.source == "bonus"][0]
    assert abs(b1.price - 15.9) < 1e-9, b1.price             # no other sell: sits one step above the price
    eng.tick(15.6)                                           # pot still >= price: second lot above the new top
    bonus = sorted(o.price for o in eng._open() if o.source == "bonus")
    assert len(bonus) >= 2 and abs(bonus[1] - bonus[0] - 0.3) < 1e-9, bonus
    for _ in range(10):
        eng.tick(15.6)
    n = eng.summary()["bonus_lots"]
    assert n == 6, n                                         # 100 / 15.6 -> 6 lots, then the pot is spent
    assert eng.L.reinvest_balance < 15.6
    assert len(set(o.price for o in eng._open())) == eng.held()
    assert ex.duplicates == 0
    print("compound stack:", sorted(o.price for o in eng._open()), round(eng.L.reinvest_balance, 2))


def _sync_engine(price=38.0, held=70, limit=50, maxpos=100):
    cfg = InstrumentConfig(symbol="SOXLBUSD", tick=0.01, contract_size=0.1,
                           rules=[SpacingRule(0, 1e9, 0.5, 0.5)], order_qty=1, start_lots=0,
                           total_capital=1e12, max_deploy_frac=1.0, leverage=4.5,
                           live_buys=10**6, max_live_sells=10**6, max_pending=limit,
                           max_inventory=maxpos, sync_position=True, auto_split=True)
    ex = SimExchange(price)
    eng = Engine(cfg, ex, anchor=price)
    eng.adopt_extra(held, price, 35.5)
    eng.tick(price)
    return cfg, ex, eng


def _counts(eng):
    live = eng._mine().values()
    return (sum(1 for o in live if o.side == "S"), sum(1 for o in live if o.side == "B"))


def test_split_70_held_limit_50_gives_35_sells_15_buys():
    cfg, ex, eng = _sync_engine()
    assert _counts(eng) == (35, 15), _counts(eng)
    sells = sorted(o.price for o in eng._mine().values() if o.side == "S")
    buys = sorted(o.price for o in eng._mine().values() if o.side == "B")
    assert len(set(sells)) == 35 and sells[0] > 38.0 and buys[-1] < 38.0
    assert eng.held() == 70
    # buys + sells never exceed the order limit and there is no duplicate id
    assert sum(_counts(eng)) <= 50 and ex.duplicates == 0


def test_manual_buy_shrinks_buy_room_and_manual_sell_cancels_highest_sells():
    cfg, ex, eng = _sync_engine()
    for _ in range(3):                                   # you buy 20 lots by hand: Delta shows 90
        eng.reconcile(90, 38.0)
    eng.tick(38.0)
    assert eng.held() == 90 and _counts(eng) == (45, 5), (eng.held(), _counts(eng))
    before = sorted(o.price for o in eng._open())
    for _ in range(3):                                   # you sell 10 lots by hand: Delta shows 80
        eng.reconcile(80, 38.0)
    eng.tick(38.0)
    after = sorted(o.price for o in eng._open())
    assert eng.held() == 80 and after == before[:80], "the 10 HIGHEST sells are the ones retired"
    assert _counts(eng) == (40, 10), _counts(eng)
    # a fill the feed has not shown yet (one odd reading) changes nothing
    eng.reconcile(79, 38.0); eng.reconcile(80, 38.0)
    assert eng.held() == 80
    # "flat" needs long proof: three readings of 0 do not wipe the ledger
    for _ in range(3):
        eng.reconcile(0, 38.0)
    assert eng.held() == 80


def test_no_market_buy_when_flat_and_synced():
    cfg, ex, eng = _sync_engine(held=0)
    assert eng.held() == 0 and not any(c.startswith("sb-SOXLBUSD-M") for c in ex.status)
    s, b = _counts(eng)
    assert s == 0 and b == 50, (s, b)                    # only buys below, up to the order limit


def test_sells_ignore_the_order_range_but_buys_follow_it():
    cfg, ex, eng = _sync_engine()
    cfg.order_range_pct = 10.0                             # buys reach 10% below the price
    eng.tick(38.0)
    sells = sorted(o.price for o in eng._mine().values() if o.side == "S")
    assert sells and sells[-1] > 38.0 * 1.10, sells[-3:]   # sells go beyond the range: a lot you hold always has its sell
    assert sells == sorted(o.price for o in eng._open())[:len(sells)]      # the order limit keeps the nearest sells first
    assert all(38.0 * 0.90 <= o.price < 38.0 for o in eng._mine().values() if o.side == "B")
    eng.tick(30.0)                                         # price falls far away from every sell
    s1, b1 = _counts(eng)
    assert s1 > 0 and b1 > 0, (s1, b1)                     # the sells stay, the buys follow the price
    assert all(o.price < 30.0 for o in eng._mine().values() if o.side == "B")
    assert eng.held() == 70


def test_eleven_lots_all_get_their_sell_whatever_the_order_range():
    cfg = InstrumentConfig(symbol="SNXXBUSD", tick=0.01, contract_size=1, rules=[SpacingRule(0, 1e9, 1.0, 1.0)],
                           order_qty=1, start_lots=0, total_capital=1e12, max_deploy_frac=1.0, leverage=20, max_pending=45,
                           max_inventory=11, sync_position=True, auto_split=True, live_buys=10**6, max_live_sells=10**6,
                           order_range_pct=10.0)
    ex = SimExchange(13.64)
    eng = Engine(cfg, ex, anchor=13.64)
    eng.adopt_extra(11, 13.64, 13.0)
    eng.tick(13.64)
    sells = sorted(o.price for o in eng._mine().values() if o.side == "S")
    assert len(sells) == 11 and sells == sorted(o.price for o in eng._open())     # all 11, not just the ones within 10%
    assert sells[-1] > 13.64 * 1.10
    eng.tick(13.9)
    assert len([o for o in eng._mine().values() if o.side == "S"]) == 11           # and they stay put on the next ticks


def test_a_refused_sell_is_retried_a_minute_later_not_every_tick():
    cfg = InstrumentConfig(symbol="SNXXBUSD", tick=0.01, contract_size=1, rules=[SpacingRule(0, 1e9, 1.0, 1.0)],
                           order_qty=1, start_lots=0, total_capital=1e12, max_deploy_frac=1.0, leverage=20, max_pending=45,
                           max_inventory=3, sync_position=True, auto_split=True, live_buys=10**6, max_live_sells=10**6)
    ex = SimExchange(13.64)
    eng = Engine(cfg, ex, anchor=13.64)
    eng.adopt_extra(3, 13.64, 13.0)
    real, calls = ex.place, []
    def refuse(c, s, p, q):
        calls.append(c)
        raise RuntimeError("price_band")
    ex.place = refuse
    eng.tick(13.64); n = len(calls)
    eng.tick(13.64)
    assert n == 3 and len(calls) == 3                      # refused once each, then left alone for a minute


def test_taken_over_lots_sell_just_above_the_price_and_losses_are_counted():
    cfg = InstrumentConfig(symbol="SOXLBUSD", tick=0.01, contract_size=0.1,
                           rules=[SpacingRule(0, 1e9, 1.0, 1.0)], order_qty=1, start_lots=0,
                           total_capital=1e12, max_deploy_frac=1.0, leverage=4.5, max_pending=50,
                           max_inventory=110, sync_position=True, auto_split=True, live_buys=10**6,
                           max_live_sells=10**6, compound=True, fee_rate=0.0)
    ex = SimExchange(36.0)
    eng = Engine(cfg, ex, anchor=36.0)
    eng.adopt_extra(90, 36.0, 38.0)                    # 90 lots bought at 38, bot starts at 36
    prices = sorted(o.price for o in eng._open())
    assert prices[0] == 37.0 and prices[1] == 38.0, prices[:3]     # no floor at the cost
    assert {round(b - a, 2) for a, b in zip(prices, prices[1:])} == {1.0}
    eng.tick(36.0)
    buys = sorted(o.price for o in eng._mine().values() if o.side == "B")
    assert buys and max(buys) < 36.0                              # buys sit below the price
    ex.move_to(37.0, lambda p: eng.tick(p))                       # first sell fills: a lot that cost 38 sold at 37
    assert eng.L.net < 0 and abs(eng.L.net - (37.0 - 38.0) * 0.1) < 1e-9, eng.L.net   # the real loss is counted
    assert eng.L.reinvest_balance < 0                             # ...and it counts against the compound pot
    eng.adopt_extra(5, 36.0, 36.0)                                # 5 lots bought by hand at today's price
    assert len({o.price for o in eng._open()}) == eng.held()      # never two sells at one price


def test_clean_start_relays_the_grid_at_the_new_step_and_keeps_totals():
    def conf(step):
        return InstrumentConfig(symbol="SOXLBUSD", tick=0.01, contract_size=0.1,
                                rules=[SpacingRule(0, 1e9, step, step)], order_qty=1, start_lots=0,
                                total_capital=1e12, max_deploy_frac=1.0, leverage=4.5, max_pending=50,
                                max_inventory=110, sync_position=True, auto_split=True, live_buys=10**6,
                                max_live_sells=10**6)
    ex = SimExchange(39.4)
    old = Engine(conf(0.5), ex, anchor=39.4)
    old.adopt_extra(98, 39.4, 38.31)                           # grid made while the step was 0.5
    old.L.net, old.L.fees = 12.5, 0.4
    done = next(iter(old.L.obls.values())); done.done = True   # one finished cycle
    saved = old.L.to_json()
    assert sorted({round(b - a, 2) for a, b in zip(*[iter(sorted(o.price for o in old._open()))] * 2)}) == [0.5]

    new = Engine(conf(1.0), SimExchange(39.4), 39.4, Ledger.from_json(saved))      # restart with Step 1
    assert not new._mine()
    n = new.rebuild_from_position(92, 39.4, 38.31)
    assert n == 92 and new.held() == 92
    prices = sorted(o.price for o in new._open())
    assert min(prices) > 38.31
    assert {round(b - a, 2) for a, b in zip(prices, prices[1:])} == {1.0}, "grid must be one step apart"
    assert new.L.net == 12.5 and new.L.fees == 0.4
    assert sum(1 for o in new.L.obls.values() if o.done) == 1        # cycles done survive
    assert new.anchor == 39.4 and new.L.anchor == 39.4
    new.tick(39.4)                                                  # and it runs
    assert all(o.price > 39.4 for o in new._mine().values() if o.side == "S")


def test_repair_lays_the_orders_again_at_the_saved_prices():
    """What `bot repair` relies on: orders cancelled on purpose, the record kept, no rebuild -> the same sell prices come back."""
    cfg = InstrumentConfig(symbol="SNXXBUSD", tick=0.01, contract_size=1, rules=[SpacingRule(0, 1e9, 0.5, 0.5)],
                           order_qty=1, start_lots=0, total_capital=1e12, max_deploy_frac=1.0, leverage=1, max_pending=50,
                           max_inventory=10, sync_position=True, auto_split=True, live_buys=10**6, max_live_sells=10**6)
    ex = SimExchange(14.6)
    eng = Engine(cfg, ex, anchor=14.6)
    eng.adopt_extra(2, 14.6, 14.0)
    eng.tick(14.6)
    before = sorted((o.price, o.side) for o in eng._mine().values() if o.side == "S")
    assert len(before) == 2
    for cid in list(eng._mine()):
        ex.cancel(cid)                                           # the repair cancels the bot's own orders
    assert not eng._mine()
    again = Engine(cfg, ex, 14.6, Ledger.from_json(eng.L.to_json()))   # restart with the saved record, no rebuild
    again.tick(14.6)
    after = sorted((o.price, o.side) for o in again._mine().values() if o.side == "S")
    assert after == before and again.anchor == eng.anchor


def _ladder(price, lots=10):
    cfg = InstrumentConfig(symbol="SNXXBUSD", tick=0.01, contract_size=1, rules=[SpacingRule(0, 1e9, 1.0, 1.0)],
                           order_qty=1, start_lots=0, total_capital=1e12, max_deploy_frac=1.0, leverage=20, max_pending=90,
                           max_inventory=50, sync_position=True, auto_split=True, live_buys=10**6, max_live_sells=10**6)
    eng = Engine(cfg, SimExchange(14.6), anchor=14.6)
    eng.adopt_extra(lots, 14.6, 14.0)                          # sells 15.6 ... 24.6
    return eng


def _sells(eng):
    return sorted(o.price for o in eng._open())


def test_a_hand_bought_lot_goes_on_top_when_the_nearest_sell_is_close():
    eng = _ladder(14.6)
    assert _sells(eng)[0] == 15.6 and _sells(eng)[-1] == 24.6
    eng.adopt_extra(1, 14.6, 14.6)                             # nearest sell is 1.0 (< 2 steps) above the price
    assert _sells(eng)[-1] == 25.6 and len(_sells(eng)) == 11


def test_a_hand_bought_lot_fills_the_gap_when_the_nearest_sell_is_far():
    eng = _ladder(14.6)
    eng.adopt_extra(1, 12.6, 12.6)                             # nearest sell is 3.0 away
    assert _sells(eng)[0] == 14.6
    eng = _ladder(14.6)
    eng.adopt_extra(1, 13.6, 13.6)                             # exactly 2 steps away counts as far
    assert _sells(eng)[0] == 14.6


def test_several_hand_bought_lots_are_placed_one_at_a_time_and_never_share_a_price():
    eng = _ladder(14.6)
    eng.adopt_extra(3, 12.6, 12.6)
    s = _sells(eng)
    assert len(set(s)) == len(s) == 13 and s[0] >= 13.6
    assert s[0] == 13.6 and s[1] == 14.6 and s[-1] == 25.6        # 14.6, then 13.6 (2.0 away again), then the top


def test_first_lots_with_no_sells_yet_still_start_just_above_the_price():
    eng = _ladder(14.6, lots=0)
    eng.adopt_extra(3, 14.6, 14.0)
    assert _sells(eng) == [15.6, 16.6, 17.6]
