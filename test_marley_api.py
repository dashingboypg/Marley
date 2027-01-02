import pytest
import json, os, sys, tempfile, time
_tmp = tempfile.mkdtemp()
os.environ["MARLEY_API_DIR"] = os.path.join(_tmp, "state-api")
os.environ["MARLEY_API_NO_APP"] = "1"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import marley_api as m
from botstore import BotStore, read_settings, write_settings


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


FAKE_VIEW = {"lots": 92, "entry": 38.308, "buys": [39.1, 38.1], "sells": [40.1, 41.1, 42.1], "upl": -5.91, "mark": 37.68}


def setup(tmp_bots=("BhavuSox",), verify=None, active=lambda n: False, restarting=lambda n: False, view=None, fills=None):
    try:
        os.remove(m._invites_path())
    except OSError:
        pass
    m.save_users({"bhavu": {"pw": m.hash_pw("correct horse battery"), "bots": list(tmp_bots), "tv": 0},
                  "me": {"pw": m.hash_pw("another long password"), "bots": ["SKSNXX"], "tv": 0}})
    calls = []
    sec = FakeSecrets()
    app = m.create_app(secrets_client=sec, bot_runner=lambda c, n, e=None: (calls.append((c, n, e)) or (0, "ok")),
                       active=active, price=lambda s: 35.6, sign_key="test-key",
                       verify=verify or (lambda k, s: (True, "")), symbol_ok=lambda s: s != "NOPE", contract=lambda s: 0.1,
                       restarting=restarting, delta_view=view or (lambda k, sec_, sym: dict(FAKE_VIEW)),
                       account_view=lambda k, s_: {"asset": "USD", "balance": 500.0, "available": 420.0},
                       fills_view=fills or (lambda k, s_, sym, ts: {"buys": 5, "sells": 3}))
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
    for bad in ({"API_Key": "x"}, {"api_secret": "x"}):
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


def test_move_endpoint_candle_sizes():
    cs = [(0, 10, 10, 8, 8), (3600, 8, 10, 8, 10)]
    rep = m.moves_report(cs, 1)
    assert rep["moves"] == 4 and rep["cycles"] == 2 and rep["max_lots"] == 2 and rep["held_end"] == 0
    assert rep["high"] == 10 and rep["low"] == 8 and rep["top"] == 10 and rep["bottom"] == 8 and rep["levels"] == 3
    assert rep["peak_cost"] == 17 and rep["held_cost"] == 0                      # lots at 9 and 8 at the same time
    seen = []
    def fetcher(sym, res, a, b):
        seen.append(res)
        return cs
    app = m.create_app(secrets_client=FakeSecrets(), candle_fetcher=fetcher, sign_key="test-key")
    c = app.test_client(); _, h = login(c)
    j = c.get("/api/moves?symbol=SOXLBUSD&size=1&days=1", headers=h).get_json()
    assert j["moves"] == 4 and j["symbol"] == "SOXLBUSD" and j["res"] == "3m" and j["cycles"] == 2   # 3 min unless asked
    assert j["history_days"] == round((3600 - 0 + 180) / 86400, 2)
    for k in ("3m", "5m", "15m", "1h", "1d"):
        assert c.get(f"/api/moves?symbol=SOXLBUSD&size=1&days=30&candle={k}", headers=h).get_json()["res"] == k
    assert seen[-5:] == ["3m", "5m", "15m", "1h", "1d"]
    assert c.get("/api/moves?symbol=SOXLBUSD&size=1&days=7&candle=1m", headers=h).status_code == 400     # 1 minute is gone
    assert c.get("/api/moves?symbol=bad%20sym", headers=h).status_code == 400
    assert c.get("/api/moves?symbol=SOXLBUSD&size=0", headers=h).status_code == 400
    assert c.get("/api/moves?symbol=SOXLBUSD&days=999", headers=h).status_code == 400
    assert c.get("/api/moves?symbol=SOXLBUSD", headers=h).status_code == 200
    # the limits apply: a Bottom of 9 or at most 2 levels (10 and 9) means one lot only; the Top level itself needs a climb above it first
    for extra in ("&bottom=9", "&levels=2"):
        j = c.get("/api/moves?symbol=SOXLBUSD&size=1&days=1" + extra, headers=h).get_json()
        assert j["max_lots"] == 1 and j["cycles"] == 1
    assert c.get("/api/moves?symbol=SOXLBUSD&size=1&bottom=0", headers=h).status_code == 400
    assert c.get("/api/moves?symbol=SOXLBUSD&size=1&levels=0", headers=h).status_code == 400


def test_old_one_minute_candle_files_are_removed():
    d = tempfile.mkdtemp()
    try:
        for n in ("SOXLBUSD_1m_5.json", "SOXLBUSD_3m_5.json", "SNXXBUSD_1m_9.json", "SNXXBUSD_15m_1.json"):
            open(os.path.join(d, n), "w").write("[]")
        assert m.purge_old_candle_files(d) == 2
        assert sorted(os.listdir(d)) == ["SNXXBUSD_15m_1.json", "SOXLBUSD_3m_5.json"]
    finally:
        for n in os.listdir(d):
            os.remove(os.path.join(d, n))
        os.rmdir(d)


