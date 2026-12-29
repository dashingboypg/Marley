import json, os, sys, tempfile, time
_tmp = tempfile.mkdtemp()
os.environ["MARLEY_API_DIR"] = os.path.join(_tmp, "state-api")
os.environ["MARLEY_API_NO_APP"] = "1"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import marley_api as m


class FakeSecrets:
    def __init__(self):
        self.d = {"BhavuSox": {"API_Key": "KEY123", "API_Secret": "SEC456", "Symbol": "SOXLBUSD",
                               "Step": "1", "counter_step": "1", "Max_Position": "102", "Order_Size": "1"},
                  "SKSNXX": {"API_Key": "K2", "API_Secret": "S2", "Symbol": "SNXXBUSD", "Step": "0.3"}}
        self.puts = []

    def get(self, n):
        return json.loads(json.dumps(self.d[n]))

    def put(self, n, d):
        self.d[n] = d
        self.puts.append(n)

    def create(self, n, d):
        if n in self.d:
            raise RuntimeError("exists")
        self.d[n] = d
        self.created = getattr(self, "created", []) + [n]

    def delete(self, n):
        self.d.pop(n)
        self.deleted = getattr(self, "deleted", []) + [n]


def setup(tmp_bots=("BhavuSox",), verify=None, active=lambda n: False):
    m.save_users({"bhavu": {"pw": m.hash_pw("correct horse battery"), "bots": list(tmp_bots), "tv": 0},
                  "me": {"pw": m.hash_pw("another long password"), "bots": ["SKSNXX"], "tv": 0}})
    calls = []
    sec = FakeSecrets()
    app = m.create_app(secrets_client=sec, bot_runner=lambda c, n, e=None: (calls.append((c, n, e)) or (0, "ok")),
                       active=active, price=lambda s: 35.6, sign_key="test-key",
                       verify=verify or (lambda k, s: (True, "")), symbol_ok=lambda s: s != "NOPE", contract=lambda s: 0.1)
    return app.test_client(), sec, calls


def login(c, u="bhavu", p="correct horse battery"):
    r = c.post("/api/login", json={"username": u, "password": p})
    return r, {"Authorization": "Bearer " + r.get_json().get("token", "x")}


def test_login_and_auth():
    c, _, _ = setup()
    assert c.get("/api/me").status_code == 401
    r, h = login(c)
    assert r.status_code == 200 and c.get("/api/me", headers=h).get_json()["bots"] == ["BhavuSox"]
    assert c.get("/api/me", headers={"Authorization": "Bearer junk"}).status_code == 401
    assert c.post("/api/login", json={"username": "bhavu", "password": "nope"}).status_code == 401
    assert c.post("/api/login", json={"username": "ghost", "password": "nope"}).status_code == 401


def test_lockout_after_five_wrong():
    c, _, _ = setup()
    for _ in range(5):
        assert c.post("/api/login", json={"username": "bhavu", "password": "bad"}).status_code == 401
    r = c.post("/api/login", json={"username": "bhavu", "password": "correct horse battery"})
    assert r.status_code == 429                          # even the right password waits


def test_password_change_signs_out():
    c, _, _ = setup()
    _, h = login(c)
    u = m.load_users(); u["bhavu"]["tv"] = 1; m.save_users(u)
    assert c.get("/api/me", headers=h).status_code == 401


def test_users_only_reach_their_own_bots():
    c, sec, calls = setup()
    _, h = login(c)
    assert c.get("/api/bots/SKSNXX", headers=h).status_code == 404
    assert c.post("/api/bots/SKSNXX/start", headers=h).status_code == 404
    assert c.get("/api/bots/SKSNXX/settings", headers=h).status_code == 404
    assert c.put("/api/bots/SKSNXX/settings", headers=h, json={"settings": {"Step": "2"}}).status_code == 404
    assert calls == [] and sec.puts == []
    assert c.post("/api/bots/..%2Fetc/start", headers=h).status_code in (404, 308)


