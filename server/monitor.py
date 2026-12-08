"""Daily research monitor: the app's watcher that runs by itself.

Once a day (at ``hour`` local time, while the app runs) or on demand:

  1. lab      every (symbol, interval) of the watch list through server/lab.evaluate (walk-forward), paying the
              round-trip cost measured on the user's own MT5 reports when there are >= 5 for that root
  2. forward  a family that comes out as "candidate" is frozen (its parameters, cost and the date) and from
              then on only trades on NEW bars count: testing -> passed (>= FORWARD_MIN trades, 95% interval of
              the average R above 0) or failed (average <= 0). Paper only: nothing is sent to MT5.
  3. health   the protocol canary, signals MT5 never answered, signals blocked for delayed data, and live
              alerts whose recent replay (server/sigstats) lost money over >= 10 trades (edge decay)
  4. journal  every family's verdict with the gates it failed is appended to a JSONL file, and each run
              scores the gates: trades on bars AFTER each decision, pooled by verdict (scorecard). If the
              rejected families do as well forward as the candidates, the gates are not worth much.
  5. digest   a short text: shown in the app and sent to Telegram / Discord when they are set up

It never places orders or creates alerts by itself: turning a passed strategy into a signal is the user's call.
"""

import json
import logging
import os
import threading
import time

from . import lab, sigstats
from .signals import cost_by_root, root_of, summarize

log = logging.getLogger("monitor")

DEFAULT_WATCH = [{"symbol": s, "interval": iv} for s in ("CME_MINI:ES1!", "CME_MINI:NQ1!") for iv in ("60", "240", "1D")]
FORWARD_MIN = 20
DECAY_MIN = 10
MAX_WATCH = 12
LOG_KEEP = 30
SCORE_GROUPS = ("candidate", "unproven", "reject", "insufficient")


def key(symbol, interval, family=None):
    return f"{symbol}|{interval}" + (f"|{family}" if family else "")


def read_journal(path):
    if not path or not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue    # a line cut short by a crash
    return out


def decisions(rows):
    """First decision of each (market, family, parameters, verdict): scoring starts when it was first made."""
    first = {}
    for r in rows:
        k = (r["symbol"], r["interval"], r["family"], json.dumps(r["params"], sort_keys=True), r["verdict"])
        if k not in first or r["since"] < first[k]["since"]:
            first[k] = r
    return list(first.values())


def forward_status(stats):
    if stats["n"] < FORWARD_MIN:
        return "testing"
    if (stats["avg_r"] or 0) <= 0:
        return "failed"
    lo = stats["ci"][0]
    return "passed" if lo is not None and lo > 0 else "testing"


