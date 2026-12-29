"""
Delta Exchange (India) adapter for Superbot.

Implements the exchange interface used by superbot_core.Engine:
place, market_buy, cancel, open_orders, order_status, poll_fills.

Fills are derived from order state (size - unfilled_size, average_fill_price), so only the
documented /v2/orders and /v2/orders/history endpoints are needed. Test on the demo account
(TESTNET) first: order-history query params and client_order_id limits are unverified.
"""
from __future__ import annotations
import hashlib, hmac, json, time
from typing import Dict, List, Optional
from urllib.parse import urlencode

from superbot_core import Fill, Order

PROD = "https://api.india.delta.exchange"
TESTNET = "https://cdn-ind.testnet.deltaex.org"
MAX_CID_LEN = 36          # conservative; confirm on testnet


class DeltaError(Exception):
    def __init__(self, code, ctx=None):
        super().__init__(f"{code} {ctx or ''}")
        self.code, self.ctx = str(code), ctx


def sign(secret: str, method: str, ts: str, path: str, query: str, payload: str) -> str:
    msg = method + ts + path + query + payload
    return hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()


class DeltaClient:
    def __init__(self, api_key, api_secret, base_url=TESTNET, session=None, timeout=(3, 10)):
        import requests
        self.key, self.secret, self.base = api_key, api_secret, base_url
        self.session, self.timeout = session or requests.Session(), timeout

    def request(self, method, path, params=None, body=None):
        for _ in range(3):
            ts = str(int(time.time()))                       # valid for 5 seconds only
            query = "?" + urlencode(params, safe=",") if params else ""
            payload = json.dumps(body, separators=(",", ":")) if body is not None else ""
            headers = {"api-key": self.key, "timestamp": ts, "User-Agent": "superbot-python",
                       "signature": sign(self.secret, method, ts, path, query, payload),
                       "Content-Type": "application/json", "Accept": "application/json"}
            r = self.session.request(method, self.base + path + query,
                                     data=payload or None, headers=headers, timeout=self.timeout)
            if r.status_code == 429:                         # rejected, safe to retry
                time.sleep(int(r.headers.get("X-RATE-LIMIT-RESET", 1000)) / 1000 + 0.1)
                continue
            try:
                j = r.json()
            except ValueError:
                raise DeltaError(f"http_{r.status_code}")
            if not j.get("success"):
                err = j.get("error") or {}
                raise DeltaError(err.get("code", "unknown") if isinstance(err, dict) else err, err)
            return j
        raise DeltaError("rate_limited")


def enc(cid: str) -> str:      # keep ids to a conservative charset
    return cid.replace(".", "-p-").replace("~", "-g-")


def dec(cid: str) -> str:
    return cid.replace("-p-", ".").replace("-g-", "~")


