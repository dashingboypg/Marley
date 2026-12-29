import json, os, sys, tempfile
sys.path.insert(0, os.path.dirname(__file__))
import botstore as bs
import migrate_settings as mg
import superbot_run as run


class Sec:
    def __init__(self, d):
        self.d, self.gets, self.deleted, self.puts = d, 0, [], []

    def get(self, n):
        self.gets += 1
        return json.loads(json.dumps(self.d[n]))

    def put(self, n, d):
        self.d[n] = d; self.puts.append(n)

    def create(self, n, d):
        assert n not in self.d, "exists"
        self.d[n] = d

    def delete(self, n):
        self.d.pop(n); self.deleted.append(n)


def old_world():
    row = lambda k, sym, step: {"API_Key": k, "API_Secret": "S" + k, "Symbol": sym, "Step": step, "Max_Position": "50"}
    return Sec({"BhavuSox": row("KB", "SOXLBUSD", "1"), "BhavuSNXX": row("KB", "SNXXBUSD", "0.3"),
                "SKSNXX": row("KS", "SNXXBUSD", "0.3"), "NotABot": {"foo": "bar"}})


def test_migration_groups_by_key_and_keeps_every_setting():
    base = tempfile.mkdtemp(); sec = old_world()
    for n in ("BhavuSox", "BhavuSNXX", "SKSNXX", "NotABot", "Ghost"):
        os.makedirs(os.path.join(base, f"state-{n}"))
    out = []
    done = mg.migrate(sec, base, mg.bot_names(base), out=out.append)
    assert done == {"BhavuSox": "acct-Bhavu", "BhavuSNXX": "acct-Bhavu", "SKSNXX": "SKSNXX"}
    assert sec.d["acct-Bhavu"] == {"API_Key": "KB", "API_Secret": "SKB"}
    s = bs.read_settings(base, "BhavuSNXX")
    assert s == {"Symbol": "SNXXBUSD", "Step": "0.3", "Max_Position": "50", "Account": "acct-Bhavu"}
    assert bs.read_settings(base, "NotABot") is None and bs.read_settings(base, "Ghost") is None
    assert mg.migrate(sec, base, mg.bot_names(base), out=out.append) == {}       # running it again changes nothing
    # old secrets are untouched by step 1
    assert "Symbol" in sec.d["BhavuSox"] and not sec.deleted


def test_cleanup_deletes_only_duplicates_and_strips_rows():
    base = tempfile.mkdtemp(); sec = old_world()
    for n in ("BhavuSox", "BhavuSNXX", "SKSNXX"):
        os.makedirs(os.path.join(base, f"state-{n}"))
    names = mg.bot_names(base)
    mg.migrate(sec, base, names, out=lambda x: None)
    mg.cleanup(sec, base, names, out=lambda x: None)
    assert sorted(sec.deleted) == ["BhavuSNXX", "BhavuSox"]                          # the two bot-named copies of the Bhavu keys
    assert sec.d["SKSNXX"] == {"API_Key": "KS", "API_Secret": "SKS"}                  # own key: kept, keys only
    assert "acct-Bhavu" in sec.d
    # a bot still finds everything it needs
    st = bs.BotStore(sec, base)
    assert st.get("BhavuSox")["Symbol"] == "SOXLBUSD" and st.get("BhavuSox")["API_Key"] == "KB"


def test_store_layers_and_caches_the_keys():
    base = tempfile.mkdtemp(); sec = old_world()
    st = bs.BotStore(sec, base)
    assert st.get("BhavuSox")["Symbol"] == "SOXLBUSD"                                 # old layout still reads the secret
    st.put("BhavuSox", {**sec.d["BhavuSox"], "Step": "2"}); assert sec.d["BhavuSox"]["Step"] == "2"
    mg.migrate(sec, base, ["BhavuSox", "BhavuSNXX"], out=lambda x: None)
    before = sec.gets
    for _ in range(5):
        st.get("BhavuSox"); st.get("BhavuSNXX")
    assert sec.gets - before == 1                                                     # ten reads, one AWS call
    st.put("BhavuSox", {**st.get("BhavuSox"), "Step": "5"})
    assert bs.read_settings(base, "BhavuSox")["Step"] == "5" and not any("acct" in p for p in sec.puts)
    assert "API_Key" not in bs.read_settings(base, "BhavuSox")                         # keys never written to the file


def test_delete_keeps_keys_while_another_bot_uses_them():
    base = tempfile.mkdtemp(); sec = old_world()
    mg.migrate(sec, base, ["BhavuSox", "BhavuSNXX"], out=lambda x: None)
    st = bs.BotStore(sec, base)
    st.delete("BhavuSox"); assert "acct-Bhavu" in sec.d and bs.read_settings(base, "BhavuSox") is None
    st.delete("BhavuSNXX"); assert "acct-Bhavu" not in sec.d                           # last bot: keys go too


def test_new_bot_on_old_style_account_keeps_the_keys_when_the_first_is_deleted():
    base = tempfile.mkdtemp(); sec = old_world()
    os.makedirs(os.path.join(base, "state-SKSNXX"))
    st = bs.BotStore(sec, base)
    st.create_bot("Eth", "SKSNXX", {"Symbol": "ETHUSD", "API_Key": "must-not-be-copied"})
    assert "API_Key" not in bs.read_settings(base, "Eth")
    st.delete("SKSNXX"); assert "SKSNXX" in sec.d                                     # still needed by Eth


def test_runner_loads_new_and_old_layouts(monkeypatch=None):
    base = tempfile.mkdtemp(); sec = old_world()
    run.load_secret = lambda sid, region: (sec.d[sid]["API_Key"], sec.d[sid]["API_Secret"], {k.lower(): v for k, v in sec.get(sid).items()})
    assert run.load_bot("SKSNXX", "r", base)[2]["symbol"] == "SNXXBUSD"               # old layout
    mg.migrate(sec, base, ["BhavuSox", "BhavuSNXX"], out=lambda x: None)
    key, secret, rows = run.load_bot("BhavuSNXX", "r", base)
    assert (key, secret) == ("KB", "SKB") and rows["symbol"] == "SNXXBUSD" and "account" not in rows
    conf = run.conf_from_secret(rows, "BhavuSNXX")
    assert list(conf["instruments"]) == ["SNXXBUSD"] and conf["ignored_rows"] == []
