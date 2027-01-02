"""
Marley API - the server side of the "Marley and Me" app.

The phone never holds exchange keys and never talks to Delta or AWS. It logs in here (HTTPS), and this
service, running on the same EC2 as the bots, does the rest:
  * reads each bot's own state files (cycles, profit, lots)
  * start / stop / restart a bot through the `bot` command, only for bots the user owns
  * reads and edits the SETTINGS rows of a bot's AWS secret (never the API key or API secret)
  * lets a user add or remove their own Delta account (API key + secret go straight into AWS)
  * counts price moves from Delta's public candles (any symbol)

Users live in state-api/users.json (scrypt password hashes). Manage them from the terminal:
    python marley_api.py adduser deven --bots DevenSNXX
    python marley_api.py setbots deven DevenSNXX,DevenSox
    python marley_api.py passwd deven
    python marley_api.py deluser deven
    python marley_api.py listusers
    python marley_api.py setadmin rossie          # the admin can make invite codes in the app
    python marley_api.py invite [--days 7]        # prints a one-time sign-up code
Serve:  waitress-serve --listen=127.0.0.1:8787 marley_api:app    (Caddy puts HTTPS in front)
"""
import math
import string
import datetime, getpass, glob, hashlib, hmac, json, logging, os, re, secrets, subprocess, sys, threading, time
from typing import Callable, Dict, List, Optional

from flask import Flask, jsonify, request, g
from botstore import BotStore
from candles import RES_SECONDS
from onetime import RealOneTime, build_plan, parse_side, batch_id, DEFAULT_ROUND, _num
import outlook as outlook_mod
from formulas import CANDLE_SIZES, DEFAULT_CANDLE, history_days, keep_at_least, level_count, range_cycles
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

log = logging.getLogger("marley.api")
BASE = os.path.dirname(os.path.abspath(__file__))
API_DIR = os.environ.get("MARLEY_API_DIR", os.path.join(BASE, "state-api"))
BOT_CMD = os.environ.get("MARLEY_BOT_CMD", "/usr/local/bin/bot")
REGION = os.environ.get("MARLEY_REGION", "ap-south-1")
PROD = "https://api.india.delta.exchange"
NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
USER_RE = re.compile(r"^[a-z0-9_.-]{2,30}$")
SYM_RE = re.compile(r"^[A-Za-z0-9_.:-]{2,30}$")
MIN_PW = 8
TOKEN_DAYS = 14
LOCK_AFTER, LOCK_SECONDS = 5, 15 * 60
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
MAX_USERS = int(os.environ.get("MARLEY_MAX_USERS", "15"))
INVITE_DAYS = 7
CODE_CHARS = "".join(c for c in string.ascii_uppercase if c not in "IO") + "23456789"          # no 0/O/1/I
SECRET_ROWS = {"api_key", "api_secret"}          # never shown, never changed from the app


# ------------------------------------------------------------------ users
def _users_path():
    return os.path.join(API_DIR, "users.json")


def load_users() -> dict:
    try:
        return json.load(open(_users_path()))
    except (OSError, ValueError):
        return {}


def save_users(u: dict):
    os.makedirs(API_DIR, exist_ok=True)
    p = _users_path()
    tmp = p + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(u, f, indent=1)
    os.replace(tmp, p)


def _invites_path():
    return os.path.join(API_DIR, "invites.json")


def load_invites() -> dict:
    try:
        return json.load(open(_invites_path()))
    except (OSError, ValueError):
        return {}


def save_invites(d: dict):
    os.makedirs(API_DIR, exist_ok=True)
    p = _invites_path()
    tmp = p + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, p)


def norm_code(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(code).upper())


def code_hash(code: str) -> str:
    return hashlib.sha256(norm_code(code).encode()).hexdigest()


def new_invite(created_by: str, days: float = INVITE_DAYS) -> tuple:
    """Make a one-time code. Only its hash is stored, so the code is shown once."""
    raw = "".join(secrets.choice(CODE_CHARS) for _ in range(10))
    inv = load_invites()
    inv[code_hash(raw)] = {"by": created_by, "created": int(time.time()),
                           "expires": int(time.time() + days * 86400), "used_by": None, "used": None}
    save_invites(inv)
    return raw[:5] + "-" + raw[5:], inv[code_hash(raw)]["expires"]


def hash_pw(pw: str, salt: Optional[bytes] = None) -> str:
    salt = salt or secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$" + salt.hex() + "$" + h.hex()


def check_pw(pw: str, stored: str) -> bool:
    try:
        _, salt, h = stored.split("$")
        calc = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(calc.hex(), h)
    except Exception:
        return False


def _signing_key() -> str:
    p = os.path.join(API_DIR, "token.key")
    os.makedirs(API_DIR, exist_ok=True)
    if not os.path.exists(p):
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
    return open(p).read().strip()


# ------------------------------------------------------------------ settings rows the app may edit
def _flt(lo=None, hi=None, allow_blank=False):
    def f(v):
        if allow_blank and str(v).strip().lower() in ("", "none", "false", "0"):
            return ""
        x = float(v)
        if (lo is not None and x < lo) or (hi is not None and x > hi):
            raise ValueError(f"must be between {lo} and {hi}")
        return str(x).rstrip("0").rstrip(".") if "." in str(x) else str(x)
    return f


def _int(lo, hi, allow_blank=False):
    def f(v):
        if allow_blank and str(v).strip().lower() in ("", "none"):
            return ""
        x = int(float(v))
        if x < lo or x > hi:
            raise ValueError(f"must be between {lo} and {hi}")
        return str(x)
    return f


def _bool(v):
    s = str(v).strip().lower()
    if s in ("true", "1", "yes", "on"):
        return "true"
    if s in ("false", "0", "no", "off"):
        return "false"
    raise ValueError("must be true or false")


def _sym(v):
    x = str(v).strip().upper()
    if not SYM_RE.match(x):
        raise ValueError("not a valid instrument name")
    return x


EDITABLE = {
    "Symbol": _sym,
    "Step": _flt(1e-9, 1e6),
    "Counter_Step": _flt(1e-9, 1e6),
    "Order_Size": _int(1, 1000),
    "Max_Position": _int(0, 100000),
    "Max_Open_Orders": _int(2, 500),
    "Order_Range_Pct": _flt(0, 100),
    "Compound": _bool,
    "Floor_Price": _flt(0, 1e9, allow_blank=True),
    "Top_Price": _flt(0, 1e9, allow_blank=True),            # where the grid starts; "stop when sold out" waits for it
    "Stop_After_Lots": _int(1, 100000, allow_blank=True),   # blank = the bot never stops by itself
    "Leverage": _flt(1, 200),
}
STOPPED_ONLY = {"Symbol", "Leverage"}              # cannot be changed while the bot is running
REQUIRED = ("Symbol", "Step", "Max_Position")      # a bot cannot start without these
RESET_NEEDED = {"step", "counter_step", "symbol"}         # old state keeps the old layout after these change


# ------------------------------------------------------------------ real backends (replaced in tests)
class AwsSecrets:
    def __init__(self, region=REGION):
        import boto3
        self.c = boto3.client("secretsmanager", region_name=region)

    def get(self, name: str) -> dict:
        return json.loads(self.c.get_secret_value(SecretId=name)["SecretString"])

    def put(self, name: str, d: dict):
        self.c.put_secret_value(SecretId=name, SecretString=json.dumps(d))

    def create(self, name: str, d: dict):
        self.c.create_secret(Name=name, SecretString=json.dumps(d), Description="Marley and Me bot account")

    def delete(self, name: str):
        self.c.delete_secret(SecretId=name, RecoveryWindowInDays=7)      # can be restored for 7 days


def run_bot(cmd: str, name: str, extra: Optional[List[str]] = None) -> tuple:
    args = [BOT_CMD, cmd, name] + (extra or [])
    r = subprocess.run(args, capture_output=True, text=True, timeout=120)
    return r.returncode, (r.stdout + r.stderr).strip()[-600:]


def service_active(name: str) -> bool:
    try:
        r = subprocess.run(["systemctl", "is-active", f"superbot@{name}"], capture_output=True, text=True, timeout=10)
        return r.stdout.strip() == "active"
    except Exception:
        return False


def service_restarting(name: str) -> bool:
    """True while systemd is waiting to restart a bot that stopped by itself (a crash loop)."""
    try:
        r = subprocess.run(["systemctl", "show", f"superbot@{name}", "-p", "ActiveState", "-p", "SubState"],
                           capture_output=True, text=True, timeout=10)
        kv = dict(l.split("=", 1) for l in r.stdout.splitlines() if "=" in l)
        return kv.get("ActiveState") == "activating" or kv.get("SubState") == "auto-restart"
    except Exception:
        return False


def real_delta_view(api_key: str, api_secret: str, symbol: str) -> dict:
    """What Delta really holds for this account and symbol: long lots, average entry and open orders (read only)."""
    from delta_adapter import DeltaClient
    c = DeltaClient(api_key, api_secret, PROD)
    prod = c.request("GET", f"/v2/products/{symbol}")["result"]
    pid = int(prod["id"])
    pos = c.request("GET", "/v2/positions", {"product_id": pid})["result"]
    if isinstance(pos, list):
        pos = next((r for r in pos if int(r.get("product_id", pid)) == pid), {}) or {}
    size = int(float(pos.get("size") or 0))
    lots = size if size > 0 else 0
    entry = float(pos.get("entry_price") or 0) if lots else 0.0
    res = c.request("GET", "/v2/orders", {"product_ids": pid, "states": "open,pending", "page_size": 100})["result"]
    buys = sorted((float(o["limit_price"]) for o in res if o.get("side") == "buy" and o.get("limit_price")), reverse=True)
    sells = sorted(float(o["limit_price"]) for o in res if o.get("side") == "sell" and o.get("limit_price"))
    upl, mark = None, None
    if lots:                                              # open profit and loss the way Delta shows it: at the mark price
        try:
            mark = float(c.request("GET", f"/v2/tickers/{symbol}")["result"]["mark_price"])
            upl = round(lots * float(prod["contract_value"]) * (mark - entry), 4)
        except Exception:
            upl = None
    return {"lots": lots, "entry": round(entry, 6), "buys": buys, "sells": sells, "upl": upl, "mark": mark}