def test_actions_and_confirmation():
    c, _, calls = setup()
    _, h = login(c)
    assert c.post("/api/bots/BhavuSox/start", headers=h).status_code == 200
    assert c.post("/api/bots/BhavuSox/stop", headers=h, json={}).status_code == 400          # needs the name
    assert c.post("/api/bots/BhavuSox/stop", headers=h, json={"confirm": "BhavuSox"}).status_code == 200
    assert c.post("/api/bots/BhavuSox/stop-keep-orders", headers=h, json={"confirm": "BhavuSox"}).status_code == 200
    assert c.post("/api/bots/BhavuSox/format-disk", headers=h).status_code == 404
    assert calls == [("start", "BhavuSox", None), ("stop", "BhavuSox", None), ("stop", "BhavuSox", ["--keep-orders"])]


def test_settings_never_show_or_touch_keys():
    c, sec, _ = setup()
    _, h = login(c)
    r = c.get("/api/bots/BhavuSox/settings", headers=h)
    body = json.dumps(r.get_json())
    assert "KEY123" not in body and "SEC456" not in body and r.get_json()["settings"]["Step"] == "1"
    assert r.get_json()["settings"]["Counter_Step"] == "1"                 # found despite lower-case row
    for bad in ({"API_Key": "x"}, {"api_secret": "x"}, {"Symbol": "ETHUSD"}):
        r = c.put("/api/bots/BhavuSox/settings", headers=h, json={"settings": bad})
        assert r.status_code == 400
    assert sec.puts == [] and sec.d["BhavuSox"]["API_Key"] == "KEY123"


def test_settings_validation_and_save():
    c, sec, _ = setup()
    _, h = login(c)
    for bad in ({"Step": "-1"}, {"Step": "abc"}, {"Max_Position": "-5"}, {"Order_Range_Pct": "400"}, {"Compound": "maybe"}):
        assert c.put("/api/bots/BhavuSox/settings", headers=h, json={"settings": bad}).status_code == 400
    r = c.put("/api/bots/BhavuSox/settings", headers=h, json={"settings": {"max_position": 120, "Compound": True}})
    j = r.get_json()
    assert r.status_code == 200 and sorted(j["changed"]) == ["Compound", "Max_Position"]
    assert j["restart_needed"] and not j["reset_needed"]
    assert sec.d["BhavuSox"]["Max_Position"] == "120" and sec.d["BhavuSox"]["Compound"] == "true"
    assert sec.d["BhavuSox"]["API_Key"] == "KEY123" and sec.d["BhavuSox"]["counter_step"] == "1"
    r = c.put("/api/bots/BhavuSox/settings", headers=h, json={"settings": {"Step": "2"}})
    assert r.get_json()["reset_needed"] is True
    r = c.put("/api/bots/BhavuSox/settings", headers=h, json={"settings": {"Step": "2"}})
    assert r.get_json()["changed"] == [] and sec.puts.count("BhavuSox") == 2


def test_bot_status_from_ledger(monkeypatch=None):
    c, _, _ = setup(active=lambda n: True)
    _, h = login(c)
    d = os.path.join(m.BASE, "state-BhavuSox"); os.makedirs(d, exist_ok=True)
    led = {"obls": {"a": {"done": True, "price": 39.3}, "b": {"done": True, "price": 40.3},
                    "c": {"done": False, "price": 41.3}, "e": {"done": False, "price": 40.3}},
           "net": 1.5, "fees": 0.02, "realised_gross": 1.52, "mode": "run", "alerts": [], "bonus_n": 0}
    p = os.path.join(d, "SOXLBUSD.ledger.json")
    json.dump(led, open(p, "w"))
    try:
        j = c.get("/api/bots/BhavuSox", headers=h).get_json()
        s = j["state"]
        assert j["running"] and s["cycles_done"] == 2 and s["held_lots"] == 2 and s["net"] == 1.5
        assert s["today_net"] == 0 and s["price"] == 35.6 and s["next_sells"] == [40.3, 41.3]
        led["net"] = 2.0; led["obls"]["c"]["done"] = True
        json.dump(led, open(p, "w"))
        s = c.get("/api/bots", headers=h).get_json()["bots"][0]["state"]
        assert s["today_net"] == 0.5 and s["today_cycles"] == 1
    finally:
        os.remove(p); os.rmdir(d)


