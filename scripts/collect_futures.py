"""TFEX front-month futures table for the "For Derivatives Paper" section -> paper/futures.json

  Contract, last trading day, tick value   TFEX website API (tick size x price quotation factor)
  Premium                                  TradingView 1-minute bars at 10:00 Bangkok, Mon-Fri
                                           (user, 2026-12-24; was 00:00): front-month
                                           contract - spot. GF10: contract - Gold Traders Association
                                           96.5% bar MID price (buy + sell) / 2 in
                                           force at that time (user, 2026-12-24).
  IM / MM / FM                             the futures block of Yuanta's SSF-Calculation workbook
                                           (margins.json, extracted when the hub is published); the
                                           page lets the user load a newer workbook over it.

10:00 is read back from history, so the job gives the same answer whenever it runs later:
prices, gold announcements and the front month are all the ones of 10:00, never of the moment it runs. The free
TFEX feed is 15 minutes delayed, so 10:00 is only used from 10:16. Days without TFEX trading (weekend,
holiday) keep the latest day that had it. A thin contract that last traded before 10:00 is compared with spot AT THAT MINUTE; mixing times would show spot's move as premium.
EUR/THB and JPY/THB spot are crosses of USD/THB: FX_IDC:JPYTHB runs ~1% off the market.

    python collect_futures.py [--force]     exit 0 = written or already current, 1 = failed
"""
import json
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from roll import HOLIDAYS_JS, front_order, roll_day
from seen import remember

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "paper" / "futures.json"
ICT = timezone(timedelta(hours=7))
AT, FEED_DELAY = 10, timedelta(minutes=16)      # hour of the premium; TFEX quotes arrive 15 min late
MONTH = dict(zip("FGHJKMNQUVXZ", range(1, 13)))

# root, workbook row, decimals of the premium, spot (function of the spot reader at one time)
PRODUCTS = [
    ("GO", "Gold Online", 2, lambda s: s("OANDA:XAUUSD")),
    ("GF10", "10 Baht Gold", 2, lambda s: s("GTA")),
    ("SVF", "Silver Online", 2, lambda s: s("OANDA:XAGUSD")),
    ("USD", "USD", 2, lambda s: s("FX_IDC:USDTHB")),
    ("EURUSD", "EUR/USD", 4, lambda s: s("OANDA:EURUSD")),
    ("USDJPY", "USD/JPY", 3, lambda s: s("OANDA:USDJPY")),
    ("EUR", "EUR", 4, lambda s: s("FX_IDC:USDTHB") * s("OANDA:EURUSD")),
    ("JPY", "JPY", 4, lambda s: s("FX_IDC:USDTHB") / s("OANDA:USDJPY") * 100),   # TFEX quotes baht per 100 yen
    ("MGO", "Mini Gold Online", 2, lambda s: s("OANDA:XAUUSD")),
]
SPOTS = ["OANDA:XAUUSD", "OANDA:XAGUSD", "OANDA:EURUSD", "OANDA:USDJPY", "FX_IDC:USDTHB"]