def test_password_hashing():
    h = m.hash_pw("secret-password-1")
    assert m.check_pw("secret-password-1", h) and not m.check_pw("secret-password-2", h)
    assert h != m.hash_pw("secret-password-1")                     # salted
    assert not m.check_pw("x", "garbage")


NEW = {"label": "Sub1", "api_key": "NEWKEY12345", "api_secret": "NEWSECRET12345", "symbol": "soxlbusd",
       "step": 1, "max_position": 50, "leverage": 4.5}


def test_add_account_saves_to_aws_and_links_user():
    _fresh_base()
    c, sec, _ = setup()
    _, h = login(c)
    r = c.post("/api/accounts", headers=h, json=NEW)
    assert r.status_code == 201 and r.get_json()["name"] == "bhavu-Sub1"
    assert "NEWKEY" not in json.dumps(r.get_json()) and "NEWSECRET" not in json.dumps(r.get_json())
    assert sec.d["bhavu-Sub1"] == {"API_Key": "NEWKEY12345", "API_Secret": sec.d["bhavu-Sub1"]["API_Secret"]}    # AWS holds keys only
    d = BotStore(sec, lambda: m.BASE).get("bhavu-Sub1")                       # settings come from the bot's own file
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


# ------------------------------------------------------------------ build 1: invites, sign-up, two-step setup
def _fresh_base():
    import tempfile
    m.BASE = tempfile.mkdtemp()


def _admin(c):
    u = m.load_users(); u["bhavu"]["admin"] = True; m.save_users(u)
    return login(c)[1]


def test_only_admin_makes_invites_and_codes_are_stored_hashed():
    c, _, _ = setup()
    _, h = login(c)
    assert c.post("/api/invites", headers=h, json={}).status_code == 403
    assert c.get("/api/me", headers=h).get_json()["admin"] is False
    h = _admin(c)
    r = c.post("/api/invites", headers=h, json={})
    assert r.status_code == 201
    code = r.get_json()["code"]
    assert len(code) == 11 and code[5] == "-"
    raw = open(m._invites_path()).read()
    assert code not in raw and code.replace("-", "") not in raw          # only the hash is kept
    assert c.get("/api/invites", headers=h).get_json()["invites"][0]["state"] == "open"
    assert c.get("/api/me", headers=h).get_json()["admin"] is True


def test_signup_with_invite_works_once():
    c, _, _ = setup()
    h = _admin(c)
    code = c.post("/api/invites", headers=h, json={}).get_json()["code"]
    r = c.post("/api/signup", json={"code": code.lower(), "username": "Deven", "password": "a long enough password"})
    assert r.status_code == 201
    j = r.get_json()
    assert j["username"] == "deven" and j["bots"] == [] and j["admin"] is False
    h2 = {"Authorization": "Bearer " + j["token"]}
    assert c.get("/api/me", headers=h2).status_code == 200
    assert c.post("/api/login", json={"username": "deven", "password": "a long enough password"}).status_code == 200
    # the same code cannot be used again
    r = c.post("/api/signup", json={"code": code, "username": "second", "password": "a long enough password"})
    assert r.status_code == 400 and "invite" in r.get_json()["error"]
    assert c.get("/api/invites", headers=h).get_json()["invites"][0]["used_by"] == "deven"


def test_signup_rejects_bad_input_expired_and_taken():
    c, _, _ = setup()
    h = _admin(c)
    code = c.post("/api/invites", headers=h, json={}).get_json()["code"]
    pw = "a long enough password"
    assert c.post("/api/signup", json={"code": code, "username": "bhavu", "password": pw}).status_code == 400   # taken
    assert c.post("/api/signup", json={"code": code, "username": "x", "password": pw}).status_code == 400       # too short
    assert c.post("/api/signup", json={"code": code, "username": "ok_name", "password": "short"}).status_code == 400
    assert c.post("/api/signup", json={"code": code, "username": "9lives", "password": pw}).status_code == 400   # must start with a letter
    inv = m.load_invites()
    for rec in inv.values():
        rec["expires"] = time.time() - 5
    m.save_invites(inv)
    r = c.post("/api/signup", json={"code": code, "username": "late", "password": pw})
    assert r.status_code == 400 and "expired" in r.get_json()["error"]
    assert "late" not in m.load_users()


def test_signup_guessing_is_locked_out_and_server_can_be_full():
    c, _, _ = setup()
    for _ in range(5):
        assert c.post("/api/signup", json={"code": "AAAAA-AAAAA", "username": "guess", "password": "a long enough password"}).status_code == 400
    assert c.post("/api/signup", json={"code": "AAAAA-AAAAA", "username": "guess", "password": "a long enough password"}).status_code == 429
    c, _, _ = setup()
    h = _admin(c)
    code = c.post("/api/invites", headers=h, json={}).get_json()["code"]
    old = m.MAX_USERS
    m.MAX_USERS = 2
    try:
        r = c.post("/api/signup", json={"code": code, "username": "extra", "password": "a long enough password"})
        assert r.status_code == 400 and "room" in r.get_json()["error"]
    finally:
        m.MAX_USERS = old