def test_move_counting_and_endpoint():
    # 10 -> 12.2 (2 up) -> 9.9 (2 down: 11, 10) over two hours
    cs = [(0, 10, 10.5, 9.5, 10), (60, 10, 12.2, 10, 12), (3600, 12, 12, 9.9, 10)]
    assert m.count_buckets(cs, 1, 86400) == [[0, 4]]
    hrs = m.count_buckets(cs, 1, 3600)
    assert hrs == [[0, 2], [3600, 2]]
    rep = m.moves_report(cs, 1, 3600)
    assert rep["moves"] == 4 and rep["high"] == 12.2 and rep["low"] == 9.5
    c, _, _ = setup()
    app = m.create_app(secrets_client=FakeSecrets(), candle_fetcher=lambda s, r, a, b: cs, sign_key="test-key")
    c = app.test_client(); _, h = login(c)
    j = c.get("/api/moves?symbol=SOXLBUSD&size=1&days=1&per=hour", headers=h).get_json()
    assert j["moves"] == 4 and j["symbol"] == "SOXLBUSD"
    assert c.get("/api/moves?symbol=bad%20sym", headers=h).status_code == 400
    assert c.get("/api/moves?symbol=SOXLBUSD&size=0", headers=h).status_code == 400
    assert c.get("/api/moves?symbol=SOXLBUSD&days=999", headers=h).status_code == 400
    assert c.get("/api/moves?symbol=SOXLBUSD", headers=h).status_code == 200


def test_password_hashing():
    h = m.hash_pw("secret-password-1")
    assert m.check_pw("secret-password-1", h) and not m.check_pw("secret-password-2", h)
    assert h != m.hash_pw("secret-password-1")                     # salted
    assert not m.check_pw("x", "garbage")


NEW = {"label": "Sub1", "api_key": "NEWKEY12345", "api_secret": "NEWSECRET12345", "symbol": "soxlbusd",
       "step": 1, "max_position": 50, "leverage": 4.5}


def test_add_account_saves_to_aws_and_links_user():
    c, sec, _ = setup()
    _, h = login(c)
    r = c.post("/api/accounts", headers=h, json=NEW)
    assert r.status_code == 201 and r.get_json()["name"] == "bhavu-Sub1"
    assert "NEWKEY" not in json.dumps(r.get_json()) and "NEWSECRET" not in json.dumps(r.get_json())
    d = sec.d["bhavu-Sub1"]
    assert d["API_Key"] == "NEWKEY12345" and d["Symbol"] == "SOXLBUSD" and d["Counter_Step"] == "1"
    assert d["Max_Position"] == "50" and d["Leverage"] == "4.5" and d["Order_Size"] == "1"
    assert m.load_users()["bhavu"]["bots"] == ["BhavuSox", "bhavu-Sub1"]
    assert c.get("/api/bots/bhavu-Sub1/settings", headers=h).status_code == 200   # now manageable
    assert c.post("/api/accounts", headers=h, json=NEW).status_code == 400          # same name twice


def test_add_account_rejects_bad_input():
    c, sec, _ = setup()
    _, h = login(c)
    for bad in ({"label": "a b"}, {"label": ""}, {"api_key": "x"}, {"symbol": "NOPE"}, {"step": 0}, {"step": "abc"},
                {"leverage": None}, {"max_position": -1}, {"api_secret": "has space inside it"}):
        r = c.post("/api/accounts", headers=h, json={**NEW, **bad})
        assert r.status_code == 400, bad
    assert not getattr(sec, "created", [])


