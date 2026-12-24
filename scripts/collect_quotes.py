"""Daily quotation of TFEX currency and precious metal futures -> paper/quotes.json (two tables).

Every figure is TFEX's own (series/<symbol>/historical-trading) for the newest complete trading day: that
day's from the 20:00 run, or from the 20:35 / 21:30 ones if TFEX is late. Change follows the user's paper, not TFEX: CLOSE - previous SETTLEMENT,
and % of that settlement (TFEX itself reports settlement - settlement); '-' when nothing traded.
A run that starts late (PC off) gives the same table: the day's own figures, for the contracts of
that day (also one that has expired since), and never a day whose 20:00 has not come.
Checked against the paper of 4 Sep 2026: python collect_quotes.py --check
Exit 0 = written or already current, 1 = failed (previous file kept).
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from roll import HOLIDAYS_JS, front_order, roll_day
from seen import remember

OUT = Path(__file__).resolve().parent.parent / "paper" / "quotes.json"
ICT = timezone(timedelta(hours=7))
# TFEX product (GF50 = the 50-baht GF series), months shown (None = all listed), decimals
TABLES = [("Currency Futures", 12, [("USD", None, 2), ("EURUSD", 1, 4), ("USDJPY", 1, 2), ("EUR", 1, 2), ("JPY", 1, 2)]),
          ("Precious Metal Futures", 10, [("GF10", None, 2), ("GF50", None, 2), ("MGO", None, 2), ("SVF", None, 2)])]
MONTH = dict(zip("FGHJKMNQUVXZ", "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()))
# rows of the paper of 4 Sep 2026: open, high, low, close, settlement, change, % change, volume, open interest
PAPER = {
    "USDU26": (32.93, 32.93, 32.83, 32.89, 32.88, -0.05, -0.15, 27685, 190017),
    "USDV26": (32.82, 32.83, 32.76, 32.78, 32.86, -0.05, -0.15, 329, 2814),
    "USDX26": (32.69, 32.69, 32.69, 32.69, 32.82, -0.17, -0.52, 1, 913),
    "USDZ26": (32.65, 32.66, 32.55, 32.61, 32.61, -0.04, -0.12, 23703, 180933),        # paper prints -0.40, but -0.12%
    "EURUSDU26": (1.1634, 1.1656, 1.1630, 1.1640, 1.1640, 0.0015, 0.13, 175, 365),
    "USDJPYU26": (155.95, 156.32, 155.09, 156.32, 156.31, -0.02, -0.01, 2686, 3898),
    "EURU26": (38.23, 38.24, 38.23, 38.24, 38.26, 0.01, 0.03, 2, 15743),
    "JPYU26": (21.11, 21.17, 21.05, 21.05, 21.05, 0.05, 0.24, 191, 9540),
    "GF10V26": (69920, 70990, 69920, 70380, 70380, 590, 0.85, 1154, 2678),
    "GF10Z26": (70230, 71300, 70230, 70700, 70700, 620, 0.88, 816, 2143),
    "GF10G27": (70650, 71590, 70650, 70960, 70960, 320, 0.45, 107, 182),
    "GFV26": (None, None, None, None, 70010, None, None, None, None),
    "GFZ26": (None, None, None, None, 70130, None, None, None, 8),
    "GFG27": (None, None, None, None, 70240, None, None, None, None),
    "MGOU26": (4452.4, 4527, 4452.4, 4483.4, 4484.6, 39.1, 0.88, 20902, 19586),
    "MGOZ26": (4518.5, 4589.6, 4516.4, 4547, 4547.3, 40.6, 0.90, 5990, 9972),
    "SVFU26": (66.09, 67.73, 65.93, 66.95, 66.96, 0.99, 1.50, 1984, 7694),               # paper prints 39.9, but 1.50%
    "SVFZ26": (67.29, 68.94, 67.11, 68.25, 68.25, 1.18, 1.76, 730, 3515),                # paper prints 40.80, but 1.76%
}


def fetch(start, end, symbols=None):
    """(series list, {symbol: history rows, newest first}, exchange holidays)"""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(locale="th-TH")
            page.goto("https://www.tfex.co.th/th/home", wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_function("() => document.title.includes('TFEX')", timeout=60_000)
            series = page.evaluate("""async () => { const r = await fetch('/api/set/tfex/series/list');
                if (!r.ok) throw new Error('series list HTTP ' + r.status);
                const d = await r.json(); return Array.isArray(d) ? d : d.series; }""")
            if not symbols:
                series = known(series, start)
                symbols = [s["symbol"] for s in series]
            hist = page.evaluate("""async ([syms, a, b]) => Object.fromEntries(await Promise.all(syms.map(async s => {
                const r = await fetch(`/api/set/tfex/series/${s}/historical-trading?fromDate=${a}&toDate=${b}`);
                if (r.status === 404) return [s, []];
                if (!r.ok) throw new Error(s + ' HTTP ' + r.status);
                return [s, (await r.json()).data || []]; })))""", [symbols, f"{start:%d/%m/%Y}", f"{end:%d/%m/%Y}"])
            return series, hist, set(page.evaluate(HOLIDAYS_JS, end.year))
        finally:
            browser.close()


def known(series, start):
    """This page's contracts on TFEX now, plus those that expired since `start`."""
    roots = {root + "_FC" for _, _, products in TABLES for root, _, _ in products}
    listed = {s["symbol"]: {"symbol": s["symbol"], "instrumentId": s["instrumentId"], "ltd": s["lastTradingDate"]}
              for s in series if s["instrumentId"] in roots}
    return list(remember("quotes", listed, f"{start:%Y-%m-%d}").values())