def test_cli_invite_and_setadmin(capsys):
    setup()
    assert m._cli(["marley_api.py", "setadmin", "bhavu"]) == 0
    assert m.load_users()["bhavu"]["admin"] is True
    assert m._cli(["marley_api.py", "invite", "--days", "3"]) == 0
    out = capsys.readouterr().out
    assert "Invite code" in out and len(m.load_invites()) == 1


def test_keys_first_then_settings_then_start():
    _fresh_base()
    c, sec, calls = setup()
    _, h = login(c)
    r = c.post("/api/accounts/keys", headers=h, json={"label": "Fresh", "api_key": "NEWKEY1234", "api_secret": "NEWSECRET123"})
    assert r.status_code == 201
    name = r.get_json()["name"]
    assert name == "bhavu-Fresh" and set(sec.d[name]) == {"API_Key", "API_Secret"}       # keys only, nothing else yet
    assert m.load_users()["bhavu"]["bots"][-1] == name
    row = c.get("/api/bots", headers=h).get_json()["bots"][-1]
    assert row["setup_needed"] == ["Symbol", "Step", "Max_Position"]
    r = c.post(f"/api/bots/{name}/start", headers=h, json={})
    assert r.status_code == 400 and "finish the setup" in r.get_json()["error"] and not calls
    r = c.put(f"/api/bots/{name}/settings", headers=h, json={"settings": {"Symbol": "soxlbusd", "Step": "1", "Max_Position": "50", "Leverage": "3"}})
    assert r.status_code == 200 and r.get_json()["setup_needed"] == []
    assert set(sec.d[name]) == {"API_Key", "API_Secret"}                      # still keys only in AWS
    assert read_settings(m.BASE, name)["Symbol"] == "SOXLBUSD" and read_settings(m.BASE, name)["Account"] == name
    assert c.post(f"/api/bots/{name}/start", headers=h, json={}).status_code == 200 and calls[-1][0] == "start"


def test_keys_endpoint_checks_everything():
    _fresh_base()
    c, sec, _ = setup(verify=lambda k, s: (False, "Delta did not accept that key and secret."))
    _, h = login(c)
    body = {"label": "Bad", "api_key": "WRONGKEY123", "api_secret": "WRONGSECRET1"}
    r = c.post("/api/accounts/keys", headers=h, json=body)
    assert r.status_code == 400 and "did not accept" in r.get_json()["error"] and "bhavu-Bad" not in sec.d
    c, sec, _ = setup()
    _, h = login(c)
    assert c.post("/api/accounts/keys", headers=h, json={**body, "label": "no spaces"}).status_code == 400
    assert c.post("/api/accounts/keys", headers=h, json={**body, "api_key": "short"}).status_code == 400
    # a key that already runs a bot (even another user's) cannot be added again
    assert c.post("/api/accounts/keys", headers=h, json={**body, "api_key": "BRANDNEWKEY"}).status_code == 201
    sec.d["BhavuSox"]["API_Key"] = "KEY12345"
    r = c.post("/api/accounts/keys", headers=h, json={"label": "Dup2", "api_key": "KEY12345", "api_secret": "SECRETSECRET"})
    assert r.status_code == 400 and "already added" in r.get_json()["error"]
    sec.d["SKSNXX"]["API_Key"] = "OTHERUSERKEY"
    r = c.post("/api/accounts/keys", headers=h, json={"label": "Dup3", "api_key": "OTHERUSERKEY", "api_secret": "SECRETSECRET"})
    assert r.status_code == 400 and "already added" in r.get_json()["error"]


def test_symbol_and_leverage_edit_rules():
    import os, json as _j
    _fresh_base()
    run = {"on": False}
    c, sec, _ = setup(active=lambda n: run["on"])
    _, h = login(c)
    put = lambda s: c.put("/api/bots/BhavuSox/settings", headers=h, json={"settings": s})
    assert put({"Leverage": "5"}).status_code == 200 and sec.d["BhavuSox"]["Leverage"] == "5"
    assert put({"Symbol": "ETHUSD"}).status_code == 200 and sec.d["BhavuSox"]["Symbol"] == "ETHUSD"     # no record yet
    r = put({"Symbol": "NOPE"})
    assert r.status_code == 400 and "no instrument" in r.get_json()["fields"]["Symbol"]
    run["on"] = True
    r = put({"Leverage": "2"})
    assert r.status_code == 400 and "stop the bot" in r.get_json()["fields"]["Leverage"]
    assert put({"Leverage": "5"}).status_code == 200                      # unchanged value is fine while running
    assert put({"Step": "2"}).status_code == 200                          # other settings still allowed
    run["on"] = False
    os.makedirs(os.path.join(m.BASE, "state-BhavuSox"))
    _j.dump({"obls": {}, "net": 0}, open(os.path.join(m.BASE, "state-BhavuSox", "ETHUSD.ledger.json"), "w"))
    r = put({"Symbol": "SOXLBUSD"})
    assert r.status_code == 400 and "new account" in r.get_json()["fields"]["Symbol"]
    assert sec.d["BhavuSox"]["Symbol"] == "ETHUSD"
    assert put({"Symbol": "ETHUSD"}).status_code == 200                   # same instrument, no change


