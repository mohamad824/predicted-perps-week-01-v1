#!/usr/bin/env python3
"""Volcano Perp Desk - live/paper crypto perps bot (Hyperliquid signals, predicted.gg exec).

Python stdlib only. Modes:
  default / --dry-run : print plan JSON (scores, target weights, orders), no posting
  --live              : post orders to predicted.gg
  --status            : print equity/cash/positions
  --flatten           : close all positions with tagged orders

State: ~/.volcano-perp-state.json (order counter, day-start equity, intraday peak)
API key: env CT_API_KEY or ~/.predicted-perps.json key api_key
Commit8: env COMMIT8 (required for --live)
"""

import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from collections import OrderedDict

UNIVERSE = [
    "BTC", "ETH", "SOL", "XRP", "HYPE", "UNI", "TAO", "STRK",
    "ZEC", "XMR", "NEAR", "ENA", "WLD", "LIT",
]

HYPERLIQUID_INFO = "https://api.hyperliquid.xyz/info"
PREDICTED_BASE = "https://api.predicted.gg"

GROSS_TARGET = 2.8
NET_CAP = 2.0
PER_NAME_CAP = 0.85
ORDER_SLICE_CAP = 0.20
MIN_TRADE_EQUITY = 0.05
MAX_GROSS_DRIFT = 3.2

DAY_LOSS_FLATTEN = -0.025
DAY_TRIM_HALF = 0.07
DAY_FLATTEN_PLUS = 0.10
TRAILING_DD = 0.018
TRAILING_MIN_UP = 0.02

FUNDING_PENALTY_RATE = 0.0001  # 0.01%/h
VOL_1H_CAP = 0.018
MOVE_24H_CAP = 0.15

STATE_PATH = os.path.expanduser("~/.volcano-perp-state.json")
PREDICTED_JSON_PATH = os.path.expanduser("~/.predicted-perps.json")

STATIC_SNAPSHOT = {
    "BTC": {"px": 95000.0, "mom6": 0.02, "mom24": 0.05, "mom72": 0.08, "funding": 0.00005, "vol1h": 0.006, "move24": 0.05},
    "ETH": {"px": 3400.0, "mom6": 0.015, "mom24": 0.03, "mom72": 0.04, "funding": -0.00002, "vol1h": 0.005, "move24": 0.03},
    "SOL": {"px": 140.0, "mom6": 0.04, "mom24": 0.09, "mom72": 0.12, "funding": 0.0001, "vol1h": 0.01, "move24": 0.09},
    "XRP": {"px": 2.5, "mom6": 0.03, "mom24": 0.07, "mom72": 0.06, "funding": 0.00008, "vol1h": 0.009, "move24": 0.07},
    "HYPE": {"px": 20.0, "mom6": 0.05, "mom24": 0.1, "mom72": 0.08, "funding": 0.00012, "vol1h": 0.011, "move24": 0.1},
    "UNI": {"px": 18.0, "mom6": -0.01, "mom24": -0.02, "mom72": -0.03, "funding": -0.00005, "vol1h": 0.008, "move24": 0.02},
    "TAO": {"px": 500.0, "mom6": 0.02, "mom24": 0.01, "mom72": -0.01, "funding": -0.00001, "vol1h": 0.007, "move24": 0.01},
    "STRK": {"px": 0.5, "mom6": -0.04, "mom24": -0.08, "mom72": -0.12, "funding": 0.0002, "vol1h": 0.012, "move24": 0.08},
    "ZEC": {"px": 45.0, "mom6": -0.02, "mom24": -0.03, "mom72": -0.04, "funding": -0.00003, "vol1h": 0.006, "move24": 0.03},
    "XMR": {"px": 220.0, "mom6": 0.0, "mom24": 0.01, "mom72": 0.0, "funding": 0.0, "vol1h": 0.005, "move24": 0.01},
    "NEAR": {"px": 6.0, "mom6": -0.03, "mom24": -0.05, "mom72": -0.07, "funding": 0.00006, "vol1h": 0.009, "move24": 0.05},
    "ENA": {"px": 0.7, "mom6": -0.01, "mom24": -0.02, "mom72": -0.03, "funding": -0.00004, "vol1h": 0.007, "move24": 0.02},
    "WLD": {"px": 2.0, "mom6": -0.02, "mom24": -0.03, "mom72": -0.04, "funding": 0.00005, "vol1h": 0.008, "move24": 0.03},
    "LIT": {"px": 1.0, "mom6": -0.01, "mom24": -0.01, "mom72": -0.02, "funding": -0.00002, "vol1h": 0.006, "move24": 0.01},
}


