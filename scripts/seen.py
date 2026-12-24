"""Contracts seen on TFEX, kept after they expire: TFEX drops an expired contract from its site, but a run that
starts late (PC off) still has to show the contract that was trading at the snapshot time."""
import json
from pathlib import Path


def remember(job, listed, keep_from):
    """listed: {symbol: {"ltd": ISO date-time, ...}} from TFEX now. Returns it plus remembered contracts that
    expired on or after keep_from (YYYY-MM-DD)."""
    path = Path(__file__).resolve().parent / f"seen_{job}.json"          # one file per job: they can run together
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    both = {s: c for s, c in {**old, **listed}.items() if c["ltd"][:10] >= keep_from}
    if both != old:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(both, indent=1), encoding="utf-8")
        tmp.replace(path)
    return both