def test_instruments_list_is_cached():
    calls = []
    def fake():
        calls.append(1)
        return [{"symbol": "SOXLBUSD", "underlying": "SOXL", "contract_value": 0.1, "tick_size": "0.01"}]
    m.save_users({"bhavu": {"pw": m.hash_pw("correct horse battery"), "bots": [], "tv": 0}})
    app = m.create_app(secrets_client=FakeSecrets(), sign_key="test-key", instruments=fake)
    c = app.test_client()
    assert c.get("/api/instruments").status_code == 401
    h = login(c)[1]
    for _ in range(3):
        r = c.get("/api/instruments", headers=h)
        assert r.status_code == 200 and r.get_json()["instruments"][0]["symbol"] == "SOXLBUSD"
    assert len(calls) == 1


def test_public_instruments_parser(monkeypatch):
    import requests
    class R:
        def json(self):
            return {"result": [
                {"symbol": "SOXLBUSD", "contract_type": "perpetual_futures", "state": "live", "contract_value": "0.1", "tick_size": "0.01", "underlying_asset": {"symbol": "SOXL"}},
                {"symbol": "C-BTC-100000-290126", "contract_type": "call_options", "state": "live", "contract_value": "0.001"},
                {"symbol": "OLDUSD", "contract_type": "perpetual_futures", "state": "expired", "contract_value": "1"},
                {"symbol": "BTCUSD", "contract_type": "perpetual_futures", "state": "live", "contract_value": "0.001", "underlying_asset": {"symbol": "BTC"}},
                {"symbol": "NOVALUE", "contract_type": "perpetual_futures", "state": "live"}]}
    monkeypatch.setattr(requests, "get", lambda *a, **k: R())
    out = m.public_instruments()
    assert [o["symbol"] for o in out] == ["BTCUSD", "SOXLBUSD"] and out[1]["contract_value"] == 0.1


# ------------------------------------------------------------------ build 1b: Delta view, status, short passwords
def test_password_minimum_is_eight():
    c, _, _ = setup()
    h = _admin(c)
    code = c.post("/api/invites", headers=h, json={}).get_json()["code"]
    assert c.post("/api/signup", json={"code": code, "username": "short1", "password": "1234567"}).status_code == 400
    r = c.post("/api/signup", json={"code": code, "username": "short1", "password": "12345678"})
    assert r.status_code == 201
    _, h2 = login(c, "short1", "12345678")
    assert c.post("/api/password", headers=h2, json={"old": "12345678", "new": "1234567"}).status_code == 400
    assert c.post("/api/password", headers=h2, json={"old": "12345678", "new": "abcdefgh"}).status_code == 200
    assert c.post("/api/login", json={"username": "short1", "password": "abcdefgh"}).status_code == 200


def test_status_has_three_states_and_restarting_counts_as_on():
    _fresh_base()
    c, _, _ = setup(restarting=lambda n: True)
    _, h = login(c)
    row = c.get("/api/bots/BhavuSox", headers=h).get_json()
    assert row["status"] == "restarting" and row["running"] is True
    assert c.delete("/api/accounts/BhavuSox", headers=h, json={"confirm": "BhavuSox"}).status_code == 409
    c, _, _ = setup(active=lambda n: True)
    _, h = login(c)
    row = c.get("/api/bots/BhavuSox", headers=h).get_json()
    assert row["status"] == "running" and row["running"] is True
    c, _, _ = setup()
    _, h = login(c)
    row = c.get("/api/bots/BhavuSox", headers=h).get_json()
    assert row["status"] == "stopped" and row["running"] is False


def test_info_shows_what_delta_really_holds_and_survives_delta_errors():
    _fresh_base()
    c, _, _ = setup()
    _, h = login(c)
    j = c.get("/api/bots/BhavuSox/info", headers=h).get_json()
    assert j["delta"] == FAKE_VIEW and j["state"] is None               # no record, but Delta holds 92 lots
    assert "KEY123" not in json.dumps(j) and "SEC456" not in json.dumps(j)
    def boom(k, s_, sym):
        raise RuntimeError("down")
    c, _, _ = setup(view=boom)
    _, h = login(c)
    j = c.get("/api/bots/BhavuSox/info", headers=h).get_json()
    assert "Could not read your account from Delta" in j["delta"]["error"]


def test_notices_only_while_running_and_in_plain_words():
    import json as _j
    _fresh_base()
    os.makedirs(os.path.join(m.BASE, "state-BhavuSox"))
    led = {"obls": {}, "net": 0, "alerts": ["unverified orders: 1", "Delta refused a buy"], "mode": "run"}
    _j.dump(led, open(os.path.join(m.BASE, "state-BhavuSox", "SOXLBUSD.ledger.json"), "w"))
    c, _, _ = setup()
    _, h = login(c)
    assert c.get("/api/bots/BhavuSox/info", headers=h).get_json()["alerts"] == []
    assert c.get("/api/bots/BhavuSox", headers=h).get_json()["state"]["alerts"] == []
    c, _, _ = setup(active=lambda n: True)
    _, h = login(c)
    a = c.get("/api/bots/BhavuSox/info", headers=h).get_json()["alerts"]
    assert "could not be matched with the bot's record" in a[0] and a[1] == "Delta refused a buy"
    assert "1 order on Delta" in a[0]
    assert "orders on Delta" in m.plain_alert("unverified orders: 3")


