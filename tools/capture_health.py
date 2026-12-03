#!/usr/bin/env python3
"""Health check for a running (or finished) reqpoll capture: is it safe to keep the full list?

Reads the raw log (logs/NN-name.csv) and its values file (logs/NN-name.values.csv) and prints:
  * adapter error frames per minute (overall and in the last 30 s)
  * our transmitted frames echoed in the last 10 s (0 = adapter wedged)
  * replies per second per module, and the slowest Tier-A DID's rate (with --tier-a LIST)
and a one-line verdict: OK, or FALLBACK with the reason.
Thresholds come from real captures: the session-6 drive ran fine at ~164 error frames/min;
a wedged adapter stops echoing transmits entirely.
Usage: python tools/capture_health.py logs/NN-name.csv [--tier-a tools/requests/session8-tierA.txt]
"""
import argparse, csv
from collections import Counter, defaultdict
from pathlib import Path

ERR_PER_MIN_MAX = 600      # 10/s sustained = well beyond anything that ran cleanly
TIER_A_MIN_HZ = 0.8


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("log"); ap.add_argument("--tier-a")
    a = ap.parse_args()
    raw, vals = Path(a.log), Path(a.log).with_suffix(".values.csv")
    tx, err, tmax = [], [], 0.0
    with open(raw) as f:
        for ln in f:
            if ln.startswith("#") or ln.startswith("time_s"):
                continue
            p = ln.split(",", 3)
            if len(p) < 3:
                continue
            t = float(p[0]); tmax = max(tmax, t)
            if p[1] == "Tx":
                tx.append(t)
            elif p[1] == "Err" or (p[1] == "Rx" and p[2] in ("004", "008", "020", "040")):
                err.append(t)
    per_mod, per_did, vmax = Counter(), Counter(), 0.0
    for r in csv.DictReader(open(vals)):
        if r["module"] == "CUE":
            continue
        per_mod[r["module"]] += 1; per_did[(r["module"], r["did"][2:])] += 1
        vmax = max(vmax, float(r["host_time_s"]))
    dur = max(vmax, 1.0)
    print(f"capture {dur:.0f} s; transmits {len(tx)}; adapter error frames {len(err)} ({len(err) / dur * 60:.0f}/min, "
          f"last 30 s: {sum(1 for t in err if t > tmax - 30) * 2:.0f}/min)")
    recent_tx = sum(1 for t in tx if t > tmax - 10)
    print(f"transmits echoed in the last 10 s: {recent_tx}")
    print("replies/s per module: " + ", ".join(f"{m} {n / dur:.0f}" for m, n in sorted(per_mod.items(), key=lambda x: -x[1])))
    worst = None
    if a.tier_a:
        want = [tuple(l.split()[:2]) for l in open(a.tier_a) if l.strip() and not l.startswith("#")]
        rates = {(m, r[2:]): per_did.get((m, r[2:]), 0) / dur for m, r in want}
        worst = min(rates.items(), key=lambda x: x[1]) if rates else None
        low = [f"{m} {d} {hz:.2f}" for (m, d), hz in rates.items() if hz < TIER_A_MIN_HZ]
        print(f"Tier A: {len(rates)} DIDs, slowest {worst[0][0]} {worst[0][1]} at {worst[1]:.2f} Hz" + (f"; under {TIER_A_MIN_HZ} Hz: {low}" if low else ""))
    reasons = []
    if recent_tx == 0:
        reasons.append("no transmits echoed in the last 10 s (adapter wedged or bus off)")
    if len(err) / dur * 60 > ERR_PER_MIN_MAX or sum(1 for t in err if t > tmax - 30) * 2 > ERR_PER_MIN_MAX:
        reasons.append(f"adapter error frames above {ERR_PER_MIN_MAX}/min")
    if worst and worst[1] < TIER_A_MIN_HZ:
        reasons.append(f"Tier A below {TIER_A_MIN_HZ} Hz")
    print("VERDICT: " + ("FALLBACK: " + "; ".join(reasons) if reasons else "OK: keep the full list"))


if __name__ == "__main__":
    main()
