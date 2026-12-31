"""Tests for formulas.py: each formula worked by hand, the replay checked against a plain lot-by-lot count,
and the app's JavaScript formulas checked against these on random plans (when node is installed)."""
import json, os, random, shutil, subprocess, math
import pytest
import formulas as F
from superbot_run import conf_from_secret

HERE = os.path.dirname(os.path.abspath(__file__))


def test_one_fee_rate_everywhere():
    assert F.FEE_RATE == 0.0002 * 1.18
    c = conf_from_secret({"API_Key": "k", "API_Secret": "s", "Symbol": "SOXLBUSD", "Step": "1", "Max_Position": "100"}, "X")
    assert c["instruments"]["SOXLBUSD"]["fee_rate"] == F.FEE_RATE                 # the bot uses the very same rate


def test_soxl_plan_worked_by_hand():
    # top 100, bottom 24, step 1, lot 0.1, 4.5x: 77 levels
    n = F.level_count(100, 24, 1)
    assert n == 77
    assert abs(F.lots_worth(100, 1, n, 0.1) - 477.4) < 1e-9
    assert abs(F.paper_loss(100, 24, 1, n, 0.1) - 292.6) < 1e-9
    at_bottom = 0.1 * n * 24
    assert abs(at_bottom - 184.8) < 1e-9
    assert abs(F.keep_at_least(292.6, at_bottom, 4.5) - (292.6 + 184.8 / 4.5) * 1.1) < 1e-9       # about 367
    assert abs(F.one_pass_net(100, 1, n, 0.1) - (7.7 - 9625 * 0.1 * F.FEE_RATE)) < 1e-9           # 7.47


def test_snxx_plan_worked_by_hand():
    n = F.level_count(18, 9, 0.3)
    assert n == 31
    assert abs(F.lots_worth(18, 0.3, n, 1) - 418.5) < 1e-9
    assert abs(F.paper_loss(18, 9, 0.3, n, 1) - 139.5) < 1e-9
    assert abs(F.keep_at_least(139.5, 31 * 9, 20) - (139.5 + 279 / 20) * 1.1) < 1e-9


def test_one_cycle_and_return():
    # 2 cycles of step 1, lot 0.1: bought 9 and 8, sold 10 and 9 -> buy + sell prices add up to 36
    sim = F.replay_plan([(0, 10, 10, 8, 8), (60, 8, 11, 8, 11)], 1)
    assert sim["cycles"] == 2 and abs(sim["cycle_vol"] - 36) < 1e-9
    assert abs(F.cycles_net(2, 36, 1, 0.1) - (0.2 - 36 * 0.1 * F.FEE_RATE)) < 1e-12
    assert abs(F.cycles_net(2, 36, 1, 0.1, 3) - 3 * (0.2 - 36 * 0.1 * F.FEE_RATE)) < 1e-12
    assert F.grid_capital(10, 1, 2, 0.1) == pytest.approx(0.1 * (9 + 8))
    assert F.return_pct(66.06, 183) == 36.1 and F.return_pct(5, 0) is None
    assert F.per_day(57.47, 30) == pytest.approx(57.47 / 30) and F.per_day(5, 0) is None


def test_history_days_is_the_real_span():
    cs = [(t, 1, 1, 1, 1) for t in range(0, 86400, 180)]               # exactly one day of 3 minute candles
    assert F.history_days(cs, 180) == 1.0
    assert F.history_days([], 180) == 0.0


def naive_replay(candles, size, anchor, max_levels):
    """Plain lot-by-lot bookkeeping: a list of the lots held, each with its buy price."""
    lots, cycles, vol, peak, moves = [], 0, 0.0, 0, 0
    for _, o, h, l, c in candles:
        for p in ([o, l, h, c] if c >= o else [o, h, l, c]):
            k = 1
            while max_levels is None or k <= max_levels:                # buy every level the price has fallen through
                lvl = anchor - k * size
                if lvl >= p - 1e-9 and lvl not in lots:
                    lots.append(lvl); moves += 1
                elif lvl < p - 1e-9:
                    break
                k += 1
            for lvl in sorted(lots):                                    # sell every lot whose sell price is reached
                if lvl + size <= p + 1e-9:
                    lots.remove(lvl); cycles += 1; moves += 1
                    vol += lvl + (lvl + size)
            peak = max(peak, len(lots))
    return {"cycles": cycles, "vol": vol, "peak": peak, "held": len(lots), "moves": moves}