class DeltaExchange:
    def __init__(self, client: DeltaClient, symbol: str, prefix: str = "sb-",
                 reduce_only_sells: Optional[bool] = None):
        self.c, self.symbol, self.prefix = client, symbol, prefix
        p = client.request("GET", f"/v2/products/{symbol}")["result"]
        self.product_id = p["id"]
        self.tick = float(p["tick_size"])
        self.contract_value = float(p.get("contract_value") or 1)
        self.contract_type = p.get("contract_type", "")
        # spot has no positions, so reduce-only does not apply there
        self.reduce_only = (self.contract_type != "spot") if reduce_only_sells is None else reduce_only_sells
        self.known: Dict[str, dict] = {}      # cid -> {side,size,filled,avg,state}
        self._open: Dict[str, Order] = {}
        self._fills: List[Fill] = []
        self._last = 0.0
        self.min_refresh = 0.5            # seconds; avoids repeat calls within one tick
        self._hist_ts = 0.0

    # ---- order-state tracking
    def _ours(self, o) -> Optional[str]:
        raw = o.get("client_order_id")
        if not raw:
            return None
        cid = dec(raw)
        return cid if cid.startswith(self.prefix) else None

    def _update(self, cid: str, o: dict):
        k = self.known.setdefault(cid, {"side": "B" if o["side"] == "buy" else "S",
                                        "size": int(o["size"]), "filled": 0, "avg": 0.0,
                                        "state": "open"})
        filled = int(o["size"]) - int(o.get("unfilled_size", o["size"]))
        avg = float(o.get("average_fill_price") or 0)
        if filled > k["filled"]:
            d = filled - k["filled"]
            price = (avg * filled - k["avg"] * k["filled"]) / d      # price of the new slice
            self._fills.append(Fill(f"{cid}:{filled}", cid, k["side"], round(price, 8), d))
            k["filled"], k["avg"] = filled, avg
        st = o.get("state")
        if st == "closed":
            k["state"] = "filled"
        elif st == "cancelled":
            k["state"] = "cancelled"
        else:
            k["state"] = "open"

    def refresh(self):
        res = self.c.request("GET", "/v2/orders", {"product_ids": self.product_id,
                                                   "states": "open,pending", "page_size": 100})
        self._open, seen = {}, set()
        for o in res["result"]:
            cid = self._ours(o)
            if not cid:
                continue
            seen.add(cid)
            self._update(cid, o)
            self._open[cid] = Order(cid, self.known[cid]["side"], float(o["limit_price"]),
                                    int(o["unfilled_size"]))
        if any(k["state"] == "open" and c not in seen for c, k in self.known.items()):
            self._scan_history()                                      # settle orders that left the book
        self._last = time.time()

    def _history(self, pages: int = 1):
        """Newest-first order history. Delta caps page_size at 50 and paginates by cursor."""
        after = None
        for _ in range(pages):
            params = {"product_ids": self.product_id, "page_size": 50}
            if after:
                params["after"] = after
            res = self.c.request("GET", "/v2/orders/history", params)
            yield from res["result"]
            after = (res.get("meta") or {}).get("after")
            if not after:
                break

    def _scan_history(self, pages: int = 6):
        """Read our orders from history, including ones we have never seen (filled while the bot was
        down). Stops early once every order we already know to be open has been settled."""
        waiting = {c for c, k in self.known.items() if k["state"] == "open"}
        for o in self._history(pages=pages):
            cid = self._ours(o)
            if cid:
                self._update(cid, o)
                waiting.discard(cid)
                if self.known and not waiting and pages <= 6:
                    break                  # all settled; stop paging (older pages cost rate limit)
        self._hist_ts = time.time()

    def _fresh(self):
        if time.time() - self._last > self.min_refresh:
            self.refresh()

    # ---- exchange interface used by Engine
    def place(self, cid, side, price, qty):
        body = {"product_id": self.product_id, "size": int(qty),
                "side": "buy" if side == "B" else "sell", "order_type": "limit_order",
                "limit_price": f"{price:.8f}".rstrip("0").rstrip("."), "time_in_force": "gtc",
                "post_only": False, "reduce_only": bool(self.reduce_only and side == "S"),
                "client_order_id": enc(cid)}
        if len(body["client_order_id"]) > MAX_CID_LEN:
            raise DeltaError("client_order_id_too_long", body["client_order_id"])
        try:
            o = self.c.request("POST", "/v2/orders", body=body)["result"]
        except DeltaError as e:
            if "client_order_id" in e.code or "duplicate" in e.code:
                return "DUPLICATE"
            raise
        self._update(cid, o)
        self._last = 0
        return "OK"

    def market_buy(self, cid, qty):
        body = {"product_id": self.product_id, "size": int(qty), "side": "buy",
                "order_type": "market_order", "client_order_id": enc(cid)}
        try:
            o = self.c.request("POST", "/v2/orders", body=body)["result"]
        except DeltaError as e:
            if "client_order_id" in e.code or "duplicate" in e.code:
                return "DUPLICATE"
            raise
        self._update(cid, o)
        self._last = 0
        return "OK"

    def cancel(self, cid):
        try:
            self.c.request("DELETE", "/v2/orders",
                           body={"client_order_id": enc(cid), "product_id": self.product_id})
        except DeltaError:
            pass                       # already filled/cancelled: refresh below settles the truth
        self._last = 0
        self.refresh()

    def open_orders(self):
        self._fresh()
        return dict(self._open)

    def order_status(self, cid):
        self._fresh()
        if cid not in self.known and time.time() - self._hist_ts > 20:
            self._scan_history(10)     # after a restart we may not know it yet (looks back ~500 orders)
        return self.known.get(cid, {}).get("state")

    def poll_fills(self):
        self._fresh()
        out, self._fills = self._fills, []
        return out

    # ---- market data and manual-purchase scan
    def price(self) -> float:
        t = self.c.request("GET", f"/v2/tickers/{self.symbol}")["result"]
        q = t.get("quotes") or {}
        try:
            return (float(q["best_bid"]) + float(q["best_ask"])) / 2
        except (KeyError, TypeError, ValueError):
            return float(t.get("mark_price") or t["close"])

    def position(self):
        """(lots, average entry price) of your current LONG position in this product, read from Delta.
        Returns (0, 0.0) when flat and None when the position could not be read."""
        try:
            res = self.c.request("GET", "/v2/positions", {"product_id": self.product_id})["result"]
        except Exception:
            return None
        if isinstance(res, list):
            res = next((r for r in res if int(r.get("product_id", self.product_id)) == self.product_id), None)
            if res is None:
                return (0, 0.0)
        try:
            size = int(float(res.get("size") or 0))
            entry = float(res.get("entry_price") or 0)
        except (TypeError, ValueError):
            return None
        return (size, entry) if size > 0 else (0, 0.0)

    @staticmethod
    def _us(v) -> int:
        """Timestamp in microseconds from an int, a numeric string or an ISO string (Delta mixes them)."""
        if not v:
            return 0
        try:
            return int(v)
        except (TypeError, ValueError):
            pass
        try:
            return int(float(v))
        except (TypeError, ValueError):
            pass
        from datetime import datetime, timezone
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return int(d.timestamp() * 1_000_000)

    def manual_buys(self, since_us: int) -> List[dict]:
        """Closed buy orders NOT placed by Superbot, newer than since_us (microseconds)."""
        out = []
        for o in self._history(pages=2):
            if o.get("side") != "buy" or o.get("state") != "closed" or self._ours(o):
                continue
            ts = self._us(o.get("updated_at") or o.get("created_at"))
            filled = int(o["size"]) - int(o.get("unfilled_size", 0))
            if ts > since_us and filled > 0:
                out.append({"id": str(o["id"]), "qty": filled,
                            "price": float(o["average_fill_price"]), "ts": ts})
        return sorted(out, key=lambda x: x["ts"])
