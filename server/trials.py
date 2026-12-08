"""Every variant of an indicator the user has backtested on one chart, so the luck of trying many is paid for.

Tweaking inputs, the rule, the stop or the script itself and backtesting again until something looks good is
the commonest way a backtest lies: with 40 variants tried, one of them clears a 95% test by luck alone. Each
backtest / scan records the variants it tested under its family (script id + symbol + interval; the script
version is part of the variant, so editing the Pine code counts as a new try). pinebt then asks for a 95%
result *after* a Bonferroni correction for every distinct variant of the family (server/pinebt.py).
Running the same variant again is not a new try. Bonferroni is strict when the variants are close relatives
(they are not independent tests), so the corrected verdict errs on the side of "unproven".
"""

import hashlib
import json
import threading
import time

MAX_PER_FAMILY = 2000


def family_key(study, symbol, interval):
    return f"{study.get('id')}|{symbol}|{interval}"


def fingerprint(*parts):
    raw = json.dumps(parts, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def backtest_variant(study, rule, risk):
    return fingerprint("backtest", str(study.get("version") or "last"), study.get("inputs") or {}, rule, risk)


def signal_variant(study, col, side, risk):
    """A scan tests each signal plot alone: the same as a backtest of that signal with the scan's exits."""
    return fingerprint("signal", str(study.get("version") or "last"), study.get("inputs") or {}, col, side, risk)


class TrialLog:
    """{family: {variant: {first, last, runs, kind, label, verdict, n, avg_r}}} in a JsonStore."""

    def __init__(self, store, clock=time.time):
        self.store, self.clock = store, clock
        self.lock = threading.Lock()

    def count(self, family, variants=()):
        """Distinct variants of the family once ``variants`` are added (the ones about to be tested)."""
        with self.lock:
            known = self.store.data.get(family) or {}
            return len(set(known) | set(variants))

    def record(self, family, variant, kind, label, verdict=None, n=None, avg_r=None):
        now = self.clock()
        with self.lock:
            fam = self.store.data.setdefault(family, {})
            v = fam.get(variant)
            if v is None:
                v = fam[variant] = {"first": now, "runs": 0, "kind": kind}
            v.update(last=now, runs=v["runs"] + 1, label=label[:200], verdict=verdict, n=n, avg_r=avg_r)
            if len(fam) > MAX_PER_FAMILY:      # keep the count honest: drop the oldest detail, not the try
                for k in sorted(fam, key=lambda k: fam[k]["last"])[:len(fam) - MAX_PER_FAMILY]:
                    fam[k] = {"first": fam[k]["first"], "last": fam[k]["last"], "runs": fam[k]["runs"],
                              "kind": fam[k]["kind"], "label": ""}
        self.store.save()

    def summary(self, family):
        with self.lock:
            fam = dict(self.store.data.get(family) or {})
        if not fam:
            return {"family": family, "variants": 0, "runs": 0, "since": None, "recent": []}
        recent = sorted(fam.values(), key=lambda v: v["last"], reverse=True)[:50]
        return {"family": family, "variants": len(fam), "runs": sum(v["runs"] for v in fam.values()),
                "since": min(v["first"] for v in fam.values()), "recent": recent}