def chosen(series, hist, as_of, holidays):
    """[(title, rows in the paper's layout, [(symbol, decimals)])], nearest month first:
    the contracts of day as_of, so without those listed after it, and without
    those 2 trading days or less from their last (roll.py)."""
    series = [s for s in series if roll_day(s["ltd"], holidays) > as_of and any(d["date"][:10] <= as_of for d in hist[s["symbol"]])]
    out = []
    for title, size, products in TABLES:
        group = []
        for root, months, dp in products:
            mine = sorted((s for s in series if s["instrumentId"] == root + "_FC"), key=lambda s: front_order(root, s["symbol"], s["ltd"]) if months else s["ltd"])
            if not mine:
                raise RuntimeError(f"TFEX lists no {root} contract")
            group += [(s["symbol"], dp) for s in mine[:months]]
        out.append((title, size, group))
    return out


def values(d, dp):
    """The paper's nine figures from one TFEX history row (None where the paper prints '-')."""
    if not d:
        return [None] * 9
    chg = pct = None
    if d["close"] is not None and d["settlementPrice"] is not None:
        prior = d["settlementPrice"] - (d["change"] or 0)              # TFEX leaves an unchanged settlement empty
        if prior:
            chg = round(d["close"] - prior, dp) + 0.0
            pct = round((d["close"] - prior) / prior * 100, 2) + 0.0
    return [d["open"], d["high"], d["low"], d["close"], d["settlementPrice"], chg, pct, d["totalVolume"] or None, d["oi"] or None]


def newest_complete(hist):
    """Newest day whose traded contracts have settlement and open interest (a few may lack them, e.g. on
    expiry), so a day TFEX is still filling in is left for the next run."""
    days = {}
    for rows in hist.values():
        for d in rows:
            if d["totalVolume"]:
                days.setdefault(d["date"][:10], []).append(d["settlementPrice"] is not None and d["oi"] is not None)
    # a day with far fewer contracts than usual is still being published too
    usual = sorted(map(len, days.values()))[len(days) // 2] if days else 0
    good = [d for d, ok in days.items() if sum(ok) >= 0.8 * len(ok) and len(ok) >= 0.6 * usual]
    if not good:
        raise RuntimeError("no complete trading day in the last two weeks")
    return max(good)


def check():
    day = datetime(2026, 9, 4)
    _, hist, _ = fetch(day, day, list(PAPER))
    bad = 0
    for s, want in PAPER.items():
        got = values(next(iter(hist[s]), None), 4 if s.startswith("EURUSD") else 2)
        ok = all((a is None) == (b is None) and (a is None or abs(a - b) < 1e-6) for a, b in zip(got, want))
        bad += not ok
        print("ok  " if ok else "DIFF", s, got if ok else f"{got} paper {list(want)}")
    sys.exit(bool(bad))


def build(now):
    """The tables of the newest 20:00 snapshot as of `now`."""
    end = now if now.hour >= 20 else now - timedelta(days=1)
    series, hist, holidays = fetch(end - timedelta(days=14), end)
    as_of = newest_complete(hist)
    tables = []
    for title, size, group in chosen(series, hist, as_of, holidays):
        rows = []
        for s, dp in group:
            v = values(next((d for d in hist[s] if d["date"][:10] == as_of), None), dp)
            rows.append({"symbol": s, "month": f"{MONTH[s[-3]]}-{s[-2:]}", "dp": dp, "v": v})
            print(f"  {s:<10} {v}")
        if not rows or sum(r["v"][4] is not None for r in rows) < len(rows) / 2:
            raise RuntimeError(f"{title}: most settlements missing for {as_of}")
        tables.append({"title": title, "size": size, "rows": rows})
    return {"as_of": as_of, "tables": tables}


def main():
    now = datetime.now(ICT)
    new = build(now)
    as_of = new["as_of"]
    old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    if {k: v for k, v in old.items() if k != "updated"} == new:
        print(f"already current: {as_of}")
        return
    new["updated"] = now.strftime("%Y-%m-%d %H:%M")
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(new, indent=1), encoding="utf-8")
    tmp.replace(OUT)
    print(f"written: {as_of}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        check() if "--check" in sys.argv else main()
    except Exception as e:
        print(f"FAILED: {type(e).__name__}: {e}")
        sys.exit(1)