def real_fills(api_key: str, api_secret: str, symbol: str, since_ts: float) -> dict:
    """Lots Delta says were bought and sold on this symbol since a time (read only)."""
    from delta_adapter import DeltaClient
    c = DeltaClient(api_key, api_secret, PROD)
    pid = int(c.request("GET", f"/v2/products/{symbol}")["result"]["id"])
    buys = sells = 0
    after = None
    for _ in range(40):
        q = {"product_ids": pid, "start_time": int(since_ts * 1_000_000), "page_size": 200}
        if after:
            q["after"] = after
        j = c.request("GET", "/v2/fills", q)
        for f in j.get("result") or []:
            n = int(float(f.get("size") or 0))
            if f.get("side") == "buy":
                buys += n
            elif f.get("side") == "sell":
                sells += n
        after = (j.get("meta") or {}).get("after")
        if not after:
            break
    return {"buys": buys, "sells": sells}


def plain_alert(text: str) -> str:
    """Say in plain words what the bot's short notices mean."""
    m_ = re.match(r"^unverified orders: (\d+)$", str(text).strip())
    if m_:
        n = int(m_.group(1))
        return (f"{n} order{'s' if n != 1 else ''} on Delta could not be matched with the bot's record yet. "
                "The bot checks again on its next round.")
    return str(text)


def verify_keys(api_key: str, api_secret: str) -> tuple:
    """Ask Delta something only a valid key from this server's whitelisted IP can read."""
    try:
        from delta_adapter import DeltaClient, DeltaError
        DeltaClient(api_key, api_secret, PROD).request("GET", "/v2/wallet/balances")
        return True, ""
    except Exception as e:
        code = str(getattr(e, "code", e))
        if "ip" in code.lower() and "white" in code.lower():
            return False, "Delta says this server's IP is not whitelisted for the key. Whitelist 13.201.138.94 on the key."
        if "invalid" in code.lower() or "signature" in code.lower() or "api_key" in code.lower():
            return False, "Delta did not accept that key and secret. Check them and try again."
        return False, "Could not check the key with Delta. Try again in a minute."


def product_exists(symbol: str) -> bool:
    import requests
    try:
        j = requests.get(f"{PROD}/v2/products/{symbol}", timeout=8).json()
        return bool(j.get("success")) and bool(j.get("result"))
    except Exception:
        return False


def public_contract(symbol: str) -> Optional[float]:
    """Size of one lot in the underlying (0.1 for SOXLBUSD), from Delta's public product data."""
    import requests
    try:
        j = requests.get(f"{PROD}/v2/products/{symbol}", timeout=8).json()
        return float((j.get("result") or {}).get("contract_value"))
    except Exception:
        return None


def public_instruments() -> List[dict]:
    """Live perpetual futures on Delta India: [{symbol, underlying, contract_value, tick_size}]."""
    import requests
    j = requests.get(f"{PROD}/v2/products", timeout=15).json()
    out = []
    for p in j.get("result") or []:
        if p.get("contract_type") != "perpetual_futures" or p.get("state") not in (None, "live"):
            continue
        try:
            cv = float(p.get("contract_value"))
        except (TypeError, ValueError):
            continue
        out.append({"symbol": p.get("symbol"), "underlying": (p.get("underlying_asset") or {}).get("symbol", ""),
                    "contract_value": cv, "tick_size": p.get("tick_size")})
    return sorted((o for o in out if o["symbol"]), key=lambda o: o["symbol"])


def public_price(symbol: str) -> Optional[float]:
    import requests
    try:
        j = requests.get(f"{PROD}/v2/tickers/{symbol}", timeout=8).json()
        r = j.get("result") or {}
        return float(r.get("mark_price") or r.get("close"))
    except Exception:
        return None


# ------------------------------------------------------------------ bot state (read from its own files)
def state_dir(name: str) -> str:
    return os.path.join(BASE, f"state-{name}")


def read_ledger(name: str) -> Optional[dict]:
    files = sorted(glob.glob(os.path.join(state_dir(name), "*.ledger.json")))
    if not files:
        return None
    try:
        d = json.load(open(files[0]))
    except (OSError, ValueError):
        return None
    d["_symbol"] = os.path.basename(files[0]).split(".ledger.json")[0]
    return d


def ledger_numbers(d: dict) -> dict:
    obls = d.get("obls", {})
    done = [o for o in obls.values() if o.get("done")]
    open_ = [o for o in obls.values() if not o.get("done")]
    return {"symbol": d.get("_symbol"), "held_lots": len(open_), "cycles_done": len(done),
            "net": round(d.get("net", 0.0), 4), "fees": round(d.get("fees", 0.0), 4),
            "gross": round(d.get("realised_gross", 0.0), 4), "bonus_lots": d.get("bonus_n", 0),
            "alerts": d.get("alerts", [])[-3:], "mode": d.get("mode", "run"),
            "next_sells": sorted(o["price"] for o in open_)[:5]}


def today_ist() -> str:
    return datetime.datetime.now(IST).strftime("%Y-%m-%d")


def day_base(name: str, net: float, cycles: int, today: Optional[str] = None) -> dict:
    """Profit and cycles at the start of today (the first time we saw the bot today)."""
    today = today or today_ist()
    p = os.path.join(API_DIR, "days.json")
    try:
        d = json.load(open(p))
    except (OSError, ValueError):
        d = {}
    b = d.get(name)
    if not b or b.get("date") != today:
        b = {"date": today, "net": net, "cycles": cycles}
        d[name] = b
        os.makedirs(API_DIR, exist_ok=True)
        json.dump(d, open(p + ".tmp", "w"))
        os.replace(p + ".tmp", p)
    return b


def record_daily(name: str, net: float, cycles: int, today: Optional[str] = None, keep: int = 400):
    """Remember each day's first and last profit and cycle count, so the app can list profit per day."""
    today = today or today_ist()
    p = os.path.join(API_DIR, "daily.json")
    try:
        d = json.load(open(p))
    except (OSError, ValueError):
        d = {}
    d.setdefault("_since", {}).setdefault(name, {"ts": time.time(), "net": net, "cycles": cycles})   # where the app's own counting starts
    days = d.setdefault(name, {})
    row = days.get(today)
    if row is None:
        days[today] = [net, cycles, net, cycles]
    else:
        row[2], row[3] = net, cycles
    for old in sorted(days)[:-keep]:
        days.pop(old)
    os.makedirs(API_DIR, exist_ok=True)
    json.dump(d, open(p + ".tmp", "w"))
    os.replace(p + ".tmp", p)


def daily_list(names, days: int = 14) -> dict:
    """Profit and cycles per day, newest first, added up over the given bots. A day's profit is the change in the
    bot's total profit since the end of its previous recorded day (or since it was first seen that day)."""
    try:
        d = json.load(open(os.path.join(API_DIR, "daily.json")))
    except (OSError, ValueError):
        d = {}
    total: Dict[str, list] = {}
    since = None
    for n in names:
        rec = d.get(n) or {}
        prev = None
        for day in sorted(rec):
            f_net, f_cyc, l_net, l_cyc = rec[day]
            b_net, b_cyc = (prev if prev else (f_net, f_cyc))
            t = total.setdefault(day, [0.0, 0])
            t[0] += l_net - b_net
            t[1] += l_cyc - b_cyc
            prev = (l_net, l_cyc)
            since = day if since is None or day < since else since
    rows = [{"date": k, "profit": round(v[0], 4), "cycles": v[1]} for k, v in sorted(total.items(), reverse=True)[:days]]
    return {"days": rows, "since": since}


def record_all(users=None):
    """Called every few minutes by the server itself, so days are recorded even when nobody opens the app."""
    users = users if users is not None else load_users()
    seen = set()
    for u in users.values():
        for n in u.get("bots", []):
            if n in seen:
                continue
            seen.add(n)
            d = read_ledger(n)
            if d:
                nums = ledger_numbers(d)
                record_daily(n, nums["net"], nums["cycles_done"])


# ------------------------------------------------------------------ move counting (public candles)
MAX_LEVELS = 20000


def moves_report(candles, size: float, bottom: Optional[float] = None, max_levels: Optional[int] = None,
                 from_start: bool = False, counter: Optional[float] = None) -> dict:
    """What a grid with step `size` would have done in the period: Top is the period's highest price (whole range) or,
    with `from_start`, its first price (a bot started then has no lots above it); Bottom is the period's lowest
    (or the Bottom given, or as many levels as `max_levels` allows), fixed levels in between."""
    high = max(c[2] for c in candles)
    hi = candles[0][1] if from_start else high
    lo = min(c[3] for c in candles)
    bot = min(bottom, hi) if bottom else lo
    if max_levels:
        bot = max(bot, hi - (max_levels - 1) * size)
    if level_count(hi, bot, size) > MAX_LEVELS:
        raise ValueError(f"that is more than {MAX_LEVELS} levels: use a bigger step")
    sim = range_cycles(candles, hi, bot, size, counter)
    return {"counter": sim["counter"], "moves": sim["moves"], "cycles": sim["cycles"], "max_lots": sim["max_lots"], "peak_cost": round(sim["peak_cost"], 4),
            "held_end": sim["held_end"], "held_cost": round(sim["held_cost"], 4), "cycle_vol": round(sim["cycle_vol"], 4),
            "top": hi, "bottom": bot, "levels": sim["levels"], "anchor": hi, "high": high, "low": lo, "from_start": bool(from_start),
            "range_pct": round(100 * (high - lo) / lo, 2) if lo else None,
            "first": candles[0][1], "last": candles[-1][4]}