def tfex_contracts():
    """({root: [{symbol, ltd, tick_value, im}, nearest first]}, exchange holidays) from the TFEX site (needs a real browser: Incapsula)."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(locale="th-TH")
            page.goto("https://www.tfex.co.th/th/home", wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_function("() => document.title.includes('TFEX')", timeout=60_000)
            rows = page.evaluate("""async roots => {
              const get = async u => { const r = await fetch(u); if (!r.ok) throw new Error(u + ' HTTP ' + r.status); return r.json(); };
              const raw = await get('/api/set/tfex/series/list'), all = Array.isArray(raw) ? raw : raw.series, out = [];
              for (const root of roots) out.push(...all.filter(x => x.instrumentId === root + '_FC')
                .sort((a, b) => a.lastTradingDate < b.lastTradingDate ? -1 : 1).slice(0, 6).map(x => [root, x.symbol]));
              return Promise.all(out.map(async ([root, s]) => {
                const d = await get('/api/set/tfex/series/' + s + '/info');
                return { root, symbol: s, ltd: d.lastTradingDate, tick: d.tickSize, factor: d.priceQuotationFactor, im: d.im };
              }));
            }""", [r for r, *_ in PRODUCTS])
            holidays = set(page.evaluate(HOLIDAYS_JS, datetime.now(ICT).year))
        finally:
            browser.close()
    out = {}
    for r in rows:
        r["tick_value"] = round(r.pop("tick") * r.pop("factor"), 4)
        out.setdefault(r["root"], []).append(r)
    return out, holidays


def tv_symbol(series):
    """GF10Z26 -> TFEX:GF10Z2026"""
    assert series[-3] in MONTH, series
    return f"TFEX:{series[:-2]}20{series[-2:]}"


def minute_bars(symbol, n=8000, minutes=1):
    from tvfeed import tv_minutes
    err = ""
    for attempt in range(3):
        try:
            got = tv_minutes(symbol, n, minutes=minutes)
            if got:
                return got
            err = "no bars"
        except Exception as e:
            err = repr(e)
        time.sleep(1 + attempt)
    print(f"  {symbol}: {err}")
    return []


def spot_bars(symbol):
    """1-minute bars (~a week), with 5-minute bars (~5 weeks) before them: EUR and JPY futures can go days
    without a trade. A 5-minute bar is stamped with its last minute, when its close was quoted."""
    fine = minute_bars(symbol)
    coarse = minute_bars(symbol, minutes=5)
    return [(t + 240, c) for t, c in coarse if not fine or t + 240 < fine[0][0]] + fine


def gta_mid():
    """([(announcement time, bar mid price)], the time from which that list is complete)."""
    try:
        return association(), 0
    except Exception as e:                      # the association's site refuses cloud servers
        print(f"  gold association site: {e} - using Finnomena's copy")
        return finnomena(datetime.now(ICT))


def finnomena(now):
    """Finnomena republishes the association's announcements (same prices and times, checked 2026-12-24): all of
    today's, but only the last one of each earlier day. createdAt is Bangkok time in spite of its Z."""
    def get(period):
        req = urllib.request.Request("https://www.finnomena.com/fn3/api/gold/trader/history/graph?sampling=0&period=" + period,
                                     headers={"User-Agent": "price-table/1.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)["data"]
    got = {}
    for x in get("1W") + get("1D"):
        buy, sell = float(x["barBuyPrice"]), float(x["barSellPrice"])
        if not 0 < sell - buy <= 1000:
            raise RuntimeError(f"gold price looks wrong: {x}")
        got[datetime.fromisoformat(x["createdAt"][:19]).replace(tzinfo=ICT).timestamp()] = (buy + sell) / 2
    return sorted(got.items()), now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def association():
    """[(announcement time, bar mid price)], oldest first. The newest day's announcements carry buy and
    sell; the hourly history of earlier days holds only the SELL price, so there mid = sell - half the
    newest buy/sell spread (200 baht in Dec 2026)."""
    def get(path):
        req = urllib.request.Request("https://www.goldtraders.or.th/api/GoldPrices/" + path, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    ts = lambda s: datetime.fromisoformat(s).replace(tzinfo=ICT).timestamp()
    day = sorted((ts(x["asTime"]), x["bL_BuyPrice"], x["bL_SellPrice"]) for x in get("Details?readjson=false"))
    if not day or not all(0 < sell - buy <= 1000 for _, buy, sell in day):
        raise RuntimeError(f"gold association announcements look wrong: {day}")
    half = (day[-1][2] - day[-1][1]) / 2
    start = datetime.fromtimestamp(day[0][0], ICT).replace(hour=0, minute=0, second=0).timestamp()
    hist = sorted((ts(x["hour"]), x["close"]) for x in get("ohlc?readjson=true")[-400:])
    return [(t, sell - half) for t, sell in hist if t < start] + [(t, (buy + sell) / 2) for t, buy, sell in day]


def before(bars, t):
    """Last (time, close) of a bar that started before t."""
    hit = None
    for b in bars:
        if b[0] >= t:
            break
        hit = b
    return hit


def margins():
    """(date of the margin workbook, {root: [IM, MM, FM]}) from margins.json."""
    d = json.loads((HERE / "margins.json").read_text(encoding="utf-8"))
    if set(d["rows"]) != {root for root, *_ in PRODUCTS}:
        raise RuntimeError(f"margins.json incomplete: {sorted(d['rows'])}")
    return d["date"], d["rows"]


def snapshot(now, gold):
    """The newest weekday 10:00 with TFEX trading in the two hours before it (gold: minutes with a trade)."""
    m = now.replace(hour=AT, minute=0, second=0, microsecond=0)
    for _ in range(12):
        if m.weekday() < 5 and m + FEED_DELAY <= now and any(m.timestamp() - 7200 <= t < m.timestamp() for t in gold):
            return m
        m -= timedelta(days=1)
    raise RuntimeError("no TFEX trading before 10:00 found in the last 12 days")


def published(day, symbol):
    """The premium already published for this very snapshot, if any."""
    old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    row = next((r for r in old.get("rows", []) if r["symbol"] == symbol), {}) if old.get("as_of") == day else {}
    return {k: row[k] for k in ("premium", "futures", "spot", "traded") if k in row}


def build(now):
    """The table of the newest 10:00 snapshot as of `now`."""
    with ThreadPoolExecutor(8) as ex:
        f_tfex, f_gta = ex.submit(tfex_contracts), ex.submit(gta_mid)
        f_spot = {s: ex.submit(spot_bars, s) for s in SPOTS}
        (contracts, holidays), (gta, gta_from) = f_tfex.result(), f_gta.result()
        known = remember("futures", {c["symbol"]: c for cs in contracts.values() for c in cs}, f"{now - timedelta(days=40):%Y-%m-%d}")
        m = snapshot(now, {b[0] for b in ex.submit(minute_bars, "TFEX:GO1!").result()})
        # the nearest contract on the snapshot's day that is not yet 2 trading days from its last (roll.py)
        front = {root: min((c for c in known.values() if c["root"] == root and roll_day(c["ltd"], holidays) > f"{m:%Y-%m-%d}"),
                           key=lambda c: front_order(root, c["symbol"], c["ltd"])) for root, *_ in PRODUCTS}
        f_fut = {c["symbol"]: ex.submit(minute_bars, tv_symbol(c["symbol"])) for c in front.values()}
        spot = {s: f.result() for s, f in f_spot.items()}
        fut = {s: f.result() for s, f in f_fut.items()}
    spot["GTA"] = gta
    mt = m.timestamp()

    (margin_date, marg), rows = margins(), []
    for root, _, dp, spot_of in PRODUCTS:
        c = front[root]
        row = {"root": root, "symbol": c["symbol"], "ltd": c["ltd"][:10], "tick_value": c["tick_value"], "dp": dp,
               "margin": marg[root], "tfex_im": c["im"], "premium": None}
        f = before(fut[c["symbol"]], mt)
        if f:
            def at(s, t=f[0]):
                if s == "GTA" and t < gta_from:
                    raise LookupError("that day's gold announcements are no longer available")
                b = before(spot[s], t + 60)          # the same minute, or the last quote before it
                if not b or (s != "GTA" and t - b[0] > 1800):
                    raise LookupError(f"no {s} quote near {datetime.fromtimestamp(t, ICT):%d %b %H:%M}")
                return b[1]
            try:
                sp = spot_of(at)
                row.update(premium=round(f[1] - sp, dp), futures=f[1], spot=round(sp, 5),
                           traded=datetime.fromtimestamp(f[0], ICT).strftime("%Y-%m-%d %H:%M"))
            except LookupError as e:
                kept = published(m.strftime("%Y-%m-%d"), c["symbol"])
                print(f"  {root}: {e}" + (" - keeping the published premium" if kept else ""))
                row.update(kept)
        rows.append(row)
        print(f"  {row['symbol']:<10} {row['ltd']} tick {row['tick_value']:>6} premium {row['premium']} "
              f"({row.get('futures')} - {row.get('spot')} at {row.get('traded')}) IM {marg[root][0]} / TFEX {c['im']}")

    missing = [r["root"] for r in rows if r["premium"] is None]
    if len(missing) > 3:
        raise RuntimeError(f"premiums missing for {missing} - keeping the previous file")
    return {"as_of": m.strftime("%Y-%m-%d"), "at": m.strftime("%H:%M"), "margin_file_date": margin_date,
            "rows": rows}


def main():
    now = datetime.now(ICT)
    old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    new = build(now)
    if {k: v for k, v in old.items() if k != "updated"} == new and "--force" not in sys.argv:
        print(f"already current: 10:00 on {new['as_of']}")
        return
    new["updated"] = now.strftime("%Y-%m-%d %H:%M")
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(new, indent=1), encoding="utf-8")
    tmp.replace(OUT)
    print(f"written: 10:00 on {new['as_of']}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except Exception as e:
        print(f"FAILED: {type(e).__name__}: {e}")
        sys.exit(1)