# ------------------------------------------------------------------ strategy planner
def test_projected_need_matches_a_hand_calculation():
    # nothing held, price 10, step 1, max 3 lots, contract 1, 1x: buys at 9, 8, 7 -> value 24, loss (2+1+0)=3, the 3 lots at 7 are worth 21, keep (3+21)*1.1
    r = m.projected_need(0, 0, 10, 1, 3, 0, 1, 1)
    assert r["lots"] == 3 and r["lowest"] == 7 and r["margin"] == 24 and r["loss"] == 3 and r["keep"] == 26.4
    # a floor stops the buying: floor 8.5 -> only 9
    r = m.projected_need(0, 0, 10, 1, 3, 8.5, 1, 1)
    assert r["lots"] == 1 and r["lowest"] == 9
    # held lots count at their cost: 2 held at 10, max 3 -> 1 more at 9; value 29, loss 2*(10-9)=2
    r = m.projected_need(2, 10, 10, 1, 3, 0, 1, 1)
    assert r["lots"] == 3 and r["margin"] == 29 and r["loss"] == 2 and r["keep"] == 31.9      # (2 + 3 lots x 9) x 1.1
    # at 4x only the margin part shrinks: 3 lots at 7 = 21 -> 21/4 = 5.25; (3 + 5.25) x 1.1
    assert m.projected_need(0, 0, 10, 1, 3, 0, 4, 1)["keep"] == 9.08
    # SNXXBUSD from the screenshot: 44 lots from 15.0 down to 2.1, contract 1, 1x -> about 414 (was 731)
    assert abs(m.projected_need(0, 0, 15.3, 0.3, 44, 2, 1, 1)["keep"] - 413.82) < 0.01
    # never below zero
    assert m.projected_need(0, 0, 2.5, 1, 100, 0, 1, 1)["lots"] == 2


def test_plan_context_shows_balance_and_other_bots_on_the_same_keys():
    _fresh_base()
    c, sec, _ = setup()
    sec.d["BhavuSNXX"] = {"API_Key": "KEY123", "API_Secret": "SEC456", "Symbol": "SNXXBUSD", "Step": "0.3",
                          "Max_Position": "10", "Leverage": "2"}
    users = m.load_users(); users["bhavu"]["bots"].append("BhavuSNXX"); m.save_users(users)
    _, h = login(c)
    j = c.get("/api/bots/BhavuSox/plan", headers=h).get_json()
    assert j["account"] == {"asset": "USD", "balance": 500.0, "available": 420.0}
    assert [o["name"] for o in j["others"]] == ["BhavuSNXX"] and j["others"][0]["need"] > 0
    assert j["others_total"] == j["others"][0]["need"]
    assert "KEY123" not in json.dumps(j) and "SEC456" not in json.dumps(j)
    # planning ETHUSD as a NEW bot on BhavuSox's account: BhavuSox itself counts as another bot, and the price is ETHUSD's
    j = c.get("/api/bots/BhavuSox/plan?symbol=ethusd&new=1", headers=h).get_json()
    assert j["symbol"] == "ETHUSD" and sorted(o["name"] for o in j["others"]) == ["BhavuSNXX", "BhavuSox"]
    j = c.get("/api/bots/SKSNXX/plan", headers=h)
    assert j.status_code == 404                                   # not this login's bot


def test_new_bot_on_an_existing_account():
    _fresh_base()
    c, sec, _ = setup()
    _, h = login(c)
    r = c.post("/api/accounts/clone", headers=h, json={"from": "BhavuSox", "label": "Eth", "symbol": "ethusd"})
    assert r.status_code == 201 and r.get_json()["name"] == "bhavu-Eth"
    assert "bhavu-Eth" not in sec.d                                            # no new secret: it uses BhavuSox's keys
    assert read_settings(m.BASE, "bhavu-Eth") == {"Symbol": "ETHUSD", "Account": "BhavuSox"}
    assert c.get("/api/bots/bhavu-Eth/settings", headers=h).get_json()["symbol"] == "ETHUSD"
    assert "bhavu-Eth" in c.get("/api/me", headers=h).get_json()["bots"]
    # the same instrument on the same keys is refused
    r = c.post("/api/accounts/clone", headers=h, json={"from": "BhavuSox", "label": "Two", "symbol": "ETHUSD"})
    assert r.status_code == 400 and "bhavu-Eth already trades ETHUSD" in r.get_json()["error"]
    r = c.post("/api/accounts/clone", headers=h, json={"from": "BhavuSox", "label": "Three", "symbol": "SOXLBUSD"})
    assert r.status_code == 400
    assert c.post("/api/accounts/clone", headers=h, json={"from": "BhavuSox", "label": "Eth", "symbol": "BTCUSD"}).status_code == 400   # name taken
    assert c.post("/api/accounts/clone", headers=h, json={"from": "SKSNXX", "label": "X", "symbol": "BTCUSD"}).status_code == 404       # not yours
    assert c.post("/api/accounts/clone", headers=h, json={"from": "BhavuSox", "label": "Bad", "symbol": "NOPE"}).status_code == 400
    assert c.post("/api/accounts/clone", headers=h, json={"from": "BhavuSox", "label": "a b", "symbol": "BTCUSD"}).status_code == 400