def get_candles(candle_fetcher, sym: str, res: str, days: float):
    """Candles for the last `days` days at one candle size, from Delta (finished chunks are kept on disk)."""
    end = int(time.time())
    if candle_fetcher:
        return candle_fetcher(sym, res, end - int(days * 86400), end)
    from candles import fetch_candles
    return fetch_candles(sym, res, end - int(days * 86400), end, cache_dir=os.path.join(API_DIR, "candles"))


def purge_old_candle_files(folder: Optional[str] = None) -> int:
    """1 minute candles are no longer used anywhere: remove any saved copies."""
    folder = folder or os.path.join(API_DIR, "candles")
    n = 0
    for p in glob.glob(os.path.join(folder, "*_1m_*.json")):
        try:
            os.remove(p)
            n += 1
        except OSError:
            pass
    return n


def real_account_view(api_key: str, api_secret: str) -> dict:
    """Money on the Delta account (read only): the asset with the largest balance, with free margin."""
    from delta_adapter import DeltaClient
    resp = DeltaClient(api_key, api_secret, PROD).request("GET", "/v2/wallet/balances")
    rows = resp.get("result") or []
    try:
        equity = float((resp.get("meta") or {}).get("net_equity"))      # Delta's own total account value (wallet + open P&L)
    except (TypeError, ValueError):
        equity = None
    best, best_usd, usd_total, usd_seen = None, None, 0.0, False
    for r in rows:
        try:
            bal = float(r.get("balance") or 0)
        except (TypeError, ValueError):
            continue
        if str(r.get("asset_symbol") or r.get("symbol") or "").upper() in ("USD", "USDT", "USDC"):
            usd_total, usd_seen = usd_total + bal, True                  # dollar assets add up; other coins would need a price
            if best_usd is None or bal > best_usd[0]:
                best_usd = (bal, r)
        if best is None or bal > best[0]:
            best = (bal, r)
    if best_usd is not None:
        best = best_usd                                                   # the dollar wallet is the one margin is taken from
    if best is None:
        return {"asset": "", "balance": 0.0, "available": 0.0, "equity": equity}
    bal, r = best
    try:
        avail = float(r.get("available_balance"))
    except (TypeError, ValueError):
        avail = bal
    return {"asset": str(r.get("asset_symbol") or r.get("symbol") or ""), "balance": round(bal, 4), "available": round(avail, 4),
            "wallet_total": round(usd_total if usd_seen else bal, 4), "equity": None if equity is None else round(equity, 4)}


def projected_need(held: int, entry: float, price: float, step: float, max_position: int, floor: float,
                   leverage: float, contract: float, cushion: float = 0.1, anchor: Optional[float] = None) -> dict:
    """What a bot may still need if the price falls until it holds Max Position lots (or hits its floor):
    the loss on all of them at the lowest buy, plus the margin on those lots valued at that price, plus a cushion.
    With the bot's `anchor` the future buys sit on its own grid (anchor - k*step); without it, one step apart below the price."""
    held = max(0, int(held))
    entry = entry if entry and entry > 0 else price
    levels = []
    p = price - step
    if anchor and anchor > 0 and step > 0:
        p = anchor + math.floor((price - anchor) / step - 1e-9) * step           # the grid level just below the price
    while step > 0 and len(levels) < max(0, max_position - held) and p > 0 and p >= (floor or 0):
        levels.append(p)
        p -= step
    low = levels[-1] if levels else price
    value = contract * (held * entry + sum(levels))
    loss = contract * (held * max(0.0, entry - low) + sum(x - low for x in levels))
    margin = value / leverage if leverage > 0 else value                      # locked when the lots are bought
    at_bottom = contract * (held + len(levels)) * low                         # the same lots valued at the lowest price
    keep = keep_at_least(loss, at_bottom, leverage, cushion)
    return {"margin": round(margin, 2), "loss": round(loss, 2), "keep": round(keep, 2),
            "lots": held + len(levels), "lowest": round(low, 6)}


# ------------------------------------------------------------------ server update (admin button)
UPDATE_UNIT = "marley-update"


def update_running() -> bool:
    try:
        return subprocess.run(["systemctl", "is-active", "--quiet", UPDATE_UNIT], timeout=10).returncode == 0
    except Exception:
        return False


def update_info() -> dict:
    """What the Update server card shows: the version line now on the server, whether an update is running, the end of its log."""
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        version = open(os.path.join(here, "VERSION")).read().strip().splitlines()[0]
    except Exception:
        version = ""
    try:
        log = open(os.path.join(BASE, "update.log"), errors="replace").read().strip().splitlines()[-14:]
    except Exception:
        log = []
    return {"running": update_running(), "version": version, "log": log}


def start_update() -> None:
    """Run the fixed update (git pull, then update.sh) in its own systemd unit, so it survives the API restart it causes.
    Nothing from the phone goes into the command."""
    import pwd
    here = os.path.dirname(os.path.abspath(__file__))
    log = os.path.join(BASE, "update.log")
    os.makedirs(BASE, exist_ok=True)
    with open(log, "w") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + "update started\n")
    me = pwd.getpwuid(os.getuid())
    cmd = ["sudo", "-n", "systemd-run", "--unit", UPDATE_UNIT, "--collect", "--uid", me.pw_name, "--working-directory", here,
           "--setenv", "HOME=" + me.pw_dir, "--property", "StandardOutput=append:" + log, "--property", "StandardError=append:" + log,
           "bash", "-c", "git pull --ff-only && bash update.sh && echo UPDATE DONE"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "could not start the update").strip()[-300:])


# ------------------------------------------------------------------ the app
class _Busy:
    """One control command per bot at a time (a double tap must not cancel orders twice)."""
    def __init__(self):
        self._lock, self._names = threading.Lock(), set()

    def add_if_free(self, n):
        with self._lock:
            if n in self._names:
                return False
            self._names.add(n)
            return True

    def release(self, n):
        with self._lock:
            self._names.discard(n)


