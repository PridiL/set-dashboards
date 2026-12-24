"""TFEX trading volume (contracts) by investor type -> paper/investors.json, for the Derivatives Paper section.

Source: the API behind tfex.co.th > trading-by-investor-types, daily and year to date. It serves only the
latest trading day (final from 20:30 that evening): the 20:00 run takes that day's if it is out, the 20:35 and
21:30 runs pick up a late or corrected one. A run that starts late (PC off) gets the same day until
TFEX replaces it the next evening; a day whose 20:00 has not come is never taken.
Exit 0 = written or already current, 1 = failed (previous file kept).
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "paper" / "investors.json"
GROUPS = [("Precious Metal Futures", "Precious Metal Futures"), ("Currencies Futures", "Currency Futures")]   # paper's title, TFEX name
TYPES = ["institution", "foreign", "individual"]


def fetch():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(locale="th-TH")
            page.goto("https://www.tfex.co.th/th/home", wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_function("() => document.title.includes('TFEX')", timeout=60_000)
            return page.evaluate("""() => Promise.all(['1d', 'YTD'].map(async p => {
              const r = await fetch('/api/set/tfex/market/investor-type/summary?period=' + p);
              if (!r.ok) throw new Error(p + ' HTTP ' + r.status);
              return r.json(); }))""")
        finally:
            browser.close()


def block(data, name):
    """[[buy, sell, net] per investor type]; TFEX leaves zeros empty."""
    group = next(g for g in data["futuresList"] if g["name"] == name)
    by = {i["type"]: i for i in group["investors"]}
    rows = [[int(by[t]["buyValue"] or 0), int(by[t]["sellValue"] or 0)] for t in TYPES]
    buys, sells = (sum(r[k] for r in rows) for k in (0, 1))
    if buys != sells or buys != int(group["totalValue"] or 0):     # every contract has a buyer and a seller
        raise RuntimeError(f"{name}: buys {buys:,}, sells {sells:,}, total {group['totalValue']}")
    return [[b, s, b - s] for b, s in rows]


def early(as_of, now):
    return as_of == now.strftime("%Y-%m-%d") and now.hour < 20


def main():
    day, ytd = fetch()
    as_of = day["asOfDate"][:10]
    now = datetime.now(timezone(timedelta(hours=7)))      # Bangkok, wherever this runs
    if early(as_of, now):
        print(f"{as_of} is out before its 20:00 - left for that run")
        return
    if ytd["asOfDate"][:10] != as_of or ytd["beginDate"][:10] != as_of[:4] + "-01-01":
        raise RuntimeError(f"daily is {as_of}, YTD is {ytd['beginDate'][:10]}..{ytd['asOfDate'][:10]}")
    new = {"as_of": as_of, "groups": [{"title": t, "daily": block(day, n), "ytd": block(ytd, n)} for t, n in GROUPS]}
    for g in new["groups"]:
        print(f"  {g['title']}: daily {g['daily']} ytd {g['ytd']}")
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
        main()
    except Exception as e:
        print(f"FAILED: {type(e).__name__}: {e}")
        sys.exit(1)