class Monitor:
    def __init__(self, store, fetch, canary_run, signal_items, notify, broadcast=None, clock=time.time,
                 localtime=time.localtime, journal=None):
        self.store, self.fetch, self.canary_run = store, fetch, canary_run
        self.signal_items, self.notify, self.broadcast = signal_items, notify, broadcast or (lambda m: None)
        self.clock, self.localtime, self.journal = clock, localtime, journal
        self.lock = threading.Lock()
        self.running = False
        d = store.data
        d.setdefault("enabled", True)
        d.setdefault("hour", 7)
        d.setdefault("watch", list(DEFAULT_WATCH))
        d.setdefault("results", {})
        d.setdefault("forward", {})
        d.setdefault("health", {})
        d.setdefault("log", [])
        d.setdefault("last_run", None)
        d.setdefault("scorecard", None)

    # -- state for the UI
    def state(self):
        return {**self.store.data, "running": self.running}

    def configure(self, enabled=None, hour=None, watch=None):
        d = self.store.data
        if enabled is not None:
            d["enabled"] = bool(enabled)
        if hour is not None:
            if not 0 <= int(hour) <= 23:
                raise ValueError("hour must be 0-23")
            d["hour"] = int(hour)
        if watch is not None:
            clean = []
            for w in watch[:MAX_WATCH]:
                sym, iv = str(w.get("symbol", "")).strip().upper(), str(w.get("interval", "")).strip()
                if not sym or not lab.interval_seconds(iv):
                    raise ValueError(f"bad watch entry {w!r}")
                if {"symbol": sym, "interval": iv} not in clean:
                    clean.append({"symbol": sym, "interval": iv})
            d["watch"] = clean
        self.store.save()
        return self.state()

    # -- the run
    def run(self):
        with self.lock:
            if self.running:
                return None
            self.running = True
        self.broadcast({"type": "lab", "state": self.state()})
        try:
            return self._run()
        finally:
            self.running = False
            self.broadcast({"type": "lab", "state": self.state()})

    def _run(self):
        d, now = self.store.data, self.clock()
        events, errors, logged, scored = [], {}, [], {g: [] for g in SCORE_GROUPS}
        past = decisions(read_journal(self.journal))
        try:
            costs = cost_by_root(self.signal_items())
        except Exception:
            log.exception("measured costs")
            costs = {}
        for w in d["watch"]:
            k = key(w["symbol"], w["interval"])
            try:
                bars = self.fetch(w["symbol"], w["interval"], sigstats.MAX_BARS)
                c = costs.get(root_of(w["symbol"]))
                res = lab.evaluate(bars, w["interval"], cost=c["cost"] if c else None,
                                   cost_src=f"measured on MT5 ({c['n']} reports)" if c else None)
            except Exception as e:
                errors[k] = str(e)[:200]
                log.warning("lab %s: %s", k, e)
                continue
            res["at"] = now
            d["results"][k] = res
            since = res["to"] + 2 * lab.interval_seconds(w["interval"])
            for f in res["families"]:
                logged.append({"at": now, "symbol": w["symbol"], "interval": w["interval"], "family": f["family"],
                               "label": f["label"], "params": f["params"], "verdict": f["verdict"],
                               "reasons": f.get("reasons", []),
                               "why": [lab.reason_text(x) for x in f.get("reasons", [])], "oos": {x: f["oos"][x] for x in ("n", "avg_r", "ci")},
                               "placebo": f.get("placebo"), "cost": res["cost"], "since": since})
            for r in past:
                if r["symbol"] == w["symbol"] and r["interval"] == w["interval"] and r["verdict"] in scored:
                    try:
                        tr = lab.forward_trades(bars, r["interval"], r["family"], r["params"], r["since"], r["cost"])
                    except Exception as e:
                        log.warning("score %s %s: %s", k, r["label"], e)
                        continue
                    scored[r["verdict"]].append(tr)
            for f in res["families"]:
                fk = key(w["symbol"], w["interval"], f["family"])
                fw = d["forward"].get(fk)
                if f["verdict"] == "candidate" and (not fw or (fw["status"] == "failed" and fw["params"] != f["params"])):
                    d["forward"][fk] = {"symbol": w["symbol"], "interval": w["interval"], "family": f["family"],
                                        "label": f["label"], "params": f["params"], "cost": res["cost"],
                                        "since": res["to"] + 2 * lab.interval_seconds(w["interval"]), "promoted_at": now, "oos": f["oos"],
                                        "stats": None, "open": 0, "status": "testing"}
                    events.append(f"NEW candidate {w['symbol']} {w['interval']}: {f['label']} "
                                  f"(OOS {f['oos']['n']} trades, avg {f['oos']['avg_r']:+.2f}R, "
                                  f"95% {f['oos']['ci'][0]:+.2f}..{f['oos']['ci'][1]:+.2f}) -> forward test")
            for fk, fw in d["forward"].items():
                if fw["symbol"] != w["symbol"] or fw["interval"] != w["interval"] or fw["status"] != "testing":
                    continue
                st, n_open = lab.forward(bars, fw["interval"], fw["family"], fw["params"], fw["since"], fw["cost"])
                fw["stats"], fw["open"] = st, n_open
                status = forward_status(st)
                if status != fw["status"]:
                    fw["status"], fw["decided_at"] = status, now
                    events.append(f"{status.upper()} forward test {fw['symbol']} {fw['interval']}: {fw['label']} "
                                  f"({st['n']} trades, avg {st['avg_r']:+.2f}R)")
        self._append_journal(logged)
        d["scorecard"] = self._scorecard(past, scored, now)
        d["tested"] = {"at": now, "families": len(logged),
                       "by_verdict": {g: sum(r["verdict"] == g for r in logged) for g in SCORE_GROUPS}}
        d["health"] = self._health(now)
        d["last_run"], d["errors"] = now, errors
        digest = self._digest(events, errors, d["health"])
        d["log"] = ([{"at": now, "text": digest}] + d["log"])[:LOG_KEEP]
        self.store.save()
        try:
            self.notify(digest)
        except Exception:
            log.exception("digest notify failed")
        return digest

    def _append_journal(self, rows):
        if not self.journal or not rows:
            return
        try:
            with open(self.journal, "a", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r) + "\n")
        except OSError:
            log.exception("journal")

    @staticmethod
    def _scorecard(past, scored, now):
        """Forward trades after each past decision, pooled by verdict."""
        if not past:
            return None
        groups = {}
        for g, runs in scored.items():
            trades = [t for tr in runs for t in tr]
            s = lab.summarize(trades)
            groups[g] = {"decisions": len(runs), "n": s["n"], "avg_r": s["avg_r"], "win_rate": s["win_rate"],
                         "ci": s["ci"], "open": sum(t["reason"] == "open" for t in trades)}
        return {"at": now, "from": min(r["since"] for r in past), "groups": groups}

    def _health(self, now):
        h = {"canary": None, "problems": []}
        try:
            res = self.canary_run()
            bad = [r["check"] for r in res if not r["ok"]]
            h["canary"] = {"ok": not bad, "failed": bad}
            if bad:
                h["problems"].append("TradingView protocol check failed: " + ", ".join(bad))
        except Exception as e:
            h["problems"].append(f"protocol check could not run: {e}")
        items = [it for it in self.signal_items() if it["signal"]["created_at"] >= now - 86400 * 30]
        day = [it for it in items if it["signal"]["created_at"] >= now - 86400]
        s = summarize(day, now)
        h["signals_24h"] = {"signals": s["signals"], "blocked": s["blocked"], "filled": s["filled"],
                            "no_report": s["no_report"]}
        if s["no_report"]:
            h["problems"].append(f"{s['no_report']} signal(s) in 24 h got no answer from MT5 (is the EA running?)")
        delayed = sum(1 for it in day if it["reason"] in ("delayed_data", "unknown_data"))
        if delayed:
            h["problems"].append(f"{delayed} signal(s) in 24 h blocked: quotes not realtime")
        h["decay"] = []
        try:
            stats = sigstats.build_stats([it["signal"] for it in items], self.fetch, now)
            for a in stats["by_alert"]:
                if a["closed"] >= DECAY_MIN and a["avg_r"] is not None and a["avg_r"] < 0:
                    h["decay"].append({"alert_id": a["alert_id"], "name": a["name"], "symbol": a["symbol"],
                                       "closed": a["closed"], "avg_r": a["avg_r"]})
                    h["problems"].append(f"alert '{a['name'] or a['symbol']}' lost {a['avg_r']:+.2f}R/trade "
                                         f"over its last {a['closed']} trades (30 days)")
        except Exception as e:
            log.warning("decay check: %s", e)
        return h

    def _digest(self, events, errors, health):
        d = self.store.data
        cands = [fw for fw in d["forward"].values() if fw["status"] in ("testing", "passed")]
        lines = ["tvws daily research"]
        lines += events or ["no new candidates or forward-test decisions"]
        for fw in cands:
            st = fw.get("stats") or {"n": 0, "avg_r": None}
            avg = f"{st['avg_r']:+.2f}R" if st.get("avg_r") is not None else "-"
            lines.append(f"  {fw['status']}: {fw['symbol']} {fw['interval']} {fw['label']} - forward {st['n']} trades {avg}"
                         + (f", {fw['open']} open" if fw.get("open") else ""))
        tested = d.get("tested")
        if tested and tested["families"]:
            bv = tested["by_verdict"]
            lines.append(f"  tested {tested['families']}: " + ", ".join(f"{bv[g]} {g}" for g in SCORE_GROUPS if bv.get(g)))
        sc = d.get("scorecard")
        if sc:
            parts = [f"{g} {s['n']} trades {s['avg_r']:+.2f}R" for g, s in sc["groups"].items()
                     if s["n"] and s["avg_r"] is not None]
            if parts:
                lines.append("  scorecard (forward after each decision): " + " · ".join(parts))
        for k, e in errors.items():
            lines.append(f"  error {k}: {e}")
        lines += [f"! {p}" for p in health.get("problems", [])] or ["health OK"]
        lines.append("Research only, not advice. Nothing was traded.")
        return "\n".join(lines)

    # -- schedule
    def due(self):
        d = self.store.data
        if not d["enabled"] or self.running:
            return False
        lt = self.localtime(self.clock())
        if lt.tm_hour < d["hour"]:
            return False
        last = d["last_run"]
        return not last or time.strftime("%Y-%m-%d", self.localtime(last)) != time.strftime("%Y-%m-%d", lt)

    def start(self, every=60):
        def loop():
            while True:
                try:
                    if self.due():
                        self.run()
                except Exception:
                    log.exception("monitor run failed")
                time.sleep(every)

        threading.Thread(target=loop, daemon=True, name="monitor").start()

    def run_async(self):
        if self.running:
            return False
        threading.Thread(target=self.run, daemon=True, name="monitor-run").start()
        return True
