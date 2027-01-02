import os, random, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from formulas import FEE_RATE, level_count, one_pass_net, cycles_net, range_cycles, lots_worth, paper_loss
import test_marley_api as t
m = t.m


def brute(candles, top, bottom, step, counter):
    n = level_count(top, bottom, step)
    lv = [round(top - k * step, 10) for k in range(n)]
    held = [False] * n
    cyc = vol = peak = cost = 0
    pts = []
    for _, o, h, l, c in candles:
        pts += ([o, l, h, c] if c >= o else [o, h, l, c])
    prev = candles[0][1]
    for p in pts:
        for i in range(1, 3001):
            q, q0 = prev + (p - prev) * i / 3000, prev + (p - prev) * (i - 1) / 3000
            if q < q0:
                for k in range(n):
                    if not held[k] and q <= lv[k] + 1e-12 < q0 + 1e-12 and q0 > lv[k] + 1e-12:
                        held[k] = True; cost += lv[k]; peak = max(peak, cost)
            elif q > q0:
                for k in range(n):
                    if held[k] and q >= lv[k] + counter - 1e-12 and q0 < lv[k] + counter - 1e-12:
                        held[k] = False; cyc += 1; cost -= lv[k]; vol += 2 * lv[k] + counter
        prev = p
    return cyc, round(vol, 5), round(peak, 5), sum(held)


def test_the_count_with_a_counter_step_matches_a_step_by_step_simulation():
    random.seed(11)
    for _ in range(25):
        p, cs = 20.0, []
        for i in range(25):
            o = p
            ps = [o] + [max(5, o + random.uniform(-2, 2)) for _ in range(3)]
            c = ps[3]
            cs.append((i, round(o, 2), round(max(ps) + random.random() * .3, 2), round(max(4, min(ps) - random.random() * .3), 2), round(c, 2)))
            p = c
        top, bottom = max(x[2] for x in cs), min(x[3] for x in cs)
        step = random.choice([0.1, 0.25, 0.3])
        counter = random.choice([None, step, 0.5, 1.0, 1.7])
        r = range_cycles(cs, top, bottom, step, counter)
        b = brute(cs, top, bottom, step, counter or step)
        assert (r["cycles"], round(r["cycle_vol"], 5), round(r["peak_cost"], 5), r["held_end"]) == b, (step, counter)


def test_no_counter_step_means_the_same_as_the_step_and_a_bigger_one_means_fewer_longer_held_cycles():
    cs = [(i, 10 + (i % 2) * 2, 12.5, 9.5, 12 - (i % 2) * 2) for i in range(60)]
    same = range_cycles(cs, 12.5, 9.5, 0.5)
    assert same == range_cycles(cs, 12.5, 9.5, 0.5, 0.5) and same["counter"] == 0.5
    wide = range_cycles(cs, 12.5, 9.5, 0.5, 2.0)
    assert wide["cycles"] <= same["cycles"] and wide["peak_cost"] >= same["peak_cost"]


def test_profit_follows_the_counter_step():
    top, s, n, k = 20.0, 0.1, 40, 1.0
    buys = [top - i * s for i in range(n)]
    want = n * k - sum(2 * b + k for b in buys) * FEE_RATE
    assert abs(one_pass_net(top, s, n, 1.0, 1, k) - want) < 1e-9
    assert abs(one_pass_net(top, s, n, 1.0) - one_pass_net(top, s, n, 1.0, 1, s)) < 1e-12
    assert abs(cycles_net(7, 300.0, s, 2.0, 3, k) - 3 * (7 * k * 2.0 - 300.0 * 2.0 * FEE_RATE)) < 1e-9
    assert abs(paper_loss(top, 16.0, s, 41, 1.0) - sum(b - 16.0 for b in [top - i * s for i in range(41)])) < 1e-6   # buys only


def test_endpoints_take_a_counter_step():
    cs = [(0, 10, 20, 10, 20), (180, 20, 20, 5, 5), (360, 5, 20, 5, 20)]
    t.setup()
    c = m.create_app(secrets_client=t.FakeSecrets(), candle_fetcher=lambda s, r, a, b: cs, sign_key="test-key").test_client()
    _, h = t.login(c)
    a = c.get("/api/moves?symbol=SOXLBUSD&size=1&days=1&candle=3m", headers=h).get_json()
    b = c.get("/api/moves?symbol=SOXLBUSD&size=1&days=1&candle=3m&counter=4", headers=h).get_json()
    assert a["counter"] == 1 and b["counter"] == 4 and b["cycles"] <= a["cycles"]
    assert c.get("/api/moves?symbol=SOXLBUSD&size=1&days=1&counter=0", headers=h).status_code == 400
    r = c.get("/api/plan/range?symbol=SOXLBUSD&top=20&bottom=5&step=1&days=30&counter=3", headers=h).get_json()
    assert r["counter"] == 3 and r["cycles"] >= 0