def test_add_account_checks_the_key_with_delta():
    c, sec, _ = setup(verify=lambda k, s: (False, "Delta did not accept that key"))
    _, h = login(c)
    r = c.post("/api/accounts", headers=h, json=NEW)
    assert r.status_code == 400 and "Delta" in r.get_json()["error"]
    assert not getattr(sec, "created", []) and m.load_users()["bhavu"]["bots"] == ["BhavuSox"]
    for _ in range(4):
        c.post("/api/accounts", headers=h, json=NEW)
    assert c.post("/api/accounts", headers=h, json=NEW).status_code == 429       # stops guessing


def test_same_key_cannot_be_added_twice():
    c, sec, _ = setup()
    _, h = login(c)
    assert c.post("/api/accounts", headers=h, json={**NEW, "api_key": "KEY123"}).status_code == 400
    assert not getattr(sec, "created", [])


def test_remove_account_needs_stopped_bot_and_name():
    c, sec, _ = setup(active=lambda n: True)
    _, h = login(c)
    assert c.delete("/api/accounts/BhavuSox", headers=h, json={}).status_code == 400
    assert c.delete("/api/accounts/BhavuSox", headers=h, json={"confirm": "BhavuSox"}).status_code == 409
    assert c.delete("/api/accounts/SKSNXX", headers=h, json={"confirm": "SKSNXX"}).status_code == 404
    c2, sec2, _ = setup(active=lambda n: False)
    _, h2 = login(c2)
    assert c2.delete("/api/accounts/BhavuSox", headers=h2, json={"confirm": "BhavuSox"}).status_code == 200
    assert sec2.deleted == ["BhavuSox"] and m.load_users()["bhavu"]["bots"] == []


def test_change_password():
    c, _, _ = setup()
    _, h = login(c)
    assert c.post("/api/password", headers=h, json={"old": "wrong", "new": "a brand new long password"}).status_code == 401
    assert c.post("/api/password", headers=h, json={"old": "correct horse battery", "new": "short"}).status_code == 400
    r = c.post("/api/password", headers=h, json={"old": "correct horse battery", "new": "a brand new long password"})
    assert r.status_code == 200
    assert c.get("/api/me", headers=h).status_code == 401                          # old token is dead
    assert c.get("/api/me", headers={"Authorization": "Bearer " + r.get_json()["token"]}).status_code == 200
    assert login(c, "bhavu", "a brand new long password")[0].status_code == 200


def test_bot_info_has_what_the_bot_screen_needs_and_no_keys():
    import tempfile, os, json as _j
    c, sec, _ = setup(active=lambda n: True)
    _, h = login(c)
    sec.d["BhavuSox"].update({"Leverage": "4.5", "Step": "1", "Max_Position": "100"})
    d = tempfile.mkdtemp()
    m.BASE = d
    os.makedirs(os.path.join(d, "state-BhavuSox"))
    led = {"obls": {"a": {"done": True, "price": 39.3, "cost": 38.3}, "b": {"done": False, "price": 41.3, "cost": 38.31},
                    "c": {"done": False, "price": 40.3, "cost": 38.31}},
           "net": 1.5, "fees": 0.02, "realised_gross": 1.52, "mode": "run",
           "alerts": ["a1", "a2"], "bonus_n": 0, "anchor": 39.4}
    _j.dump(led, open(os.path.join(d, "state-BhavuSox", "SOXLBUSD.ledger.json"), "w"))
    r = c.get("/api/bots/BhavuSox/info", headers=h)
    assert r.status_code == 200
    j = r.get_json()
    assert j["symbol"] == "SOXLBUSD" and j["contract_value"] == 0.1 and j["price"] == 35.6
    assert j["lots"] == [[40.3, 38.31], [41.3, 38.31]] and j["alerts"] == ["a1", "a2"] and j["anchor"] == 39.4
    assert j["settings"]["Leverage"] == "4.5" and j["settings"]["Max_Position"] == "100"
    assert j["state"]["cycles_done"] == 1 and j["running"] is True
    assert "API_Key" not in _j.dumps(j) and "api_key" not in _j.dumps(j).lower()
    assert c.get("/api/bots/SKSNXX/info", headers=h).status_code == 404       # not his bot