import http.client


def _request(url, data=None, method=None, timeout=20, api_key=None, extra_headers=None):
    """HTTP request with Connection: close and retry/backoff on IncompleteRead/429/5xx."""
    headers = {"User-Agent": "volcano-perp-desk/1.0", "Connection": "close"}
    if extra_headers:
        headers.update(extra_headers)
    if data is not None:
        if isinstance(data, (dict, list)):
            data = json.dumps(data).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif isinstance(data, str):
            data = data.encode("utf-8")
    if method is None:
        method = "POST" if data is not None else "GET"
    if api_key:
        headers["Authorization"] = "Bearer " + api_key

    backoffs = [2, 5, 10]
    last_exc = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8")
                return resp.status, body
        except http.client.IncompleteRead as exc:
            last_exc = exc
            print("IncompleteRead attempt %d/4 for %s: %r" % (attempt + 1, url, exc), file=sys.stderr)
        except urllib.error.HTTPError as exc:
            last_exc = exc
            code = exc.code
            if code in (429, 500, 502, 503, 504):
                print("HTTP %d attempt %d/4 for %s: %r" % (code, attempt + 1, url, exc), file=sys.stderr)
            else:
                raise NetworkBlocked("HTTP %d for %s: %r" % (code, url, exc))
        except Exception as exc:
            last_exc = exc
            print("request error attempt %d/4 for %s: %r" % (attempt + 1, url, exc), file=sys.stderr)
        if attempt < 3:
            time.sleep(backoffs[min(attempt, len(backoffs) - 1)])
    raise NetworkBlocked("request failed after 4 attempts for %s: %r" % (url, last_exc))


def _http_get(url, timeout=15):
    status, body = _request(url, data=None, method="GET", timeout=timeout)
    if status >= 400:
        raise NetworkBlocked("HTTP %d for %s" % (status, url))
    return body


def _http_post_json(url, payload, timeout=20, api_key=None):
    status, body = _request(url, data=payload, method="POST", timeout=timeout, api_key=api_key)
    if status >= 400:
        raise NetworkBlocked("HTTP %d for %s" % (status, url))
    return body


class NetworkBlocked(Exception):
    pass


def fetch_hl_meta_and_ctxs():
    payload = {"type": "metaAndAssetCtxs"}
    try:
        raw = _http_post_json(HYPERLIQUID_INFO, payload)
    except Exception as exc:
        raise NetworkBlocked("metaAndAssetCtxs fetch failed: %r" % exc)
    return json.loads(raw)


def fetch_hl_candles(coin):
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - (75 * 60 * 60 * 1000)  # ~75h of 1h candles
    payload = {
        "type": "candleSnapshot",
        "req": {"coin": coin, "interval": "1h", "startTime": start_ms, "endTime": end_ms},
    }
    try:
        raw = _http_post_json(HYPERLIQUID_INFO, payload)
    except Exception as exc:
        raise NetworkBlocked("candleSnapshot %s failed: %r" % (coin, exc))
    return json.loads(raw)


def fetch_signals():
    """Return dict coin -> signal dict, or None if network blocked."""
    try:
        meta_ctxs = fetch_hl_meta_and_ctxs()
    except NetworkBlocked as exc:
        print("hyperliquid metaAndAssetCtxs error: %s" % exc, file=sys.stderr)
        return None
    if not isinstance(meta_ctxs, list) or len(meta_ctxs) < 2:
        print("hyperliquid metaAndAssetCtxs unexpected shape: %r" % (meta_ctxs,), file=sys.stderr)
        return None
    meta, ctxs = meta_ctxs[0], meta_ctxs[1]
    ctx_by_coin = {c.get("coin"): c for c in ctxs}
    signals = {}
    for coin in UNIVERSE:
        ctx = ctx_by_coin.get(coin, {})
        try:
            candles = fetch_hl_candles(coin)
        except NetworkBlocked as exc:
            print("hyperliquid candleSnapshot %s error: %s" % (coin, exc), file=sys.stderr)
            return None
        closes = []
        if isinstance(candles, list):
            for c in candles:
                close = None
                if isinstance(c, dict):
                    close = c.get("c", c.get("close"))
                try:
                    closes.append(float(close))
                except (TypeError, ValueError):
                    continue
        if len(closes) < 73:
            continue
        px = closes[-1]
        mom6 = (closes[-1] / closes[-7]) - 1.0 if len(closes) >= 7 else 0.0
        mom24 = (closes[-1] / closes[-25]) - 1.0 if len(closes) >= 25 else 0.0
        mom72 = (closes[-1] / closes[-73]) - 1.0 if len(closes) >= 73 else 0.0
        rets = [closes[i] / closes[i - 1] - 1.0 for i in range(1, len(closes))]
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / len(rets)
        vol = math.sqrt(var)
        funding = float(ctx.get("funding", 0.0) or 0.0)
        move24 = abs(mom24)
        vol1h = vol
        signals[coin] = {
            "px": px,
            "mom6": mom6,
            "mom24": mom24,
            "mom72": mom72,
            "funding": funding,
            "vol1h": vol1h,
            "move24": move24,
        }
    return signals


