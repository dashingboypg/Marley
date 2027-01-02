import math, random
import outlook as o
from formulas import paper_loss_at, keep_at_least


def walk(n=900, seed=3, start=20.0, vol=0.03):
    random.seed(seed)
    out, p = [], start
    for i in range(n):
        op = p * (1 + random.gauss(0, vol / 4))
        c = op * (1 + random.gauss(0, vol))
        h = max(op, c) * (1 + abs(random.gauss(0, vol / 3)))
        l = min(op, c) * (1 - abs(random.gauss(0, vol / 3)))
        out.append((86400 * i, op, h, l, c))
        p = c
    return out


def test_percentile():
    assert o.pct([1, 2, 3, 4, 5], 50) == 3 and o.pct([1, 2], 50) == 1.5 and o.pct([], 50) is None


def test_analogues_count_only_what_really_followed_and_are_apart():
    cs = walk()
    a = o.analogues(cs, 0.7)
    assert a["ok"]
    for h, v in a["horizons"].items():
        assert v["similar"]["cases"] >= 20 and v["all"]["cases"] >= v["similar"]["cases"]
        s = v["similar"]
        assert s["ret"]["p10"] <= s["ret"]["p50"] <= s["ret"]["p90"] and s["dip"]["worst"] <= s["dip"]["p50"] <= 0
        assert 0 <= s["reach_bottom"] <= 1 and s["drop"]["30"] <= s["drop"]["5"]


def test_only_days_with_a_full_future_are_counted():
    cs = walk(500)
    a = o.analogues(cs, 0.7)["horizons"]
    assert a["30"]["all"]["cases"] == len(cs) - 30 - 30          # days 30 .. n-31 (the first 30 have no features)
    assert a["90"]["all"]["cases"] == len(cs) - 90 - 30


def test_nw_envelope_is_causal():
    cs = walk(400)
    a = o.nw_envelope(cs)
    cs2 = cs[:300] + [(c[0], c[1] * 3, c[2] * 3, c[3] * 3, c[4] * 3) for c in cs[300:]]
    b = o.nw_envelope(cs2[:300])
    c = o.nw_envelope(cs[:300])
    assert b["now"] == c["now"]                       # the same first 300 days give the same bands whatever follows
    assert a["ok"] and a["now"]["lower"] < a["now"]["middle"] < a["now"]["upper"]


def test_zones_find_a_level_price_keeps_turning_at():
    cs = []
    for i in range(400):
        base = 10 + 2 * math.sin(i / 6.0)                # swings between 8 and 12
        cs.append((86400 * i, base, base + 0.3, base - 0.3, base + 0.01))
    z = o.zones(cs, span=0.6)
    assert z["ok"] and z["zones"]
    tops = [x for x in z["zones"] if x["mid"] > 11]
    bots = [x for x in z["zones"] if x["mid"] < 9]
    assert tops and bots and tops[0]["touches"] >= 5


def test_bollinger_and_gaps_and_ranges_shapes():
    cs = walk()
    b = o.bollinger(cs)
    assert b["ok"] and b["lower"]["3d"]["touch"]["cases"] > 5 and 0 <= b["lower"]["7d"]["normal"]["bounce"] <= 1
    assert b["now"]["lower"] < b["now"]["middle"] < b["now"]["upper"]
    g = o.gaps(cs, 0.5)
    assert g["ok"] and g["worst_down_steps"] >= 0
    r = o.ranges(cs)
    assert r["ok"] and abs(sum(r["after_30d"].values()) - 1) < 0.02


def test_stress_uses_the_same_loss_maths():
    cs = walk()
    price = 20.0
    s = o.stress(cs, price, 20.0, 8.0, 0.5, 0.1, 2, 5.0, balance=500.0)
    assert s["ok"] and s["rows"][0]["fall_pct"] <= s["rows"][-1]["fall_pct"] <= 0
    row = s["rows"][0]
    p = price * (1 + row["fall_pct"] / 100)
    loss, held = paper_loss_at(20.0, 0.5, s["levels"], max(p, 8.0), 0.1, 2)
    assert abs(row["loss"] - round(loss, 2)) < 0.02 and row["lots"] == held
    assert abs(row["left"] - round(500 - loss, 2)) < 0.02


def test_best_step_and_build_end_to_end():
    d = walk(800)
    hrs = [(3600 * i, 10 + math.sin(i / 7), 10.4 + math.sin(i / 7), 9.6 + math.sin(i / 7), 10 + math.sin((i + 1) / 7)) for i in range(2000)]
    full = o.build(d, hrs, 20.0, 22.0, 10.0, 0.5, None, 0.1, 1, 5.0, 300.0)
    for k in ("regime", "ranges", "analogues", "zones", "bollinger", "nw", "gaps", "fit", "stress", "best_step"):
        assert k in full
    assert full["best_step"]["ok"] and full["best_step"]["best"]
    assert full["regime"]["label"] in ("calm", "normal", "wild")
    short = o.build(d[:20], [], 20.0, None, None, None, None, None, 1, 1.0, None)
    assert short["analogues"]["ok"] is False