def test_daily_profit_list_and_money_warning():
    _fresh_base()
    m.API_DIR = os.path.join(m.BASE, "state-api"); os.makedirs(m.API_DIR, exist_ok=True)
    m.record_daily("BhavuSox", 100.0, 10, today="2026-12-27")
    m.record_daily("BhavuSox", 103.0, 12, today="2026-12-27")
    m.record_daily("BhavuSox", 104.0, 13, today="2026-12-28")
    m.record_daily("BhavuSox", 110.5, 20, today="2026-12-28")
    m.record_daily("SKSNXX", 5.0, 1, today="2026-12-28")
    m.record_daily("SKSNXX", 7.0, 3, today="2026-12-28")
    r = m.daily_list(["BhavuSox"], 14)
    assert r["since"] == "2026-12-27"
    assert r["days"][0] == {"date": "2026-12-28", "profit": 7.5, "cycles": 8}         # since the end of the day before
    assert r["days"][1] == {"date": "2026-12-27", "profit": 3.0, "cycles": 2}         # first day: since first seen
    both = m.daily_list(["BhavuSox", "SKSNXX"], 14)["days"][0]
    assert both == {"date": "2026-12-28", "profit": 9.5, "cycles": 10}
    assert m.daily_list(["Nobody"])["days"] == []


def test_daily_endpoints_need_login_and_ownership():
    _fresh_base()
    m.API_DIR = os.path.join(m.BASE, "state-api"); os.makedirs(m.API_DIR, exist_ok=True)
    c, sec, _ = setup()
    assert c.get("/api/daily").status_code == 401
    _, h = login(c)
    m.record_daily("BhavuSox", 1.0, 1, today="2026-12-28")
    assert c.get("/api/daily", headers=h).get_json()["days"][0]["date"] == "2026-12-28"
    assert c.get("/api/bots/BhavuSox/daily", headers=h).status_code == 200
    assert c.get("/api/bots/SKSNXX/daily", headers=h).status_code == 404


def test_money_warning_only_counts_running_bots():
    _fresh_base()
    c, sec, _ = setup(active=lambda n: n == "BhavuSox")
    _, h = login(c)
    r = c.get("/api/accounts/money", headers=h).get_json()["accounts"]
    assert len(r) == 1 and r[0]["bots"] == ["BhavuSox"] and r[0]["balance"] == 500.0
    assert isinstance(r[0]["need"], float) and r[0]["short"] == (r[0]["need"] > 500.0)
    c2, _, _ = setup(active=lambda n: False)
    _, h2 = login(c2)
    assert c2.get("/api/accounts/money", headers=h2).get_json()["accounts"] == []      # nothing running: nothing to warn about


def test_home_numbers_come_from_delta():
    _fresh_base()
    c, sec, _ = setup()
    _, h = login(c)
    j = c.get("/api/home", headers=h).get_json()
    assert j["bots"]["BhavuSox"] == {"lots": 92, "entry": 38.308, "upl": -5.91, "orders": 5}
    assert j["totals"] == {"balance": 500.0, "equity": 494.09, "equity_from": "estimate", "upl": -5.91, "positions": 1, "orders": 5}
    assert len(j["accounts"]) == 1 and j["accounts"][0]["bots"] == ["BhavuSox"]       # stopped bots still show their Delta position


def test_home_survives_delta_errors_per_bot():
    _fresh_base()
    def broken(k, s_, sym):
        raise RuntimeError("down")
    c, sec, _ = setup(view=broken)
    _, h = login(c)
    j = c.get("/api/home", headers=h).get_json()
    assert j["bots"]["BhavuSox"] == {"error": "Could not read Delta."} and j["totals"]["upl"] is None


def test_cycle_check_compares_with_delta_fills():
    _fresh_base()
    m.API_DIR = os.path.join(m.BASE, "state-api"); os.makedirs(m.API_DIR, exist_ok=True)
    mk = lambda n: {"anchor": 40.0, "net": 1.0, "alerts": [], "obls": {str(i): {"price": 41.0, "done": True} for i in range(n)}}
    c, sec, _ = setup(fills=lambda k, s_, sym, ts: {"buys": 4, "sells": 2})
    _, h = login(c)
    import glob
    os.makedirs(m.state_dir("BhavuSox"), exist_ok=True)
    put = lambda n: json.dump(mk(n), open(os.path.join(m.state_dir("BhavuSox"), "SOXLBUSD.ledger.json"), "w"))
    put(10)
    r = c.get("/api/bots/BhavuSox/check", headers=h).get_json()
    assert r["ok"] is None                                                           # first time: starts counting
    put(12)
    r = c.get("/api/bots/BhavuSox/check", headers=h).get_json()
    assert r["ok"] is True and r["counted"] == 2 and r["delta_sells"] == 2 and "match" in r["text"]
    put(13)
    assert c.get("/api/bots/BhavuSox/check", headers=h).get_json()["ok"] is False


