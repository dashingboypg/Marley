"""
Historical candles from Delta Exchange India (public endpoint, no keys needed).

    GET {base}/v2/history/candles?symbol=SOXLBUSD&resolution=5m&start=<epoch s>&end=<epoch s>

Delta returns at most 2000 candles per request, so long ranges are fetched in aligned chunks.
Finished chunks are cached on disk, so repeating or extending a backtest only downloads new data.
Timestamps are aligned to the candle size (start rounds up, end rounds down), as Delta does.
"""
import json, os, time
from typing import Callable, List, Optional, Tuple

PROD = "https://api.india.delta.exchange"
RES_SECONDS = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800,
               "1h": 3600, "2h": 7200, "4h": 14400, "6h": 21600, "1d": 86400}
CHUNK = 1500                      # candles per request (Delta's limit is 2000)
Candle = Tuple[int, float, float, float, float]


class CandleError(Exception):
    pass


def _http_get(url: str, params: dict) -> dict:
    import requests
    for attempt in range(4):
        r = requests.get(url, params=params, timeout=20)
        if r.status_code == 429:
            time.sleep(int(r.headers.get("X-RATE-LIMIT-RESET", 1000)) / 1000 + 0.2)
            continue
        try:
            return r.json()
        except ValueError:
            raise CandleError(f"http_{r.status_code}")
    raise CandleError("rate_limited")


def fetch_candles(symbol: str, resolution: str, start: int, end: int, *,
                  base: str = PROD, cache_dir: Optional[str] = "state/candles",
                  get: Callable[[str, dict], dict] = _http_get,
                  progress: Optional[Callable[[int, int], None]] = None,
                  now: Optional[int] = None) -> List[Candle]:
    if resolution not in RES_SECONDS:
        raise CandleError(f"unsupported resolution {resolution}; use one of {list(RES_SECONDS)}")
    secs = RES_SECONDS[resolution]
    now = now or int(time.time())
    end = min(end, now)
    start = -(-start // secs) * secs                    # ceil
    end = (end // secs) * secs                          # floor
    if end <= start:
        raise CandleError("empty time range")
    span = secs * CHUNK
    first, last = start // span, end // span
    total, out, done = last - first + 1, {}, 0
    for idx in range(first, last + 1):
        c0, c1 = idx * span, idx * span + span - secs   # chunk window (inclusive)
        cache = None
        if cache_dir:
            os.makedirs(cache_dir, exist_ok=True)
            cache = os.path.join(cache_dir, f"{symbol}_{resolution}_{idx}.json")
        rows = None
        if cache and os.path.exists(cache):
            rows = json.load(open(cache))
        else:
            j = get(f"{base}/v2/history/candles",
                    {"symbol": symbol, "resolution": resolution, "start": c0, "end": c1})
            if not j.get("success", True) and "result" not in j:
                raise CandleError(str(j.get("error", "candle request failed")))
            rows = [[int(c["time"]), float(c["open"]), float(c["high"]), float(c["low"]),
                     float(c["close"])] for c in j.get("result", [])]
            if cache and c1 + 2 * secs < now:           # only cache finished chunks
                json.dump(rows, open(cache, "w"))
        for r in rows:
            if start <= r[0] <= end:
                out[r[0]] = tuple(r)
        done += 1
        if progress:
            progress(done, total)
    candles = [out[k] for k in sorted(out)]
    if not candles:
        raise CandleError(f"no candles returned for {symbol} {resolution} (check the symbol)")
    return candles


def coverage(candles: List[Candle], resolution: str) -> dict:
    """How complete is the data? Missing candles usually mean no trades or an outage."""
    secs = RES_SECONDS[resolution]
    span = (candles[-1][0] - candles[0][0]) // secs + 1
    return {"candles": len(candles), "expected": span,
            "missing": max(0, span - len(candles)),
            "from": candles[0][0], "to": candles[-1][0]}