def test_replay_matches_a_plain_lot_by_lot_count_on_random_paths():
    rnd = random.Random(7)
    for _ in range(300):
        p, cs = rnd.uniform(5, 50), []
        for i in range(rnd.randint(5, 60)):
            o = p
            vals = [o] + [max(0.5, o + rnd.uniform(-4, 4)) for _ in range(3)]
            h, l = max(vals), min(vals)
            c = rnd.choice(vals)
            cs.append((i * 180, o, h, l, c)); p = c
        step = round(rnd.uniform(0.2, 2.5), 2)
        cap = rnd.choice([None, 2, 5, 12])
        bottom = rnd.choice([None, cs[0][1] * 0.5, cs[0][1] * 0.9])
        got = F.replay_plan(cs, step, cap, bottom)
        eff = cap
        if bottom:
            floor_levels = max(0, int(math.floor((cs[0][1] - bottom) / step + 1e-9)))
            eff = floor_levels if cap is None else min(cap, floor_levels)
        want = naive_replay(cs, step, cs[0][1], eff)
        assert got["cycles"] == want["cycles"], (cs, step, cap, bottom)
        assert got["max_lots"] == want["peak"] and got["held_end"] == want["held"], (cs, step, cap, bottom)
        assert abs(got["cycle_vol"] - want["vol"]) < 1e-6 and got["moves"] == want["moves"], (cs, step, cap, bottom)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_app_formulas_equal_the_server_formulas_on_random_plans(tmp_path):
    rnd = random.Random(11)
    plans = []
    for _ in range(200):
        bottom = round(rnd.uniform(1, 60), 2)
        step = round(rnd.uniform(0.05, 3), 2)
        top = round(bottom + rnd.uniform(0, 80), 2)
        plans.append({"top": top, "bottom": bottom, "step": step, "L": rnd.randint(1, 4), "c": rnd.choice([0.1, 1, 0.01, 0.001]),
                      "lev": rnd.choice([1, 2, 4.5, 20, 50]), "cycles": rnd.randint(0, 900), "vol": rnd.uniform(0, 20000)})
    js = tmp_path / "check.mjs"
    js.write_text("import { calcCapital, paperLossAt, onePassNet, cyclesNet, gridCapital, returnPct, perDay } from '" + HERE.replace("\\", "/") + "/app_logic.js';\n"
                  "import fs from 'fs';\nconst plans = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));\n"
                  "console.log(JSON.stringify(plans.map((p) => { const c = calcCapital({ top: p.top, bottom: p.bottom, step: p.step, lotsPerLevel: p.L, contract: p.c, leverage: p.lev });\n"
                  "  return { c, one: c ? onePassNet({ top: p.top, step: p.step, levels: c.levels, contract: p.c, lotsPerLevel: p.L }) : null,\n"
                  "    net: cyclesNet({ cycles: p.cycles, vol: p.vol, lotsPerLevel: p.L, step: p.step, contract: p.c }),\n"
                  "    cap: gridCapital({ anchor: p.top, step: p.step, lots: Math.min(5, c ? c.levels : 0), contract: p.c, lotsPerLevel: p.L }),\n"
                  "    cmp: paperLossAt({ top: p.top, step: p.step, levels: c ? c.levels : 0, price: p.bottom + (p.top - p.bottom) * 0.4, contract: p.c, lotsPerLevel: p.L }),\n    ret: returnPct(p.cycles, 100 + p.vol), day: perDay(p.vol, 7) }; })));\n")
    data = tmp_path / "plans.json"
    data.write_text(json.dumps(plans))
    out = json.loads(subprocess.run(["node", str(js), str(data)], capture_output=True, text=True, check=True).stdout)
    for p, o in zip(plans, out):
        n = F.level_count(p["top"], p["bottom"], p["step"])
        c = o["c"]
        assert c["levels"] == n and c["lots"] == n * p["L"]
        value = F.lots_worth(p["top"], p["step"], n, p["c"], p["L"])
        loss = F.paper_loss(p["top"], p["bottom"], p["step"], n, p["c"], p["L"])
        assert c["value"] == pytest.approx(value, rel=1e-9, abs=1e-9) and c["paperLoss"] == pytest.approx(loss, rel=1e-9, abs=1e-9)
        assert c["keep"] == pytest.approx(F.keep_at_least(loss, value - loss, p["lev"]), rel=1e-9, abs=1e-9)
        assert o["one"] == pytest.approx(F.one_pass_net(p["top"], p["step"], n, p["c"], p["L"]), rel=1e-9, abs=1e-9)
        assert o["net"] == pytest.approx(F.cycles_net(p["cycles"], p["vol"], p["step"], p["c"], p["L"]), rel=1e-9, abs=1e-9)
        assert o["cap"] == pytest.approx(F.grid_capital(p["top"], p["step"], min(5, n), p["c"], p["L"]), rel=1e-9, abs=1e-9)
        assert o["ret"] == pytest.approx(F.return_pct(p["cycles"], 100 + p["vol"]), abs=0.0101)
        assert o["day"] == pytest.approx(F.per_day(p["vol"], 7))
        want_loss, want_lots = F.paper_loss_at(p["top"], p["step"], n, p["bottom"] + (p["top"] - p["bottom"]) * 0.4, p["c"], p["L"])
        assert o["cmp"]["loss"] == pytest.approx(want_loss, rel=1e-9, abs=1e-9) and o["cmp"]["lots"] == want_lots


