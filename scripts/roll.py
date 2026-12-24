"""When the tables move to the next contract: from the 2nd trading day before a contract's last trading day
(user, 2026-12-24). Last trading day Tue 29 Dec 2026 -> the next month is shown from Fri 25 Dec."""
from datetime import date, timedelta

DAYS_BEFORE = 2
QUARTERLY_FIRST = {"USD", "EUR", "JPY"}        # the months in between trade far less (user, 2026-12-24)


def front_order(root, symbol, ltd):
    """Sort key, first = front contract: nearest month, for USD, EUR and JPY the nearest Mar/Jun/Sep/Dec before any other."""
    return root in QUARTERLY_FIRST and symbol[-3] not in "HMUZ", ltd


# In-page fetch of the exchange's holidays, this year and the next (the next one is published late in the year).
HOLIDAYS_JS = """async year => { const out = [];
  for (const y of [year, year + 1]) {
    const r = await fetch('/api/set/holiday/year/' + y + '?lang=en');
    if (r.ok) out.push(...(await r.json()).map(h => h.date.slice(0, 10)));
    else if (y === year) throw new Error('holidays ' + y + ' HTTP ' + r.status);
  }
  if (!out.length) throw new Error('no holidays listed');
  return out; }"""


def roll_day(ltd, holidays):
    """First day (YYYY-MM-DD) on which the contract with this last trading day is no longer shown."""
    d, left = date.fromisoformat(ltd[:10]), DAYS_BEFORE
    while left:
        d -= timedelta(days=1)
        if d.weekday() < 5 and d.isoformat() not in holidays:
            left -= 1
    return d.isoformat()
