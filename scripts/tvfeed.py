"""1-minute bars from TradingView's chart websocket (anonymous). Trimmed from SET Short Sales/site/scripts/tvfeed.py."""
import json
import re
import time
import uuid


def _frame(func, params):
    m = json.dumps({"m": func, "p": params}, separators=(",", ":"))
    return f"~m~{len(m)}~m~{m}"


def tv_minutes(symbol, n, timeout=20, minutes=1):
    """[(bar start, unix seconds; close)], oldest first."""
    from websockets.sync.client import connect
    with connect("wss://data.tradingview.com/socket.io/websocket?type=chart",
                 additional_headers={"Origin": "https://www.tradingview.com"}, open_timeout=20, max_size=None) as ws:
        cs = "cs_" + uuid.uuid4().hex[:12]
        ws.send(_frame("set_auth_token", ["unauthorized_user_token"]))
        ws.send(_frame("chart_create_session", [cs, ""]))
        ws.send(_frame("resolve_symbol", [cs, "sym1", "=" + json.dumps({"symbol": symbol})]))
        ws.send(_frame("create_series", [cs, "s1", "s1", "sym1", str(minutes), n]))
        got, deadline = {}, time.time() + timeout
        while time.time() < deadline:
            for msg in re.split(r"~m~\d+~m~", ws.recv(timeout=timeout))[1:]:
                if msg.startswith("~h~"):
                    ws.send(f"~m~{len(msg)}~m~{msg}")
                    continue
                j = json.loads(msg)
                m, p = j.get("m"), j.get("p") or [None]
                if p[0] != cs:
                    continue
                if m == "timescale_update":
                    got.update({b["v"][0]: b["v"][4] for b in p[1].get("s1", {}).get("s", [])})
                elif m == "series_completed":
                    return sorted(got.items())
                elif m in ("symbol_error", "series_error", "critical_error", "protocol_error"):
                    raise RuntimeError(f"{m} {p[1:]}")
    raise TimeoutError(symbol)