def naive_range(candles, top, bottom, step):
    """Level by level: each level is either free or holding a lot; bought when the price falls to it, sold a step higher."""
    n = F.level_count(top, bottom, step)
    levels = [top - k * step for k in range(n)]
    held = [False] * n
    cycles, vol, peak, prev = 0, 0.0, 0, candles[0][1]
    for _, o, h, l, c in candles:
        for p in ([o, l, h, c] if c >= o else [o, h, l, c]):
            for k, lv in enumerate(levels):
                if not held[k] and p <= lv + 1e-9 < prev + 1e-9 and prev > lv + 1e-9:
                    held[k] = True
                elif held[k] and prev < lv + step - 1e-9 and p >= lv + step - 1e-9:
                    held[k] = False; cycles += 1; vol += 2 * lv + step
            peak = max(peak, sum(held))
            prev = p
    return {"cycles": cycles, "vol": vol, "peak": peak, "held": sum(held)}


def test_range_cycles_by_hand():
    # levels 10, 9, 8 (step 1). Price 10 -> 8 buys 9 and 8 (10 is not below the start), -> 10 sells both, -> 7 buys 10? no, 10 is above: buys 9 and 8 again
    cs = [(0, 10, 10, 8, 8), (180, 8, 10, 8, 10)]
    r = F.range_cycles(cs, 10, 8, 1)
    assert r["cycles"] == 2 and r["max_lots"] == 2 and r["held_end"] == 0 and r["levels"] == 3
    assert abs(r["cycle_vol"] - ((9 + 10) + (8 + 9))) < 1e-9
    assert F.range_cycles([(0, 5, 5, 5, 5)], 10, 8, 1)["cycles"] == 0               # price below the range: nothing happens


def test_range_cycles_match_a_level_by_level_count_on_random_paths():
    rnd = random.Random(21)
    for _ in range(300):
        p, cs = rnd.uniform(8, 30), []
        for i in range(rnd.randint(5, 50)):
            o = p
            vals = [o] + [max(0.5, o + rnd.uniform(-4, 4)) for _ in range(3)]
            h, l = max(vals), min(vals)
            c = rnd.choice(vals)
            cs.append((i * 180, o, h, l, c)); p = c
        step = round(rnd.uniform(0.3, 2.5), 2)
        top = round(rnd.uniform(15, 35), 2)
        bottom = round(rnd.uniform(3, top), 2)
        got = F.range_cycles(cs, top, bottom, step)
        want = naive_range(cs, top, bottom, step)
        assert got["cycles"] == want["cycles"] and got["held_end"] == want["held"] and got["max_lots"] == want["peak"], (cs, top, bottom, step)
        assert abs(got["cycle_vol"] - want["vol"]) < 1e-6


def test_held_cost_of_the_replay():
    sim = F.replay_plan([(0, 10, 10, 8, 8)], 1)                       # buys 9 and 8, holds both
    assert sim["held_end"] == 2 and abs(sim["held_cost"] - 17) < 1e-9


def test_paper_loss_at_today_s_price():
    loss, lots = F.paper_loss_at(100, 1, 77, 35.527, 0.1)
    assert lots == 65 and abs(loss - sum((100 - k - 35.527) * 0.1 for k in range(65))) < 1e-9 and abs(loss - 211.0745) < 1e-3
    assert F.paper_loss_at(100, 1, 77, 120, 0.1) == (0.0, 0)
    assert F.paper_loss_at(100, 1, 10, 30, 0.1)[1] == 10
    # at the bottom it is the same as the paper loss at the bottom
    n = F.level_count(100, 24, 1)
    assert abs(F.paper_loss_at(100, 1, n, 24, 0.1)[0] - F.paper_loss(100, 24, 1, n, 0.1)) < 1e-9