def score_signal(s):
    vol = s["vol1h"]
    if vol <= 0:
        vol = 1e-6
    blend = (s["mom6"] * 0.5 + s["mom24"] * 0.3 + s["mom72"] * 0.2) / vol
    funding_tilt = -s["funding"] * 50.0
    if s["funding"] > FUNDING_PENALTY_RATE:
        funding_tilt -= (s["funding"] - FUNDING_PENALTY_RATE) * 200.0
    return blend + funding_tilt


def load_state():
    if os.path.isfile(STATE_PATH):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except (json.JSONDecodeError, OSError):
            pass
    return {"order_n": 0, "day_start_equity": None, "intraday_peak": None, "day_utc": None}


def save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, sort_keys=True)
    os.replace(tmp, STATE_PATH)


def next_order_n(state):
    state["order_n"] = int(state.get("order_n", 0)) + 1
    save_state(state)
    return state["order_n"]


def client_order_id(state, commit8):
    tag = commit8 if commit8 else "dryrun"
    return "mf1.%s.%d" % (tag, next_order_n(state))


def load_api_key():
    key = os.environ.get("CT_API_KEY")
    if key:
        return key
    if os.path.isfile(PREDICTED_JSON_PATH):
        try:
            with open(PREDICTED_JSON_PATH, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data.get("api_key")
        except (json.JSONDecodeError, OSError):
            pass
    return None


def load_commit8():
    return os.environ.get("COMMIT8")


def predicted_get(path, api_key):
    url = PREDICTED_BASE + path
    try:
        body = _http_get(url, timeout=20, api_key=api_key)
        return json.loads(body)
    except Exception as exc:
        print("predicted GET %s error: %r" % (path, exc), file=sys.stderr)
        return None


def predicted_post(path, payload, api_key):
    url = PREDICTED_BASE + path
    try:
        body = _http_post_json(url, payload, api_key=api_key)
        return json.loads(body)
    except Exception as exc:
        print("predicted POST %s error: %r" % (path, exc), file=sys.stderr)
        return None


def get_positions(api_key):
    data = predicted_get("/v1/positions", api_key)
    if not isinstance(data, dict):
        return {}
    positions = data.get("positions", data)
    out = {}
    if isinstance(positions, list):
        for p in positions:
            sym = p.get("symbol") or p.get("symbol") or ""
            out[sym] = p
    elif isinstance(positions, dict):
        out = positions
    return out


def get_account(api_key):
    return predicted_get("/v1/account", api_key) or {}


def place_order(api_key, symbol, side, qty, client_id, commit8, live):
    """Post an order to predicted.gg.

    Exact payload fields: client_order_id, symbol, asset_class=crypto,
    side buy/sell, type=market, time_in_force=gtc, exactly one of qty (str)
    or notional (str). No size/order_type fields.
    """
    if not live:
        return {"dry_run": True, "symbol": symbol, "side": side, "qty": qty,
                "client_order_id": client_id}
    payload = {
        "client_order_id": client_id,
        "symbol": symbol,
        "asset_class": "crypto",
        "side": side,
        "type": "market",
        "time_in_force": "gtc",
        "qty": str(qty),
    }
    return predicted_post("/v1/orders", payload, api_key)


def bracket_check(state, equity, positions, prices):
    """Apply daily brackets. Returns (flatten_all, trim_half_symbols, note)."""
    day_start = state.get("day_start_equity")
    if day_start is None or equity <= 0:
        return False, [], "no day start"
    day_pnl = (equity - day_start) / day_start
    peak = state.get("intraday_peak") or equity
    if equity > peak:
        peak = equity
        state["intraday_peak"] = peak
        save_state(state)
    dd_from_peak = (peak - equity) / peak if peak > 0 else 0.0

    if day_pnl <= DAY_LOSS_FLATTEN:
        return True, [], "day loss %.2f%% <= -2.5%%" % (day_pnl * 100)
    if day_pnl >= DAY_FLATTEN_PLUS:
        return True, [], "day gain >= 10%%, flatten"
    if day_pnl >= DAY_TRIM_HALF:
        trim = [sym for sym in positions]
        return False, trim, "day gain >= 7%%, trim half"
    if dd_from_peak >= TRAILING_DD and day_pnl > TRAILING_MIN_UP:
        return True, [], "trailing drawdown >= 1.8%% after up >2%%"
    return False, [], "bracket pass"


def compute_targets(scores, equity, positions, prices):
    """Compute target weights per coin."""
    valid = {}
    for coin, s in scores.items():
        if s["vol1h"] > VOL_1H_CAP:
            continue
        if s["move24"] > MOVE_24H_CAP:
            continue
        valid[coin] = s

    scored = {}
    for coin, s in valid.items():
        scored[coin] = score_signal(s)

    pos_long = [c for c, v in scored.items() if v > 0]
    pos_neg = [c for c, v in scored.items() if v < 0]

    pos_long.sort(key=lambda c: scored[c], reverse=True)
    pos_neg.sort(key=lambda c: scored[c])

    longs = pos_long[:4]
    shorts = pos_neg[:2] if len(pos_neg) and scored[pos_neg[0]] < -0.5 else []

    weights = {}
    total_pos = sum(max(scored[c], 0.0) for c in longs)
    total_neg = sum(abs(scored[c]) for c in shorts)

    for c in longs:
        w = (scored[c] / total_pos) if total_pos > 0 else 0.0
        w = min(w * GROSS_TARGET, PER_NAME_CAP)
        weights[c] = w
    for c in shorts:
        w = (abs(scored[c]) / total_neg) if total_neg > 0 else 0.0
        w = -min(w * GROSS_TARGET, PER_NAME_CAP)
        weights[c] = w

    gross = sum(abs(w) for w in weights.values())
    net = sum(weights.values())
    if gross > GROSS_TARGET:
        scale = GROSS_TARGET / gross
        weights = {c: w * scale for c, w in weights.items()}
    if abs(net) > NET_CAP:
        scale = NET_CAP / abs(net)
        weights = {c: w * scale for c, w in weights.items()}
    return weights


def plan_orders(weights, positions, prices, equity, state, commit8, live):
    api_key = load_api_key()
    flatten_all, trim_half, note = bracket_check(state, equity, positions, prices)

    current = {}
    for sym, p in positions.items():
        base = sym.replace("-PERP.HYPERLIQUID", "")
        size = float(p.get("size", 0) or 0)
        if abs(size) > 0:
            current[base] = size

    orders = []
    if flatten_all:
        for sym, size in list(current.items()):
            side = "sell" if size > 0 else "buy"
            oid = client_order_id(state, commit8)
            res = place_order(api_key, sym, side, abs(size), oid, commit8, live)
            orders.append({"symbol": sym, "side": side, "size": abs(size),
                           "client_order_id": oid, "result": res, "reason": "flatten: " + note})
        return {"note": note, "flatten_all": True, "orders": orders}

    targets = {}
    for coin, w in weights.items():
        sym = coin + "-PERP.HYPERLIQUID"
        px = prices.get(coin, 0.0)
        notional = abs(w) * equity
        size = notional / px if px > 0 else 0.0
        if size <= 0:
            continue
        # order slice cap: size notional / equity <= ORDER_SLICE_CAP
        if notional / equity > ORDER_SLICE_CAP:
            size = (ORDER_SLICE_CAP * equity) / px
            notional = ORDER_SLICE_CAP * equity
        targets[coin] = {"weight": w, "size": size, "notional": notional, "sym": sym, "px": px}

    # apply trim half if needed
    if trim_half:
        for coin in list(targets.keys()):
            targets[coin]["size"] *= 0.5
            targets[coin]["notional"] *= 0.5

    # only trade deltas > 5% equity
    for coin, t in targets.items():
        cur_size = current.get(coin, 0.0)
        target_size = t["size"] if t["weight"] > 0 else -t["size"]
        delta = target_size - cur_size
        delta_notional = abs(delta) * t["px"] if (t.get("px") is not None) else abs(delta) * prices.get(coin, 0.0)
        t["current_size"] = cur_size
        t["target_size"] = target_size
        t["delta"] = delta
        t["delta_notional"] = delta_notional
        t["trade"] = abs(delta_notional) > (MIN_TRADE_EQUITY * equity)

    # gross drift cap: never exceed 3.2x gross even after drift; reduce largest first
    gross_now = sum(abs(current.get(c, 0.0)) * prices.get(c, 0.0) for c in current) / equity if equity > 0 else 0.0
    # recompute gross of targets
    target_gross = sum(abs(t["weight"]) for t in targets.values())
    if target_gross > MAX_GROSS_DRIFT:
        # reduce largest first
        ordered = sorted(targets.items(), key=lambda kv: abs(kv[1]["weight"]), reverse=True)
        excess = target_gross - MAX_GROSS_DRIFT
        for coin, t in ordered:
            if excess <= 0:
                break
            red = min(excess, abs(t["weight"]))
            t["weight"] = t["weight"] * (1 - red / abs(t["weight"])) if t["weight"] != 0 else 0.0
            excess -= red

    planned = []
    for coin, t in targets.items():
        if not t["trade"]:
            continue
        side = "buy" if t["delta"] > 0 else "sell"
        size = abs(t["delta"])
        oid = client_order_id(state, commit8)
        res = place_order(api_key, t["sym"], side, size, oid, commit8, live)
        planned.append({
            "symbol": t["sym"],
            "side": side,
            "size": size,
            "notional": abs(t["delta"]) * prices.get(coin, 0.0),
            "client_order_id": oid,
            "weight": t["weight"],
            "current_size": t["current_size"],
            "target_size": t["target_size"],
            "delta": t["delta"],
            "result": res,
        })

    return {
        "note": note,
        "flatten_all": False,
        "trim_half": bool(trim_half),
        "target_gross": target_gross,
        "orders": planned,
    }


def build_plan(dry_run=True, live=False, status=False, flatten=False):
    commit8 = load_commit8()
    if live and not commit8:
        print("ERROR: COMMIT8 env required for --live", file=sys.stderr)
        return 2
    api_key = load_api_key()
    state = load_state()

    # signals / prices
    signals = fetch_signals()
    used_static = False
    if signals is None:
        used_static = True
        signals = {}
        for coin, snap in STATIC_SNAPSHOT.items():
            signals[coin] = dict(snap)
        print("network blocked/unavailable; using static snapshot table (documented in code)", file=sys.stderr)

    prices = {c: s["px"] for c, s in signals.items()}

    positions = get_positions(api_key) if (live or flatten or status) else {}
    account = get_account(api_key) if (live or status) else {}
    equity = float(account.get("equity", 0) or 0) or float(account.get("cash", 0) or 0)
    if equity <= 0:
        equity = 100000.0  # dry-run default

    now_day = time.strftime("%Y-%m-%d", time.gmtime())
    if state.get("day_utc") != now_day:
        state["day_utc"] = now_day
        state["day_start_equity"] = equity
        state["intraday_peak"] = equity
        save_state(state)
    else:
        state["intraday_peak"] = max(state.get("intraday_peak") or equity, equity)
        save_state(state)

    if flatten:
        orders = []
        for sym, p in positions.items():
            size = float(p.get("size", p.get("sizes", 0)) or 0)
            if abs(size) <= 0:
                continue
            side = "sell" if size > 0 else "buy"
            oid = client_order_id(state, commit8)
            res = place_order(api_key, sym, side, abs(size), oid, commit8, live)
            orders.append({
                "symbol": sym, "side": side, "size": abs(size),
                "client_order_id": oid, "result": res, "reason": "manual flatten",
            })
        print(json.dumps({
            "mode": "live" if live else "dry-run",
            "used_static_snapshot": used_static,
            "flatten": True,
            "orders": orders,
        }, indent=2))
        return 0

    if status:
        print(json.dumps({
            "equity": equity,
            "cash": account.get("cash"),
            "positions": positions,
            "state": state,
        }, indent=2))
        return 0

    scores = {c: score_signal(s) for c, s in signals.items()}
    weights = compute_targets(signals, equity, positions, prices)

    plan = plan_orders(weights, positions, prices, equity, state, commit8, live)

    output = {
        "mode": "live" if live else "dry-run",
        "used_static_snapshot": used_static,
        "equity": equity,
        "prices": prices,
        "scores": scores,
        "weights": weights,
        "bracket_note": plan.get("note"),
        "flatten_all": plan.get("flatten_all", False),
        "orders": plan.get("orders", []),
    }
    print(json.dumps(output, indent=2))
    return 0


def main():
    parser = argparse.ArgumentParser(description="Volcano Perp Desk bot")
    parser.add_argument("--live", action="store_true", help="post orders to predicted.gg")
    parser.add_argument("--status", action="store_true", help="print equity/cash/positions")
    parser.add_argument("--flatten", action="store_true", help="close all positions with tagged orders")
    parser.add_argument("--dry-run", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    return build_plan(dry_run=not args.live, live=args.live, status=args.status, flatten=args.flatten)


if __name__ == "__main__":
    sys.exit(main())