def test_new_bot_leverage_falls_back_to_the_accounts_other_bots():
    _fresh_base()
    c, sec, _ = setup(tmp_bots=("BhavuSox", "BhavuSNXX"))
    sec.d["BhavuSox"]["Leverage"] = "4.5"
    sec.d["BhavuSNXX"] = {"API_Key": sec.d["BhavuSox"]["API_Key"], "API_Secret": sec.d["BhavuSox"]["API_Secret"], "Symbol": "SNXXBUSD"}
    _, h = login(c)
    assert c.get("/api/bots/BhavuSNXX/plan", headers=h).get_json()["leverage"] == 4.5


def test_moves_use_fixed_levels_from_the_periods_high_to_its_low():
    # period high 100, low 96.5, step 1: levels 100, 99, 98, 97 (96 is below the low). The price falls from 100 to 96.5 and back to 100.5
    cs = [(0, 100, 100, 100, 100), (60, 100, 100, 96.5, 96.5), (120, 96.5, 100.5, 96.5, 100.5)]
    rep = m.moves_report(cs, 1.0)
    assert rep["top"] == 100.5 and rep["bottom"] == 96.5 and rep["levels"] == 5     # 100.5, 99.5, 98.5, 97.5, 96.5
    sim = m.range_cycles(cs, 100, 97, 1.0)                                          # the plan's own range: 100, 99, 98, 97
    assert sim["cycles"] == 3 and abs(sim["cycle_vol"] - ((99 + 100) + (98 + 99) + (97 + 98))) < 1e-9 and sim["max_lots"] == 3
    # Bottom and Most lots limit the levels
    assert m.moves_report(cs, 1.0, bottom=98.5)["levels"] == 3 and m.moves_report(cs, 1.0, max_levels=2)["levels"] == 2
    with pytest.raises(ValueError):
        m.moves_report([(0, 1, 100000, 1, 1)], 1.0)                                  # far too many levels


def test_stop_after_lots_and_top_price_are_saved_or_blank():
    c, sec, _ = setup()
    _, h = login(c)
    r = c.put("/api/bots/BhavuSox/settings", headers=h, json={"settings": {"Stop_After_Lots": "20", "Top_Price": "170"}})
    assert r.status_code == 200, r.get_json()
    s = c.get("/api/bots/BhavuSox/settings", headers=h).get_json()["settings"]
    assert s["Stop_After_Lots"] == "20" and s["Top_Price"] == "170"
    r = c.put("/api/bots/BhavuSox/settings", headers=h, json={"settings": {"Stop_After_Lots": "", "Top_Price": ""}})
    assert r.status_code == 200
    s = c.get("/api/bots/BhavuSox/settings", headers=h).get_json()["settings"]
    assert s["Stop_After_Lots"] == "" and s["Top_Price"] == ""
    assert c.put("/api/bots/BhavuSox/settings", headers=h, json={"settings": {"Stop_After_Lots": "0"}}).status_code == 400


def test_range_endpoint_counts_cycles_of_the_whole_range():
    cs = [(0, 10, 10, 8, 8), (180, 8, 10, 8, 10)]
    app = m.create_app(secrets_client=FakeSecrets(), candle_fetcher=lambda sym, res, a, b: cs, sign_key="test-key")
    c = app.test_client(); _, h = login(c)
    j = c.get("/api/plan/range?symbol=ETHUSD&top=10&bottom=8&step=1&days=365", headers=h).get_json()
    assert j["cycles"] == 2 and j["levels"] == 3 and j["max_lots"] == 2 and "history_days" in j
    assert c.get("/api/plan/range?symbol=ETHUSD&top=8&bottom=10&step=1", headers=h).status_code == 400
    assert c.get("/api/plan/range?symbol=ETHUSD&top=10&bottom=8&step=0", headers=h).status_code == 400
    assert c.get("/api/moves?symbol=ETHUSD&size=1&days=7", headers=h).get_json()["held_cost"] >= 0


# ------------------------------------------------------------------ the Update server button
def _app_with_updater(updater, state):
    m.save_users({"bhavu": {"pw": m.hash_pw("correct horse battery"), "bots": [], "tv": 0},
                  "rossie": {"pw": m.hash_pw("another long password"), "bots": [], "tv": 0, "admin": True}})
    return m.create_app(secrets_client=FakeSecrets(), sign_key="test-key", updater=updater, update_state=state).test_client()


def test_only_the_admin_can_update_the_server():
    calls = []
    c = _app_with_updater(lambda: calls.append(1), lambda: {"running": False, "version": "v1", "log": []})
    _, h = login(c)
    assert c.get("/api/admin/update", headers=h).status_code == 403
    assert c.post("/api/admin/update", headers=h, json={"cmd": "rm -rf /"}).status_code == 403
    assert c.post("/api/admin/update").status_code == 401
    assert calls == []
    _, h = login(c, "rossie", "another long password")
    assert c.get("/api/admin/update", headers=h).get_json()["version"] == "v1"
    r = c.post("/api/admin/update", headers=h, json={"cmd": "rm -rf /"})       # anything sent is ignored: the command is fixed
    assert r.status_code == 202 and calls == [1]


def test_update_refuses_while_running_and_reports_a_failed_start():
    calls = []
    c = _app_with_updater(lambda: calls.append(1), lambda: {"running": True, "version": "v1", "log": []})
    _, h = login(c, "rossie", "another long password")
    assert c.post("/api/admin/update", headers=h).status_code == 409 and calls == []

    def boom():
        raise RuntimeError("sudo: a password is required")
    c = _app_with_updater(boom, lambda: {"running": False, "version": "v1", "log": []})
    _, h = login(c, "rossie", "another long password")
    r = c.post("/api/admin/update", headers=h)
    assert r.status_code == 500 and "password is required" in r.get_json()["error"]