def test_endpoints():
    import test_marley_api as t
    m = t.m
    d = walk(700)
    hrs = [(3600 * i, 10, 10.4, 9.6, 10.1) for i in range(300)]
    t.setup()
    app = m.create_app(secrets_client=t.FakeSecrets(), candle_fetcher=lambda s, r, a, b: d if r == "1d" else hrs, sign_key="test-key",
                       price=lambda s: 20.0, contract=lambda s: 0.1)
    c = app.test_client()
    _, h = t.login(c)
    j = c.get("/api/outlook?symbol=SOXLBUSD&top=22&bottom=10&step=0.5&leverage=5&balance=300", headers=h).get_json()
    assert j["symbol"] == "SOXLBUSD" and j["analogues"]["ok"] and j["stress"]["ok"] and j["zones"]["ok"] and j["fit"]
    assert c.get("/api/outlook?symbol=SOXLBUSD&top=abc", headers=h).status_code == 400
    assert c.get("/api/outlook?symbol=bad%20sym", headers=h).status_code == 400
    assert c.get("/api/outlook", headers=h).status_code == 400
    r = c.get("/api/bots/BhavuSox/reality", headers=h)
    assert r.status_code in (200, 404)


def test_record_scores_the_odds_against_what_really_happened():
    cs = walk(900)
    r = o.record(cs)
    assert r["ok"]
    for k, e in r["events"].items():
        assert e["cases"] >= 10 and 0 <= e["right_share"] <= 1 and 0 <= e["brier"] <= 1
        assert sum(b["cases"] for b in e["bins"]) == e["cases"]
    assert o.record(cs[:100])["ok"] is False


def test_precomputed_features_give_the_same_answer_as_fresh_ones():
    cs = walk(700)
    full = o._features(cs)
    for t in (300, 450, 600):
        assert o.analogues(cs[:t + 1], None, full, (30,)) == o.analogues(cs[:t + 1], None, None, (30,))


def test_live_log_scores_only_finished_periods():
    cs = [(86400 * i, 10, 10.5, 9.5, 10 + (i * 0.01)) for i in range(120)]
    old = {"symbol": "X", "date": "d", "ts": 86400 * 10, "price": 10.0, "drop10": 0.7, "up": 0.6, "cases": 30}
    new = {"symbol": "X", "date": "e", "ts": 86400 * 110, "price": 10.0, "drop10": 0.2, "up": 0.5, "cases": 30}
    r = o.score_log([old, new], {"X": cs}, 30, 86400 * 119)
    assert r["scored"] == 1 and r["waiting"] == 1
    assert r["drop10"]["happened"] == 0.0 and r["drop10"]["right"] == 0 and r["up"]["right"] == 1
    ent = o.log_entry({"price": 10, "analogues": {"horizons": {"30": {"few": False, "similar": {"drop": {"10": 0.3}, "up_share": 0.55, "cases": 25}}}}}, "X", "2027-01-02", 5)
    assert ent["drop10"] == 0.3 and o.log_entry({"analogues": {"ok": False}}, "X", "d", 1) is None


def test_the_log_endpoint_exists():
    import test_marley_api as t
    t.setup()
    c = t.m.create_app(secrets_client=t.FakeSecrets(), candle_fetcher=lambda s, r, a, b: walk(300), sign_key="test-key",
                       price=lambda s: 20.0, contract=lambda s: 0.1).test_client()
    _, h = t.login(c)
    j = c.get("/api/outlook/log", headers=h).get_json()
    assert "scored" in j and "waiting" in j