def create_app(secrets_client=None, bot_runner: Callable = run_bot, active: Callable = service_active,
               price: Callable = public_price, candle_fetcher: Optional[Callable] = None,
               sign_key: Optional[str] = None, verify: Callable = verify_keys,
               symbol_ok: Callable = product_exists, contract: Callable = public_contract,
               instruments: Callable = public_instruments, restarting: Callable = service_restarting,
               delta_view: Callable = real_delta_view, account_view: Callable = real_account_view,
               fills_view: Callable = real_fills,
               updater: Callable = start_update, update_state: Callable = update_info,
               onetime: Optional[object] = None) -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 32 * 1024
    if candle_fetcher is None:
        purge_old_candle_files()                         # 1 minute candles are gone from the app: drop their saved copies
    ser = URLSafeTimedSerializer(sign_key or _signing_key(), salt="marley-login")
    fails: Dict[str, list] = {}                          # key -> [count, locked_until]
    state = {"sec": BotStore(secrets_client, lambda: BASE) if secrets_client is not None else None, "inst": (0, [])}
    setup_cache: Dict[str, tuple] = {}                   # bot -> (time, missing rows)
    money_cache: Dict[str, tuple] = {}                   # user -> (time, account money rows)
    home_cache: Dict[str, tuple] = {}                    # user -> (time, home screen numbers from Delta)

    def sec():
        if state["sec"] is None:
            state["sec"] = BotStore(AwsSecrets(), lambda: BASE)
        return state["sec"]

    @app.after_request
    def headers(r):
        r.headers["Cache-Control"] = "no-store"
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Strict-Transport-Security"] = "max-age=31536000"
        return r

    def err(msg, code=400):
        return jsonify({"error": msg}), code

    def lock_key():
        return request.headers.get("X-Forwarded-For", request.remote_addr or "?").split(",")[0].strip()

    def locked(*keys):
        now = time.time()
        return any(fails.get(k, [0, 0])[1] > now for k in keys)

    def note_fail(*keys):
        for k in keys:
            c = fails.setdefault(k, [0, 0])
            c[0] += 1
            if c[0] >= LOCK_AFTER:
                c[1], c[0] = time.time() + LOCK_SECONDS, 0

    def auth(fn):
        def wrapper(*a, **kw):
            h = request.headers.get("Authorization", "")
            if not h.startswith("Bearer "):
                return err("login required", 401)
            try:
                data = ser.loads(h[7:], max_age=TOKEN_DAYS * 86400)
            except (BadSignature, SignatureExpired):
                return err("login expired, please sign in again", 401)
            u = load_users().get(data.get("u"))
            if not u or u.get("tv", 0) != data.get("tv", 0):
                return err("login expired, please sign in again", 401)
            g.user, g.name = u, data["u"]
            return fn(*a, **kw)
        wrapper.__name__ = fn.__name__
        return wrapper

    def owned(name: str):
        if not NAME_RE.match(name or "") or name not in g.user.get("bots", []):
            return None
        return name

    def status_of(name: str) -> str:
        if active(name):
            return "running"
        return "restarting" if restarting(name) else "stopped"

    def missing_setup(name: str) -> List[str]:
        """Required rows still empty. A bot that has run before (has a record) is complete by definition."""
        if read_ledger(name):
            return []
        hit = setup_cache.get(name)
        if hit and time.time() - hit[0] < 30:
            return hit[1]
        try:
            low = {k.lower(): v for k, v in sec().get(name).items()}
        except Exception:
            return []                                    # cannot tell: do not block
        miss = []
        for k in REQUIRED:
            v = str(low.get(k.lower(), "")).strip()
            try:
                bad = (not v) or (k != "Symbol" and not float(v) > 0)
            except ValueError:
                bad = True
            if bad:
                miss.append(k)
        setup_cache[name] = (time.time(), miss)
        return miss

    def is_admin() -> bool:
        return bool(g.user.get("admin"))

    def session(name: str, u: dict):
        return {"token": ser.dumps({"u": name, "tv": u.get("tv", 0)}), "username": name,
                "bots": u.get("bots", []), "admin": bool(u.get("admin"))}

    # ---- login
    @app.post("/api/login")
    def login():
        b = request.get_json(silent=True) or {}
        user = str(b.get("username", "")).strip().lower()
        pw = str(b.get("password", ""))
        ip = "ip:" + lock_key()
        if locked(ip, "u:" + user):
            return err("too many wrong attempts, try again in 15 minutes", 429)
        u = load_users().get(user)
        ok = bool(u) and check_pw(pw, u["pw"])
        if not u:
            hash_pw(pw)                                  # same time whether or not the user exists
        if not ok:
            note_fail(ip, "u:" + user)
            return err("wrong username or password", 401)
        fails.pop("u:" + user, None)
        return jsonify(session(user, u))

    # ---- sign-up with a one-time invite code
    @app.post("/api/signup")
    def signup():
        b = request.get_json(silent=True) or {}
        ip = "su:" + lock_key()
        if locked(ip):
            return err("too many wrong attempts, try again in 15 minutes", 429)
        user = str(b.get("username", "")).strip().lower()
        pw = str(b.get("password", ""))
        inv = load_invites()
        rec = inv.get(code_hash(b.get("code", ""))) if len(norm_code(b.get("code", ""))) == 10 else None
        if not rec or rec.get("used_by") or rec["expires"] < time.time():
            note_fail(ip)
            return err("that invite code is not valid (it may have been used or expired)", 400)
        if not re.match(r"^[a-z][a-z0-9_]{2,19}$", user):
            return err("username: 3 to 20 characters, start with a letter, then letters, digits or _")
        if len(pw) < MIN_PW:
            return err(f"the password needs at least {MIN_PW} characters")
        users = load_users()
        if user in users:
            return err("that username is taken")
        if len(users) >= MAX_USERS:
            return err("this server has no room for more users")
        users[user] = {"pw": hash_pw(pw), "bots": [], "tv": 0}
        save_users(users)
        rec["used_by"], rec["used"] = user, int(time.time())
        save_invites(inv)
        log.warning("signup: %s joined with an invite from %s", user, rec.get("by"))
        return jsonify(session(user, users[user])), 201

    # ---- invites (admin only)
    @app.post("/api/invites")
    @auth
    def make_invite():
        if not is_admin():
            return err("only the admin can make invite codes", 403)
        days = float((request.get_json(silent=True) or {}).get("days", INVITE_DAYS) or INVITE_DAYS)
        code, exp = new_invite(g.name, min(max(days, 1), 30))
        return jsonify({"code": code, "expires": exp}), 201

    @app.get("/api/invites")
    @auth
    def list_invites():
        if not is_admin():
            return err("only the admin can see invite codes", 403)
        now = time.time()
        rows = [{"id": h[:6], "created": r["created"], "expires": r["expires"], "used_by": r.get("used_by"),
                 "state": "used" if r.get("used_by") else ("expired" if r["expires"] < now else "open")}
                for h, r in load_invites().items()]
        return jsonify({"invites": sorted(rows, key=lambda r: -r["created"])[:30]})

    # ---- server update (admin only; the command is fixed, nothing from the phone is run)
    @app.get("/api/admin/update")
    @auth
    def update_status():
        if not is_admin():
            return err("only the admin can update the server", 403)
        return jsonify(update_state())

    @app.post("/api/admin/update")
    @auth
    def update_server():
        if not is_admin():
            return err("only the admin can update the server", 403)
        if update_state().get("running"):
            return err("an update is already running", 409)
        try:
            updater()
        except Exception as e:
            log.warning("update could not start: %s", e)
            return err("could not start the update: " + str(e)[:200], 500)
        log.warning("server update started by %s", g.name)
        return jsonify({"started": True}), 202

    @app.get("/api/health")
    def health():
        return jsonify({"ok": True})

    @app.get("/api/me")
    @auth
    def me():
        return jsonify({"username": g.name, "bots": g.user.get("bots", []), "admin": is_admin()})

    # ---- bots
    def bot_row(name):
        d = read_ledger(name)
        st = status_of(name)
        row = {"name": name, "running": st != "stopped", "status": st, "state": None, "setup_needed": missing_setup(name)}
        if d:
            n = ledger_numbers(d)
            n["alerts"] = [plain_alert(a) for a in n["alerts"]] if st != "stopped" else []   # a stopped bot checks nothing
            base = day_base(name, n["net"], n["cycles_done"])
            record_daily(name, n["net"], n["cycles_done"])
            n["today_net"] = round(n["net"] - base["net"], 4)
            n["today_cycles"] = n["cycles_done"] - base["cycles"]
            n["price"] = price(n["symbol"]) if n["symbol"] else None
            row["state"] = n
        return row

    @app.get("/api/bots")
    @auth
    def bots():
        return jsonify({"bots": [bot_row(n) for n in g.user.get("bots", [])]})

    @app.get("/api/bots/<name>")
    @auth
    def bot(name):
        if not owned(name):
            return err("no such bot", 404)
        return jsonify(bot_row(name))

    @app.get("/api/bots/<name>/info")
    @auth
    def bot_info(name):
        """Everything the Bot screen needs in one call: settings, lot size, price, open lots, what Delta really holds."""
        if not owned(name):
            return err("no such bot", 404)
        try:
            low = {k.lower(): v for k, v in sec().get(name).items()}
        except Exception as e:
            return err(f"cannot read settings: {type(e).__name__}", 502)
        d = read_ledger(name)
        sym = str(low.get("symbol") or (d or {}).get("_symbol") or "").upper()
        settings = {k: low.get(k.lower(), "") for k in EDITABLE}
        settings["Symbol"] = sym
        settings["Leverage"] = settings.get("Leverage") or "1"
        for k, dflt in (("Order_Range_Pct", "10"), ("Max_Open_Orders", "90"), ("Order_Size", "1")):
            settings[k] = settings.get(k) or dflt                # an empty row is not "no limit": the bot uses this default, so show it
        lots = []
        if d:
            lots = sorted([round(o["price"], 4), round(o.get("cost") or 0.0, 4)]
                          for o in d.get("obls", {}).values() if not o.get("done"))
        st = status_of(name)
        delta = None
        if sym and low.get("api_key") and low.get("api_secret"):
            try:
                delta = delta_view(str(low["api_key"]), str(low["api_secret"]), sym)
            except Exception as e:
                code = str(getattr(e, "code", e))
                delta = {"error": "Could not read your account from Delta (" + code[:60] + ")."}
        alerts = [plain_alert(a) for a in ((d or {}).get("alerts") or [])[-20:]] if st != "stopped" else []
        return jsonify({"name": name, "symbol": sym, "running": st != "stopped", "status": st, "settings": settings,
                        "contract_value": contract(sym) if sym else None, "price": price(sym) if sym else None,
                        "anchor": (d or {}).get("anchor"), "lots": lots, "alerts": alerts, "delta": delta,
                        "setup_needed": missing_setup(name),
                        "state": ledger_numbers(d) if d else None})

    def twin_running(name):
        """Another bot (anyone's) running on the same Delta account and instrument as this one, or None."""
        try:
            me = {k.lower(): v for k, v in sec().get(name).items()}
        except Exception:
            return None
        key, sym = str(me.get("api_key", "")), str(me.get("symbol", "")).upper()
        if not key or not sym:
            return None
        for u in load_users().values():
            for b2 in u.get("bots", []):
                if b2 == name:
                    continue
                try:
                    d0 = {k.lower(): v for k, v in sec().get(b2).items()}
                except Exception:
                    continue
                if str(d0.get("api_key", "")) == key and str(d0.get("symbol", "")).upper() == sym and status_of(b2) != "stopped":
                    return b2 if b2 in g.user.get("bots", []) else "another user's bot"
        return None

    @app.post("/api/bots/<name>/<action>")
    @auth
    def bot_action(name, action):
        if not owned(name):
            return err("no such bot", 404)
        if action not in ("start", "stop", "restart", "repair", "fresh", "stop-keep-orders"):
            return err("unknown action", 404)
        b = request.get_json(silent=True) or {}
        if action in ("start", "restart", "repair", "fresh"):
            miss = missing_setup(name)
            if miss:
                return err("finish the setup first: " + ", ".join(miss))
            twin = twin_running(name)
            if twin:
                return err(f"Not started: {twin} is running on the same Delta account and instrument. "
                           "Two bots on one instrument would cancel and fight over each other's orders. Stop one of them first.", 409)
        if action in ("stop", "stop-keep-orders") and str(b.get("confirm", "")) != name:
            return err("type the bot name to confirm", 400)
        cmd, extra = ("stop", ["--keep-orders"]) if action == "stop-keep-orders" else (action, None)
        if not busy_bots.add_if_free(name):
            return err("Another command on this bot is still running. Wait for it to finish.", 409)
        try:
            code, out = bot_runner(cmd, name, extra)
        finally:
            busy_bots.release(name)
        log.warning("user %s: %s %s -> %s", g.name, action, name, code)
        if code != 0:
            return err(f"command failed: {out}", 500)
        return jsonify({"ok": True, "message": out})

    # ---- settings
    @app.get("/api/bots/<name>/settings")
    @auth
    def get_settings(name):
        if not owned(name):
            return err("no such bot", 404)
        try:
            d = sec().get(name)
        except Exception as e:
            return err(f"cannot read settings: {type(e).__name__}", 502)
        low = {k.lower(): v for k, v in d.items()}
        vals = {k: low.get(k.lower(), "") for k in EDITABLE}
        return jsonify({"settings": vals, "symbol": low.get("symbol", "")})

    @app.put("/api/bots/<name>/settings")
    @auth
    def put_settings(name):
        if not owned(name):
            return err("no such bot", 404)
        b = (request.get_json(silent=True) or {}).get("settings")
        if not isinstance(b, dict) or not b:
            return err("no settings given")
        new, bad = {}, {}
        lookup = {k.lower(): k for k in EDITABLE}
        for k, v in b.items():
            canon = lookup.get(str(k).lower())
            if not canon:
                bad[k] = "this setting cannot be changed from the app"
                continue
            try:
                new[canon] = EDITABLE[canon](v)
            except (ValueError, TypeError) as e:
                bad[k] = str(e) or "invalid value"
        try:
            d = sec().get(name)
        except Exception as e:
            return err(f"cannot read settings: {type(e).__name__}", 502)
        keymap = {k.lower(): k for k in d}               # keep each row's own spelling
        cur = lambda k: str(d.get(keymap.get(k.lower(), k), "")).strip()
        if not bad:
            for k in STOPPED_ONLY & set(new):
                if cur(k).upper() == new[k].upper() or (k == "Leverage" and cur(k) and float(cur(k)) == float(new[k])):
                    continue
                if status_of(name) != "stopped":
                    bad[k] = "stop the bot first, then change this"
            if "Symbol" in new and "Symbol" not in bad and cur("Symbol").upper() != new["Symbol"]:
                if read_ledger(name):
                    bad["Symbol"] = ("this account already has a trading record for " + (cur("Symbol") or "its instrument")
                                     + ". To trade another instrument, add it as a new account.")
                elif not symbol_ok(new["Symbol"]):
                    bad["Symbol"] = "Delta has no instrument with that name"
        if bad:
            return jsonify({"error": "some values were not accepted", "fields": bad}), 400
        changed = []
        for canon, val in new.items():
            real = keymap.get(canon.lower(), canon)
            if real.lower() in SECRET_ROWS:
                continue
            if str(d.get(real, "")) != val:
                d[real] = val
                changed.append(canon)
        if changed:
            try:
                sec().put(name, d)
            except Exception as e:
                return err(f"cannot save settings (AWS permission?): {type(e).__name__}", 502)
            setup_cache.pop(name, None)
        log.warning("user %s: settings %s changed %s", g.name, name, changed)
        return jsonify({"ok": True, "changed": changed, "restart_needed": bool(changed),
                        "reset_needed": any(c.lower() in RESET_NEEDED for c in changed),
                        "setup_needed": missing_setup(name)})

    # ---- password
    @app.post("/api/password")
    @auth
    def change_password():
        b = request.get_json(silent=True) or {}
        old, new = str(b.get("old", "")), str(b.get("new", ""))
        if locked("pw:" + g.name):
            return err("too many wrong attempts, try again in 15 minutes", 429)
        users = load_users()
        if not check_pw(old, users[g.name]["pw"]):
            note_fail("pw:" + g.name)
            return err("the current password is wrong", 401)
        if len(new) < MIN_PW:
            return err(f"the new password needs at least {MIN_PW} characters")
        users[g.name]["pw"] = hash_pw(new)
        users[g.name]["tv"] = users[g.name].get("tv", 0) + 1          # every phone signs in again
        save_users(users)
        return jsonify({"ok": True, "token": ser.dumps({"u": g.name, "tv": users[g.name]["tv"]})})

    # ---- add / remove an account (a Delta API key of the user's own)
    LABEL_RE = re.compile(r"^[A-Za-z0-9]{1,20}$")
    MAX_BOTS = 6

    @app.post("/api/accounts")
    @auth
    def add_account():
        b = request.get_json(silent=True) or {}
        label = str(b.get("label", "")).strip()
        key, secret = str(b.get("api_key", "")).strip(), str(b.get("api_secret", "")).strip()
        sym = str(b.get("symbol", "")).strip().upper()
        if not LABEL_RE.match(label):
            return err("give the account a short name: letters and digits only")
        if not (8 <= len(key) <= 200 and 8 <= len(secret) <= 300) or re.search(r"\s", key + secret):
            return err("the API key and secret look wrong")
        if not SYM_RE.match(sym):
            return err("bad symbol")
        if len(g.user.get("bots", [])) >= MAX_BOTS:
            return err(f"at most {MAX_BOTS} accounts per login")
        try:
            vals = {"Step": _flt(1e-9, 1e6)(b.get("step")), "Max_Position": _int(1, 100000)(b.get("max_position")),
                    "Leverage": _flt(1, 200)(b.get("leverage")),
                    "Order_Size": _int(1, 1000)(b.get("order_size", 1)),
                    "Max_Open_Orders": _int(2, 500)(b.get("max_open_orders", 60))}
            vals["Counter_Step"] = _flt(1e-9, 1e6)(b.get("counter_step") or vals["Step"])
        except (ValueError, TypeError):
            return err("step, max position and leverage must be numbers (step above 0)")
        name = f"{g.name}-{label}"
        if name in g.user.get("bots", []):
            return err("you already have an account with that name")
        if locked("add:" + g.name):
            return err("too many failed tries, wait 15 minutes", 429)
        for mine in g.user.get("bots", []):                 # the same Delta account must not run twice
            try:
                d0 = {k.lower(): v for k, v in sec().get(mine).items()}
            except Exception:
                continue
            if str(d0.get("api_key", "")) == key:
                return err("that API key is already added. To trade another instrument on it, use New bot on this account in the Strategy tab.")
        if not symbol_ok(sym):
            return err("Delta has no instrument with that symbol")
        ok, why = verify(key, secret)
        if not ok:
            note_fail("add:" + g.name)
            return err(why, 400)
        d = {"API_Key": key, "API_Secret": secret, "Symbol": sym, **vals}
        try:
            sec().create(name, d)
        except Exception as e:
            return err(f"could not save the account: {type(e).__name__}", 502)
        users = load_users()
        users[g.name].setdefault("bots", []).append(name)
        save_users(users)
        log.warning("user %s: added account %s (%s)", g.name, name, sym)
        return jsonify({"ok": True, "name": name, "note": "Account saved. Start it from the Home screen when you are ready."}), 201

    @app.post("/api/accounts/keys")
    @auth
    def add_keys():
        """Step 1 of setup: the API key and secret, checked with Delta and stored. Settings come next."""
        b = request.get_json(silent=True) or {}
        label = str(b.get("label", "")).strip()
        key, secret = str(b.get("api_key", "")).strip(), str(b.get("api_secret", "")).strip()
        if not LABEL_RE.match(label):
            return err("give the account a short name: letters and digits only")
        if not (8 <= len(key) <= 200 and 8 <= len(secret) <= 300) or re.search(r"\s", key + secret):
            return err("the API key and secret look wrong")
        if len(g.user.get("bots", [])) >= MAX_BOTS:
            return err(f"at most {MAX_BOTS} accounts per login")
        name = f"{g.name}-{label}"
        if name in g.user.get("bots", []):
            return err("you already have an account with that name")
        if locked("add:" + g.name):
            return err("too many failed tries, wait 15 minutes", 429)
        for owner in load_users().values():              # one Delta account must never run two bots
            for other in owner.get("bots", []):
                try:
                    d0 = {k.lower(): v for k, v in sec().get(other).items()}
                except Exception:
                    continue
                if str(d0.get("api_key", "")) == key:
                    if other in g.user.get("bots", []):
                        return err("you already added that API key. To trade another instrument on it, use New bot on this account in the Strategy tab.")
                    return err("that API key is already added to this server")
        ok, why = verify(key, secret)
        if not ok:
            note_fail("add:" + g.name)
            return err(why, 400)
        try:
            sec().create(name, {"API_Key": key, "API_Secret": secret})
        except Exception as e:
            return err(f"could not save the account: {type(e).__name__}", 502)
        users = load_users()
        users[g.name].setdefault("bots", []).append(name)
        save_users(users)
        setup_cache.pop(name, None)
        log.warning("user %s: added keys for %s", g.name, name)
        return jsonify({"ok": True, "name": name, "setup_needed": list(REQUIRED)}), 201

    @app.get("/api/instruments")
    @auth
    def get_instruments():
        t, rows = state["inst"]
        if not rows or time.time() - t > 3600:
            try:
                rows = instruments()
                state["inst"] = (time.time(), rows)
            except Exception as e:
                if not rows:
                    return err(f"could not get the instrument list from Delta: {type(e).__name__}", 502)
        return jsonify({"instruments": rows})

    @app.delete("/api/accounts/<name>")
    @auth
    def remove_account(name):
        if not owned(name):
            return err("no such bot", 404)
        if str((request.get_json(silent=True) or {}).get("confirm", "")) != name:
            return err("type the account name to confirm")
        if status_of(name) != "stopped":
            return err("stop the bot first (this cancels its orders), then remove the account", 409)
        try:
            sec().delete(name)
        except Exception as e:
            return err(f"could not remove the secret: {type(e).__name__}", 502)
        users = load_users()
        users[g.name]["bots"] = [x for x in users[g.name].get("bots", []) if x != name]
        save_users(users)
        setup_cache.pop(name, None)
        log.warning("user %s: removed account %s", g.name, name)
        return jsonify({"ok": True})

    def need_of(other, d0, key, secret):
        """(lots held, projected_need dict) for one bot, from its settings d0 (lower-case rows). Raises if not set up."""
        osym = str(d0.get("symbol") or "").upper()
        oprice, oc = price(osym), contract(osym)
        if not (osym and oprice and oc and float(d0.get("step") or 0) > 0):
            raise ValueError("not set up yet")
        try:
            v = delta_view(key, secret, osym)
            held, entry = v["lots"], v["entry"]
        except Exception:
            led = read_ledger(other)
            held = ledger_numbers(led)["held_lots"] if led else 0
            entry = 0.0
        try:
            anchor = float((read_ledger(other) or {}).get("anchor") or 0) or None       # the bot's own buy grid
        except (TypeError, ValueError):
            anchor = None
        return held, projected_need(held, entry, oprice, float(d0.get("step")), int(float(d0.get("max_position") or 0)),
                                    float(d0.get("floor_price") or 0), float(d0.get("leverage") or 1), oc, anchor=anchor)

    # ---- profit per day (all of this login's bots, or one bot)
    @app.get("/api/daily")
    @auth
    def daily_all():
        days = min(max(int(request.args.get("days", "14") or 14), 1), 90)
        return jsonify(daily_list(g.user.get("bots", []), days))

    @app.get("/api/bots/<name>/daily")
    @auth
    def daily_one(name):
        if not owned(name):
            return err("no such bot", 404)
        days = min(max(int(request.args.get("days", "14") or 14), 1), 90)
        return jsonify(daily_list([name], days))

    # ---- money on each Delta account (and whether it covers the bots running on it)
    def money_rows(only_running: bool) -> list:
        groups: Dict[str, list] = {}
        for n in g.user.get("bots", []):
            try:
                d0 = {k.lower(): v for k, v in sec().get(n).items()}
            except Exception:
                continue
            if d0.get("api_key") and d0.get("api_secret"):
                groups.setdefault(str(d0["api_key"]), []).append((n, d0))
        rows = []
        for key, members in groups.items():
            secret = str(members[0][1].get("api_secret", ""))
            row = {"account": members[0][0], "bots": [n for n, _ in members], "need": 0.0, "balance": None,
                   "available": None, "asset": None, "short": False, "shortfall": 0.0}
            running = [(n, d0) for n, d0 in members if status_of(n) != "stopped"]
            if only_running and not running:
                continue
            try:
                av = account_view(key, secret)
                row.update({"balance": av["balance"], "available": av["available"], "asset": av.get("asset"), "equity": av.get("equity"),
                            "wallet_total": av.get("wallet_total", av["balance"])})
            except Exception:
                row["error"] = "Could not read the balance from Delta."
            for n, d0 in running:
                try:
                    row["need"] = round(row["need"] + need_of(n, d0, key, secret)[1]["keep"], 2)
                except Exception:
                    row["partial"] = True
            if row["balance"] is not None and row["need"] > row["balance"]:
                row["short"], row["shortfall"] = True, round(row["need"] - row["balance"], 2)
            rows.append(row)
        return rows

    @app.get("/api/accounts/money")
    @auth
    def accounts_money():
        hit = money_cache.get(g.name)
        if hit and time.time() - hit[0] < 120:
            return jsonify(hit[1])
        out = {"accounts": money_rows(True)}
        money_cache[g.name] = (time.time(), out)
        return jsonify(out)

    # ---- the Home screen: what Delta itself shows (balance, open profit and loss, positions, orders), per bot and in total
    @app.get("/api/home")
    @auth
    def home_data():
        hit = home_cache.get(g.name)
        if hit and time.time() - hit[0] < 20:
            return jsonify(hit[1])
        bots: Dict[str, dict] = {}
        for n in g.user.get("bots", []):
            try:
                d0 = {k.lower(): v for k, v in sec().get(n).items()}
            except Exception:
                bots[n] = {"error": "Could not read this bot's settings."}
                continue
            sym = str(d0.get("symbol") or "").upper()
            if not (sym and d0.get("api_key") and d0.get("api_secret")):
                continue
            try:
                v = delta_view(str(d0["api_key"]), str(d0["api_secret"]), sym)
                bots[n] = {"lots": v["lots"], "entry": v["entry"], "upl": v.get("upl"),
                           "orders": len(v["buys"]) + len(v["sells"])}
            except Exception:
                bots[n] = {"error": "Could not read Delta."}
        accounts = money_rows(False)
        upls = [b["upl"] for b in bots.values() if b.get("upl") is not None]
        out = {"accounts": accounts, "bots": bots, "low": [a for a in accounts if a["short"]],
               "totals": {"balance": round(sum(a["balance"] for a in accounts if a["balance"] is not None), 2),
                          "equity": (round(sum(a["equity"] for a in accounts), 2)          # Delta's own figure when it gives one
                                     if accounts and all(a.get("equity") is not None for a in accounts) else
                                     round(sum(a.get("wallet_total", a["balance"]) for a in accounts if a["balance"] is not None) + (sum(upls) if upls else 0.0), 2)),
                          "equity_from": "delta" if accounts and all(a.get("equity") is not None for a in accounts) else "estimate",
                          "upl": round(sum(upls), 2) if upls else None,
                          "positions": sum(1 for b in bots.values() if b.get("lots")),
                          "orders": sum(b.get("orders", 0) for b in bots.values())}}
        home_cache[g.name] = (time.time(), out)
        return jsonify(out)

    # ---- check the bot's cycle count against Delta's own fills, from the moment the server started counting
    @app.get("/api/bots/<name>/check")
    @auth
    def check_count(name):
        if not owned(name):
            return err("no such bot", 404)
        try:
            low = {k.lower(): v for k, v in sec().get(name).items()}
        except Exception as e:
            return err(f"cannot read settings: {type(e).__name__}", 502)
        sym = str(low.get("symbol") or "").upper()
        led = read_ledger(name)
        try:
            base = json.load(open(os.path.join(API_DIR, "daily.json"))).get("_since", {}).get(name)
        except (OSError, ValueError):
            base = None
        if not (sym and led and low.get("api_key") and low.get("api_secret")):
            return err("nothing to check yet: the bot has no record", 400)
        if not base:
            record_daily(name, ledger_numbers(led)["net"], ledger_numbers(led)["cycles_done"])
            return jsonify({"ok": None, "text": "Counting against Delta starts now. Check again after the bot has traded."})
        counted = ledger_numbers(led)["cycles_done"] - int(base["cycles"])
        try:
            f = fills_view(str(low["api_key"]), str(low["api_secret"]), sym, float(base["ts"]))
        except Exception:
            return err("Could not read the fills from Delta. Try again in a minute.", 502)
        since = time.strftime("%d %b %H:%M", time.gmtime(float(base["ts"]) + 19800))
        ok = f["sells"] == counted
        text = (f"Since {since}, the bot counted {counted} cycle{'s' if counted != 1 else ''} and Delta shows "
                f"{f['sells']} lot{'s' if f['sells'] != 1 else ''} sold. " +
                ("They match." if ok else "They differ. Manual trades on this instrument also show up here; "
                                          "otherwise tell me and I will look into it."))
        return jsonify({"ok": ok, "text": text, "counted": counted, "delta_sells": f["sells"], "delta_buys": f["buys"], "since": base["ts"]})

    # ---- strategy planner: money on the account, what the other bots on it may still need
    @app.get("/api/bots/<name>/plan")
    @auth
    def plan_context(name):
        if not owned(name):
            return err("no such bot", 404)
        try:
            low = {k.lower(): v for k, v in sec().get(name).items()}
        except Exception as e:
            return err(f"cannot read settings: {type(e).__name__}", 502)
        sym = str(low.get("symbol") or "").upper()
        asked = request.args.get("symbol", "").upper()        # planning another instrument on this account
        if asked and SYM_RE.match(asked):
            sym = asked
        new_bot = request.args.get("new") == "1"              # then this bot itself is one of the "others" on the account
        key, secret = str(low.get("api_key") or ""), str(low.get("api_secret") or "")
        try:
            lev = float(low.get("leverage") or 0)
        except (TypeError, ValueError):
            lev = 0.0
        if lev <= 0:                                           # not set on this bot: use what the user's other bots on this account run
            for o in g.user.get("bots", []):
                try:
                    od = {k.lower(): v for k, v in sec().get(o).items()}
                    if od.get("api_key") == low.get("api_key") and float(od.get("leverage") or 0) > lev:
                        lev = float(od["leverage"])
                except Exception:
                    pass
        lev = lev if lev > 0 else 1.0
        out = {"name": name, "symbol": sym, "price": price(sym) if sym else None,
               "contract_value": contract(sym) if sym else None, "leverage": lev,
               "running": status_of(name) != "stopped", "account": None, "others": [], "others_total": 0.0}
        if key and secret:
            try:
                out["account"] = account_view(key, secret)
            except Exception as e:
                out["account"] = {"error": "Could not read the account balance from Delta (" + str(getattr(e, "code", e))[:60] + ")."}
        for other in g.user.get("bots", []):               # the user's other bots on the very same Delta account
            if other == name and not new_bot:
                continue
            try:
                d0 = {k.lower(): v for k, v in sec().get(other).items()}
            except Exception:
                continue
            if str(d0.get("api_key", "")) != key or not key:
                continue
            osym = str(d0.get("symbol") or "").upper()
            row = {"name": other, "symbol": osym, "running": status_of(other) != "stopped", "need": None}
            try:
                held, need = need_of(other, d0, key, secret)
                row.update({"held": held, "max_position": int(float(d0.get("max_position") or 0)), "need": need["keep"],
                            "lowest": need["lowest"]})
                out["others_total"] = round(out["others_total"] + need["keep"], 2)
            except Exception:
                row["note"] = "not set up yet, or Delta could not be read"
            out["others"].append(row)
        return jsonify(out)

    @app.get("/api/plan/range")
    @auth
    def plan_range_cycles():
        """How many cycles the plan's whole range (Top down to Bottom, fixed levels) completed on past prices."""
        sym = request.args.get("symbol", "").upper()
        if not SYM_RE.match(sym):
            return err("bad symbol")
        try:
            top, bottom = float(request.args.get("top", "0")), float(request.args.get("bottom", "0"))
            step, days = float(request.args.get("step", "0")), float(request.args.get("days", "365"))
            counter = float(request.args["counter"]) if request.args.get("counter") not in (None, "") else None
        except ValueError:
            return err("top, bottom, step, counter and days must be numbers")
        if counter is not None and not (counter > 0):
            return err("counter step must be above 0")
        if not (step > 0) or not (top > 0) or not (0 < bottom <= top) or not (0 < days <= 366):
            return err("top, bottom and step must be above 0, bottom not above top, days up to 366")
        if level_count(top, bottom, step) > MAX_LEVELS:
            return err(f"that is more than {MAX_LEVELS} levels: use a bigger step")
        try:
            cs = get_candles(candle_fetcher, sym, DEFAULT_CANDLE, days)
        except Exception as e:
            return err(f"could not get candles: {type(e).__name__}", 502)
        if not cs:
            return err("no candles for that symbol", 404)
        sim = range_cycles(cs, top, bottom, step, counter)
        return jsonify({"symbol": sym, "days": days, "counter": sim["counter"], "res": DEFAULT_CANDLE, "cycles": sim["cycles"], "cycle_vol": round(sim["cycle_vol"], 4),
                        "max_lots": sim["max_lots"], "peak_cost": round(sim["peak_cost"], 4), "held_end": sim["held_end"],
                        "held_cost": round(sim["held_cost"], 4), "levels": sim["levels"],
                        "history_days": round(history_days(cs, RES_SECONDS[DEFAULT_CANDLE]), 2)})


    # ---- Outlook: what happened before (counts over past candles, never a forecast)
    _outlook_cache: Dict[tuple, tuple] = {}

    def _qnum(name, lo=None):
        v = request.args.get(name)
        if v in (None, ""):
            return None
        x = float(v)
        if lo is not None and not (x > lo):
            raise ValueError(name)
        return x

    @app.get("/api/outlook")
    @auth
    def outlook_view():
        sym = request.args.get("symbol", "").upper()
        if not SYM_RE.match(sym):
            return err("bad symbol")
        try:
            top, bottom, step, counter = _qnum("top", 0), _qnum("bottom", 0), _qnum("step", 0), _qnum("counter", 0)
            leverage, balance = _qnum("leverage", 0) or 1.0, _qnum("balance")
            lots = max(1, int(float(request.args.get("lots") or 1)))
        except ValueError:
            return err("top, bottom, step, counter, leverage and lots must be numbers above 0")
        key = (sym, top, bottom, step, counter, leverage, balance, lots, int(time.time() // 600))
        hit = _outlook_cache.get(key)
        if hit:
            return jsonify(hit[0])
        try:
            days_c = get_candles(candle_fetcher, sym, "1d", 1100)
        except Exception as e:
            return err(f"could not get candles: {type(e).__name__}", 502)
        if not days_c or len(days_c) < 40:
            return err("not enough history for that symbol (about 40 days are needed)", 404)
        try:
            hrs = get_candles(candle_fetcher, sym, "1h", 90)
        except Exception:
            hrs = []
        try:
            px_now = price(sym)
        except Exception:
            px_now = None
        try:
            cv = contract(sym)
        except Exception:
            cv = None
        import events as events_mod
        out = outlook_mod.build(days_c, hrs, px_now or days_c[-1][4], top, bottom, step, counter, cv, lots, leverage, balance,
                                events_mod.load_events(API_DIR), today_ist())
        out["symbol"] = sym
        try:                                              # one line a day per instrument, scored once 30 days have passed
            ent = outlook_mod.log_entry(out, sym, today_ist(), int(time.time()))
            if ent:
                lp = os.path.join(API_DIR, "outlook_log.json")
                try:
                    lg = json.load(open(lp))
                except (OSError, ValueError):
                    lg = []
                if not any(x["symbol"] == sym and x["date"] == ent["date"] for x in lg):
                    lg = (lg + [ent])[-2000:]
                    json.dump(lg, open(lp + ".tmp", "w"))
                    os.replace(lp + ".tmp", lp)
        except Exception:
            pass
        if len(_outlook_cache) > 60:
            _outlook_cache.clear()
        _outlook_cache[key] = (out,)
        return jsonify(out)

    @app.get("/api/outlook/log")
    @auth
    def outlook_log():
        """How the odds the app showed turned out once their 30 days were over."""
        try:
            lg = json.load(open(os.path.join(API_DIR, "outlook_log.json")))
        except (OSError, ValueError):
            lg = []
        cands = {}
        for sym in {x["symbol"] for x in lg}:
            try:
                cands[sym] = get_candles(candle_fetcher, sym, "1d", 200)
            except Exception:
                pass
        res = outlook_mod.score_log(lg, cands, 30, int(time.time()))
        res["since"] = min((x["date"] for x in lg), default=None)
        return jsonify(res)

    @app.get("/api/bots/<name>/reality")
    @auth
    def outlook_reality(name):
        """What the bot really did on the days the server recorded, against the same grid replayed on past candles."""
        if not owned(name):
            return err("no such bot", 404)
        try:
            low = {k.lower(): v for k, v in sec().get(name).items()}
            sym = str(low.get("symbol") or "").upper()
            step = float(low.get("step"))
            counter = float(low.get("counter_step") or step)
            floor = float(low.get("floor_price") or 0) or None
            lots = max(1, int(float(low.get("order_size") or 1)))
        except Exception:
            return err("this bot has no step set yet", 404)
        today = today_ist()
        rows = [r for r in daily_list([name], 60)["days"] if r["date"] < today]
        if len(rows) < 2:
            return jsonify({"ok": False, "reason": "needs at least 2 finished days of the bot's own records"})
        rows = rows[:30]
        first = min(r["date"] for r in rows)
        start = int(datetime.datetime.strptime(first, "%Y-%m-%d").replace(tzinfo=IST).timestamp())
        end = int(datetime.datetime.strptime(today, "%Y-%m-%d").replace(tzinfo=IST).timestamp())
        try:
            cs = [c for c in get_candles(candle_fetcher, sym, "3m", (time.time() - start) / 86400 + 1) if start <= c[0] < end]
            cv = contract(sym)
        except Exception as e:
            return err(f"could not get candles: {type(e).__name__}", 502)
        if not cs or not cv:
            return err("no candles for that symbol", 404)
        hi = cs[0][1]
        lo = max(min(c[3] for c in cs), floor or 0) if floor else min(c[3] for c in cs)
        if level_count(hi, lo, step) > MAX_LEVELS:
            return err("the step is too small to replay")
        sim = range_cycles(cs, hi, lo, step, counter)
        from formulas import cycles_net
        est = cycles_net(sim["cycles"], sim["cycle_vol"], step, cv, lots, counter)
        real_c, real_p = sum(r["cycles"] for r in rows), sum(r["profit"] for r in rows)
        return jsonify({"ok": True, "symbol": sym, "days": len(rows), "from": first,
                        "real": {"cycles": real_c, "profit": round(real_p, 2)},
                        "replay": {"cycles": sim["cycles"], "profit": round(est, 2)},
                        "note": "The replay starts a fresh grid at the first price of the period with no lots above it; a bot with older lots can differ."})

    # ---- a new bot on an account the user already has (same keys, another instrument)
    @app.post("/api/accounts/clone")
    @auth
    def clone_account():
        b = request.get_json(silent=True) or {}
        src, label, sym = str(b.get("from", "")), str(b.get("label", "")).strip(), str(b.get("symbol", "")).strip().upper()
        if not owned(src):
            return err("choose one of your accounts to reuse", 404)
        if not LABEL_RE.match(label):
            return err("give the new bot a short name: letters and digits only")
        if not SYM_RE.match(sym):
            return err("choose an instrument")
        if len(g.user.get("bots", [])) >= MAX_BOTS:
            return err(f"at most {MAX_BOTS} accounts per login")
        name = f"{g.name}-{label}"
        if name in g.user.get("bots", []):
            return err("you already have an account with that name")
        try:
            d = {k.lower(): v for k, v in sec().get(src).items()}
        except Exception as e:
            return err(f"cannot read the account: {type(e).__name__}", 502)
        key, secret = str(d.get("api_key", "")), str(d.get("api_secret", ""))
        for mine in g.user.get("bots", []):                  # two bots on one account may not trade the same instrument
            try:
                d0 = {k.lower(): v for k, v in sec().get(mine).items()}
            except Exception:
                continue
            if str(d0.get("api_key", "")) == key and str(d0.get("symbol", "")).upper() == sym:
                return err(f"{mine} already trades {sym} on this account. Two bots must not trade the same instrument on one account.")
        if not symbol_ok(sym):
            return err("Delta has no instrument with that symbol")
        try:
            sec().create_bot(name, sec().account_of(src), {"Symbol": sym})
        except Exception as e:
            return err(f"could not save the account: {type(e).__name__}", 502)
        users = load_users()
        users[g.name].setdefault("bots", []).append(name)
        save_users(users)
        setup_cache.pop(name, None)
        log.warning("user %s: new bot %s on the keys of %s for %s", g.name, name, src, sym)
        return jsonify({"ok": True, "name": name, "setup_needed": missing_setup(name)}), 201

    # ---- one-time order ladder: orders placed once on Delta, nothing automatic afterwards (see onetime.py)
    busy_bots = _Busy()
    ot = onetime if onetime is not None else RealOneTime()

    def ot_context(name, body=None):
        """The keys (and default instrument, leverage, order limit) of the chosen bot, or an error response.
        The instrument and leverage can be overridden: any Delta instrument on that account may be used."""
        if not owned(name):
            return None, err("no such bot", 404)
        body = body if isinstance(body, dict) else {}
        try:
            low = {k.lower(): v for k, v in sec().get(name).items()}
        except Exception as e:
            return None, err(f"cannot read settings: {type(e).__name__}", 502)
        sym, key, secret = str(low.get("symbol") or "").upper(), str(low.get("api_key") or ""), str(low.get("api_secret") or "")
        if not (key and secret):
            return None, err("This bot has no keys yet. Finish its setup first.", 400)
        want = str(body.get("symbol") or "").strip().upper()
        if want and want != sym:
            if not re.match(r"^[A-Z0-9_.-]{2,30}$", want) or not symbol_ok(want):
                return None, err(f"Delta has no instrument called {want}.", 400)
            sym = want
            low = {**low, "leverage": body.get("leverage") or 0}    # a different instrument: its own leverage (blank = 1x)
        if not sym:
            return None, err("Choose an instrument.", 400)
        try:
            lev = float(body.get("leverage") or low.get("leverage") or 0)
        except (TypeError, ValueError):
            lev = 0.0
        try:
            cap = int(float(low.get("max_open_orders") or 90))
        except (TypeError, ValueError):
            cap = 90
        return {"name": name, "symbol": sym, "key": key, "secret": secret, "leverage": lev if lev > 0 else 1.0, "cap": cap}, None

    def ot_blocker(key, sym):
        """A bot (anyone's) that is running on this very account and instrument: orders placed here would clash with it."""
        for u in load_users().values():
            for b in u.get("bots", []):
                try:
                    d0 = {k.lower(): v for k, v in sec().get(b).items()}
                except Exception:
                    continue
                if str(d0.get("api_key", "")) == key and str(d0.get("symbol", "")).upper() == sym and status_of(b) != "stopped":
                    return b if b in g.user.get("bots", []) else "another bot"
        return None

    def ot_plan(ctx, b=None):
        b = b if b is not None else (request.get_json(silent=True) or {})
        try:
            buy, sell = parse_side(b.get("buy"), "buy"), parse_side(b.get("sell"), "sell")
            raw = str(b.get("round", "")).strip()
            rounding = _num(raw, "Round to") if raw else 0.0
            if rounding < 0:
                raise ValueError("Round to must not be negative")
        except ValueError as e:
            return None, err(str(e))
        try:
            st = ot.state(ctx["key"], ctx["secret"], ctx["symbol"])
        except Exception as e:
            return None, err("Could not read this instrument from Delta (" + str(getattr(e, "code", e))[:60] + ").", 502)
        free = None
        try:
            free = float(account_view(ctx["key"], ctx["secret"])["available"])
        except Exception:
            pass
        plan = build_plan(buy, sell, rounding, price=st["price"], tick=st["tick"], contract=st["contract"], leverage=ctx["leverage"],
                          position=st["position"] or 0, open_sell_lots=st["open_sell_lots"], open_orders=st["open_orders"],
                          free_margin=free, cap=ctx["cap"], entry=st.get("entry"))
        if st["position"] is None and sell:
            plan["errors"].append("Could not read your position from Delta, so the sells cannot be checked.")
        blocker = ot_blocker(ctx["key"], ctx["symbol"])
        if blocker:
            plan["errors"].insert(0, (f"Bot {blocker} is running" if blocker != "another bot" else "A bot is running") +
                                   " on this account and instrument. Stop it first: its restart would cancel these orders and its lots would clash with them.")
        plan["ok"] = not plan["errors"]
        plan.update({"symbol": ctx["symbol"], "price": st["price"], "position": st["position"], "contract": st["contract"]})
        return (plan, st), None

    @app.get("/api/onetime/<name>")
    @auth
    def onetime_state(name):
        ctx, e = ot_context(name, {"symbol": request.args.get("symbol"), "leverage": request.args.get("leverage")})
        if e:
            return e
        try:
            st = ot.state(ctx["key"], ctx["secret"], ctx["symbol"])
        except Exception as ex_:
            return err("Could not read this instrument from Delta (" + str(getattr(ex_, "code", ex_))[:60] + ").", 502)
        free = None
        try:
            free = float(account_view(ctx["key"], ctx["secret"])["available"])
        except Exception:
            pass
        return jsonify({"name": name, "symbol": ctx["symbol"], "price": st["price"], "tick": st["tick"], "position": st["position"],
                        "open_sell_lots": st["open_sell_lots"], "mine": st["mine"], "free_margin": free, "leverage": ctx["leverage"],
                        "cap": ctx["cap"], "entry": st.get("entry"), "round": DEFAULT_ROUND, "blocked": bool(ot_blocker(ctx["key"], ctx["symbol"]))})

    @app.post("/api/onetime/<name>/preview")
    @auth
    def onetime_preview(name):
        b = request.get_json(silent=True) or {}
        ctx, e = ot_context(name, b)
        if e:
            return e
        res, e = ot_plan(ctx, b)
        return e if e else jsonify(res[0])

    @app.post("/api/onetime/<name>/place")
    @auth
    def onetime_place(name):
        b = request.get_json(silent=True) or {}
        ctx, e = ot_context(name, b)
        if e:
            return e
        if b.get("confirm") is not True:
            return err("Confirm first: the orders are placed only after you confirm the preview.")
        res, e = ot_plan(ctx, b)                                  # counted again on fresh numbers: the price may have moved
        if e:
            return e
        plan = res[0]
        if not plan["ok"]:
            return jsonify({"error": plan["errors"][0], "plan": plan}), 400
        out = ot.place(ctx["key"], ctx["secret"], ctx["symbol"], plan["buys"], plan["sells"], batch_id())
        home_cache.pop(g.name, None)
        money_cache.pop(g.name, None)
        log.warning("user %s: one-time ladder on %s (%s): %s buys, %s sells -> %s placed, %s refused", g.name, name, ctx["symbol"],
                    len(plan["buys"]), len(plan["sells"]), out["placed"], len(out["failed"]))
        return jsonify({**out, "wanted": plan["orders"]})

    @app.post("/api/onetime/<name>/cancel")
    @auth
    def onetime_cancel(name):
        ctx, e = ot_context(name, request.get_json(silent=True) or {})
        if e:
            return e
        try:
            out = ot.cancel(ctx["key"], ctx["secret"], ctx["symbol"])
        except Exception as ex_:
            return err("Could not cancel on Delta (" + str(getattr(ex_, "code", ex_))[:60] + ").", 502)
        home_cache.pop(g.name, None)
        log.warning("user %s: cancelled one-time orders on %s -> %s", g.name, name, out)
        return jsonify(out)

    # ---- public-candle analysis
    @app.get("/api/moves")
    @auth
    def moves():
        sym = request.args.get("symbol", "").upper()
        if not SYM_RE.match(sym):
            return err("bad symbol")
        try:
            size = float(request.args.get("size", "1"))
            days = float(request.args.get("days", "7"))
            bottom = float(request.args["bottom"]) if request.args.get("bottom") not in (None, "") else None
            levels = int(float(request.args["levels"])) if request.args.get("levels") not in (None, "") else None
            counter = float(request.args["counter"]) if request.args.get("counter") not in (None, "") else None
        except ValueError:
            return err("size, days, bottom, levels and counter must be numbers")
        if counter is not None and not (counter > 0):
            return err("counter step must be above 0")
        if not (size > 0) or not (0 < days <= 366):
            return err("size must be above 0 and days between 0 and 366")
        if (bottom is not None and not (bottom > 0)) or (levels is not None and not (1 <= levels <= 100000)):
            return err("bottom must be above 0 and levels 1 or more")
        res = request.args.get("candle", DEFAULT_CANDLE)
        if res not in CANDLE_SIZES:
            return err("candle must be one of " + ", ".join(CANDLE_SIZES))
        from_start = request.args.get("start") in ("1", "true")
        try:
            cs = get_candles(candle_fetcher, sym, res, days)
        except Exception as e:
            return err(f"could not get candles: {type(e).__name__}", 502)
        if not cs:
            return err("no candles for that symbol", 404)
        try:
            rep = moves_report(cs, size, bottom, levels, from_start, counter)
        except ValueError as e:
            return err(str(e))
        rep.update({"symbol": sym, "size": size, "days": days, "res": res,
                    "history_days": round(history_days(cs, RES_SECONDS[res]), 2)})
        return jsonify(rep)

    return app


# ------------------------------------------------------------------ command line (users)
def _cli(argv: List[str]):
    if len(argv) < 2:
        print(__doc__)
        return 1
    cmd, users = argv[1], load_users()
    if cmd == "invite":
        days = float(argv[argv.index("--days") + 1]) if "--days" in argv else INVITE_DAYS
        code, exp = new_invite("cli", days)
        print("Invite code (works once, shown only now):", code)
        print("Expires:", datetime.datetime.fromtimestamp(exp, IST).strftime("%d %b %Y %H:%M IST"))
        return 0
    if cmd == "listusers":
        for k, v in sorted(users.items()):
            print(f"{k}{' (admin)' if v.get('admin') else ''}: {', '.join(v.get('bots', [])) or '(no bots)'}")
        return 0
    if len(argv) < 3 or not USER_RE.match(argv[2].lower()):
        print("give a user name: letters, digits, _ . - (2 to 30 characters)")
        return 1
    name = argv[2].lower()
    def bots_from(s):
        lst = [x.strip() for x in s.split(",") if x.strip()]
        for x in lst:
            if not NAME_RE.match(x):
                raise SystemExit(f"bad secret name: {x}")
        return lst
    def ask_pw():
        p1 = getpass.getpass(f"New password ({MIN_PW}+ characters): ")
        if len(p1) < MIN_PW:
            raise SystemExit("password too short")
        if p1 != getpass.getpass("Again: "):
            raise SystemExit("passwords do not match")
        return p1
    if cmd == "adduser":
        if name in users:
            raise SystemExit("user exists; use passwd or setbots")
        bots = []
        if "--bots" in argv:
            bots = bots_from(argv[argv.index("--bots") + 1])
        users[name] = {"pw": hash_pw(ask_pw()), "bots": bots, "tv": 0}
    elif cmd == "setbots":
        if name not in users:
            raise SystemExit("no such user")
        users[name]["bots"] = bots_from(argv[3])
    elif cmd == "passwd":
        if name not in users:
            raise SystemExit("no such user")
        users[name]["pw"] = hash_pw(ask_pw())
        users[name]["tv"] = users[name].get("tv", 0) + 1       # signs out every phone
    elif cmd == "setadmin":
        if name not in users:
            raise SystemExit("no such user")
        users[name]["admin"] = True
    elif cmd == "deluser":
        users.pop(name, None)
    else:
        print(__doc__)
        return 1
    save_users(users)
    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(_cli(sys.argv))
else:
    app = create_app() if os.environ.get("MARLEY_API_NO_APP") != "1" else None
    if app is not None:
        def _recorder():
            while True:
                try:
                    record_all()
                except Exception:
                    log.exception("daily record failed")
                time.sleep(300)
        threading.Thread(target=_recorder, daemon=True).start()