def test_update_command_is_fixed_and_runs_in_its_own_unit(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(m, "BASE", str(tmp_path))
    monkeypatch.setattr(m.subprocess, "run", lambda cmd, **kw: (seen.append(cmd) or type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()))
    m.start_update()
    cmd = seen[0]
    assert cmd[:3] == ["sudo", "-n", "systemd-run"] and "--collect" in cmd
    assert cmd[-3:] == ["bash", "-c", "git pull --ff-only && bash update.sh && echo UPDATE DONE"]
    assert open(tmp_path / "update.log").read().endswith("update started\n")
    info = m.update_info()
    assert info["log"][-1].endswith("update started") and isinstance(info["version"], str)


def test_repair_action_runs_the_repair_command_for_own_bots_only():
    c, _, calls = setup()
    _, h = login(c)
    r = c.post("/api/bots/BhavuSox/repair", headers=h, json={})
    assert r.status_code == 200 and calls[-1][:2] == ("repair", "BhavuSox")
    assert c.post("/api/bots/SKSNXX/repair", headers=h, json={}).status_code == 404       # not his bot
    assert c.post("/api/bots/BhavuSox/explode", headers=h, json={}).status_code == 404


def test_info_shows_the_default_the_bot_really_uses_for_empty_rows():
    c, sec, _ = setup()
    _, h = login(c)
    for k in ("Order_Range_Pct", "Max_Open_Orders", "Order_Size"):
        sec.d["BhavuSox"].pop(k, None)
    s = c.get("/api/bots/BhavuSox/info", headers=h).get_json()["settings"]
    assert (s["Order_Range_Pct"], s["Max_Open_Orders"], s["Order_Size"]) == ("10", "90", "1")


def test_moves_from_the_start_price_have_no_levels_above_it():
    # first price 10, up to 20, then down to 5
    cs = [(0, 10, 20, 10, 20), (180, 20, 20, 5, 5)]
    whole = m.moves_report(cs, 1)
    start = m.moves_report(cs, 1, from_start=True)
    assert whole["top"] == 20 and whole["levels"] == 16 and not whole["from_start"]
    assert start["top"] == 10 and start["bottom"] == 5 and start["levels"] == 6 and start["from_start"]
    assert start["high"] == 20 and start["low"] == 5                          # the period's own high and low are still shown
    assert start["max_lots"] <= 6 < whole["max_lots"]
    assert start["peak_cost"] < whole["peak_cost"]
    # the same Top/Bottom/step in Strategy's count gives the same numbers
    r = m.range_cycles(cs, 10, 5, 1)
    assert (r["cycles"], r["max_lots"], r["peak_cost"]) == (start["cycles"], start["max_lots"], start["peak_cost"])


def test_moves_endpoint_accepts_start_price_mode():
    cs = [(0, 10, 20, 10, 20), (180, 20, 20, 5, 5)]
    c = m.create_app(secrets_client=FakeSecrets(), candle_fetcher=lambda s, r, a, b: cs, sign_key="test-key").test_client()
    _, h = login(c)
    r = c.get("/api/moves?symbol=SOXLBUSD&size=1&days=1&candle=3m&start=1", headers=h)
    assert r.status_code == 200 and r.get_json()["from_start"] is True
    r = c.get("/api/moves?symbol=SOXLBUSD&size=1&days=1&candle=3m", headers=h)
    assert r.get_json()["from_start"] is False



def test_projected_need_on_the_bots_own_grid():
    on_lattice = m.projected_need(0, 0, 10.3, 1, 3, 0, 1, 1, anchor=10.0)     # grid levels 10, 9, 8 (price 10.3 is between 10 and 11)
    assert on_lattice["lots"] == 3 and on_lattice["lowest"] == 8.0
    plain = m.projected_need(0, 0, 10.3, 1, 3, 0, 1, 1)                       # no anchor: 9.3, 8.3, 7.3
    assert abs(plain["lowest"] - 7.3) < 1e-9
    below = m.projected_need(0, 0, 9.5, 1, 2, 0, 1, 1, anchor=12.0)           # anchor above the price: levels 9, 8
    assert below["lowest"] == 8.0


def test_wallet_total_adds_the_dollar_assets():
    class R:
        def __init__(self, *a, **k): pass
        def request(self, *a, **k):
            return {"result": [{"asset_symbol": "USD", "balance": "100", "available_balance": "60"},
                               {"asset_symbol": "USDT", "balance": "40", "available_balance": "40"},
                               {"asset_symbol": "BTC", "balance": "0.5", "available_balance": "0.5"}], "meta": {}}
    import delta_adapter
    old = delta_adapter.DeltaClient
    delta_adapter.DeltaClient = R
    try:
        v = m.real_account_view("k", "s")
    finally:
        delta_adapter.DeltaClient = old
    assert v["wallet_total"] == 140.0 and v["equity"] is None and v["asset"] == "USD" and v["balance"] == 100.0
