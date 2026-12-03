#!/usr/bin/env python3
"""Match narrated on/off actions to the polled values that changed with them.

Input: a reqpoll .values.csv, plus an actions file with one action per line:
    NAME  START  END        (seconds in CAPTURE time, i.e. memo time minus the sync offset)
For every (module, DID) the value timeline is a step function of its samples. A DID
matches an action when every sample inside [START, END] has one value X, and the last
sample before START and the first after END both differ from X (an on -> off toggle).
DIDs that change much more often than the actions could explain are ranked last.
Usage: python tools/action_match.py VALUES_CSV ACTIONS_TXT [--offset 0] [--top 8]
Works for any vehicle and any polled list.
"""
import argparse, csv
from collections import defaultdict

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("values"); ap.add_argument("actions")
    ap.add_argument("--offset", type=float, default=0.0, help="subtract from action times (memo - capture)")
    ap.add_argument("--top", type=int, default=8)
    ap.add_argument("--loose", action="store_true", help="for fast polls: score values new to the action (handles blinking/pulsing signals)")
    ap.add_argument("--window", type=float, default=15.0, help="--loose: seconds before/after used as the reference")
    ap.add_argument("--min-frac", type=float, default=0.3, help="--loose: minimum share of inside samples with new values")
    ap.add_argument("--max-distinct", type=int, default=12, help="--loose: skip analog-like DIDs with more distinct values")
    a = ap.parse_args()
    seq = defaultdict(list)
    for r in csv.DictReader(open(a.values)):
        if r["module"] != "CUE":
            seq[(r["module"], r["did"])].append((float(r["host_time_s"]), r["raw"]))
    nchg = {k: sum(1 for (_, x), (_, y) in zip(s, s[1:]) if x != y) for k, s in seq.items()}
    distinct = {k: len({v for _, v in s}) for k, s in seq.items()}
    acts = []
    for ln in open(a.actions):
        p = ln.split("#")[0].split()
        if len(p) >= 3:
            acts.append((p[0], float(p[1]) - a.offset, float(p[2]) - a.offset))
    for name, t0, t1 in acts:
        hits, unsampled = [], 0
        for k, s in seq.items():
            if nchg[k] == 0:
                continue
            inside = [v for t, v in s if t0 + 1.0 <= t <= t1 - 0.5]
            before = [v for t, v in s if t0 - 40 <= t < t0 + 1.0]
            after = [v for t, v in s if t1 - 0.5 < t <= t1 + 40]
            if not inside:
                unsampled += 1
                continue
            if not before or not after or len(set(inside)) != 1:
                continue
            x = inside[0]
            if before[-1] != x and after[0] != x:
                hits.append((nchg[k], k, before[-1], x, after[0], len(inside)))
        if a.loose:  # blinking/pulsing or multi-state signals: share of inside samples with values unseen just outside
            hits = []
            for k, s in seq.items():
                if nchg[k] == 0 or distinct[k] > a.max_distinct:
                    continue
                inside = [v for t, v in s if t0 <= t <= t1]
                outside = {v for t, v in s if t0 - a.window <= t < t0 - 1 or t1 + 1 < t <= t1 + a.window}
                if len(inside) < 2 or not outside:
                    continue
                new = [v for v in inside if v not in outside]
                frac = len(new) / len(inside)
                if frac >= a.min_frac:
                    vals = sorted(set(new))
                    hits.append((-frac, nchg[k], k, sorted(outside)[0], vals[0], vals[-1], len(inside)))
            hits.sort()
            print(f"\n== {name}  [{t0:.0f}-{t1:.0f}s]  {len(hits)} loose match(es)")
            for nf, n, k, o, v0, v1, ni in hits[: a.top]:
                print(f"   {k[0]} {k[1][2:]:>6}  outside {o[:16]:>16}  inside-new {v0[:16]}..{v1[:16]}  ({-nf:.0%} of {ni} samples, total changes={n})")
            continue
        hits.sort()
        print(f"\n== {name}  [{t0:.0f}-{t1:.0f}s]  {len(hits)} match(es)" + (f", {unsampled} DIDs not sampled inside" if unsampled else ""))
        for n, k, b, x, af, ni in hits[: a.top]:
            print(f"   {k[0]} {k[1][2:]:>6}  {b[:16]:>16} -> {x[:16]:<16} -> {af[:16]:<16} (n_in={ni}, total changes={n})")

if __name__ == "__main__":
    main()