def test_events_dates_and_study():
    import events as e
    ev = e.build_events()
    assert "2027-01-27" in ev["fomc"] and "2026-03-06" in ev["nfp"] and "2026-01-02" not in ev["nfp"] and "2027-01-13" in ev["cpi"]
    assert e._nfp_rule(2026, 2).isoformat() == "2026-03-06" and e._nfp_rule(2026, 3).isoformat() == "2026-04-03"
    up = e.upcoming(ev, "2027-01-02", 30)
    assert [u["kind"] for u in up] == ["nfp", "cpi", "fomc"] and up[0]["in_days"] == 6
    # a world where only the event days are wide: the study must see it
    import datetime
    cs, d0 = [], datetime.datetime(2022, 1, 1)
    days = {x for x in ev["fomc"]}
    for i in range(700):
        d = d0 + datetime.timedelta(days=i)
        wide = d.strftime("%Y-%m-%d") in days
        cs.append((int(d.replace(tzinfo=datetime.timezone.utc).timestamp()), 10.0, 10.0 + (1.0 if wide else 0.2), 10.0 - (1.0 if wide else 0.2), 10.0))
    s = e.study(cs, ev, 10.0, 0.1)
    k = s["kinds"]["fomc"]
    assert k["range_x"]["p50"] > 4 and k["wider_than_1_5x"] == 1.0 and k["cases"] >= 15 and k["range_steps"] > k["normal_range_steps"]
    assert s["kinds"]["cpi"]["few"] and s["kinds"]["cpi"]["cases"] == 0          # CPI dates are only exact from 2026


def test_events_in_build_and_extra_file(tmp_path):
    import events as e, json
    (tmp_path / "events_extra.json").write_text(json.dumps({"cpi": ["2027-04-14"]}))
    assert "2027-04-14" in e.load_events(str(tmp_path))["cpi"]
    assert e.load_events(str(tmp_path / "none"))["cpi"] == e.build_events()["cpi"]
    full = o.build(walk(800), [], 20.0, None, None, None, None, None, 1, 1.0, None, e.build_events(), "2027-01-02")
    assert full["events"]["ok"] and full["events"]["upcoming"]


def test_summary_grid_verdict_and_lean_rules():
    base = {"price": 10.0, "regime": {"label": "normal", "atr": 0.5}, "analogues": {"horizons": {}}, "fit": [], "stress": {"rows": []}}
    s = o.summary(base)
    assert s["grid"]["label"] == "OK" and s["lean"]["label"] == "No lean"
    risky = dict(base, analogues={"horizons": {"30": {"few": False, "similar": {"reach_bottom": 0.4, "up_share": 0.5, "ret": {"p50": 0.0}}, "all": {"up_share": 0.5, "ret": {"p50": 0.0}}}}})
    s = o.summary(risky)
    assert s["grid"]["label"] == "Risky" and s["actions"] and "Bottom" in s["grid"]["reasons"][0]
    short = dict(base, stress={"rows": [{"fall_pct": -40, "left": 10, "keep": 50, "margin_ok": False}]})
    assert o.summary(short)["grid"]["label"] == "Risky"
    nogrid = {"price": 10.0, "regime": {"label": "calm", "atr": 0.5}}
    assert o.summary(nogrid)["grid"]["label"] is None and o.summary(nogrid)["grid"]["needs"]
    wild = dict(base, regime={"label": "wild", "atr": 0.5})
    assert o.summary(wild)["grid"]["label"] == "Caution"
    up_signals = dict(base, analogues={"horizons": {"30": {"few": False, "similar": {"up_share": 0.7, "ret": {"p50": 0.03}, "reach_bottom": 0.0}, "all": {"up_share": 0.55, "ret": {"p50": 0.01}}}}},
                      bollinger={"ok": True, "now": {"pos": "at the lower band"}, "lower": {"7d": {"touch": {"cases": 30, "bounce": 0.7}, "normal": {"cases": 300, "bounce": 0.5}}}})
    s = o.summary(up_signals)
    assert s["lean"]["score"] == 2 and s["lean"]["label"] == "No lean" and "did not beat" in s["lean"]["reason"]      # no trusted track record
    trusted = dict(up_signals, record={"ok": True, "events": {"up": {"better_than_normal": True, "right_share": 0.6}}})
    assert o.summary(trusted)["lean"]["label"] == "Up lean"
    assert o.summary(dict(trusted, record={"ok": True, "events": {"up": {"better_than_normal": True, "right_share": 0.5}}}))["lean"]["label"] == "No lean"


def test_lean_is_scored_in_the_live_record():
    cs = [(86400 * i, 10, 10.5, 9.5, 10 + (i * 0.01)) for i in range(120)]
    e1 = {"symbol": "X", "date": "a", "ts": 86400 * 10, "price": 10.0, "drop10": 0.1, "up": 0.6, "cases": 30, "lean": 1}
    e2 = {"symbol": "X", "date": "b", "ts": 86400 * 20, "price": 10.0, "drop10": 0.1, "up": 0.6, "cases": 30, "lean": -1}
    r = o.score_log([e1, e2], {"X": cs}, 30, 86400 * 119)
    assert r["lean"] == {"cases": 2, "right": 1}
    full = o.build(walk(800), [], 20.0, 22.0, 10.0, 0.5, None, 0.1, 1, 5.0, 300.0)
    assert full["summary"]["grid"]["label"] in ("OK", "Caution", "Risky")
