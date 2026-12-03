#!/usr/bin/env python3
"""Line up polled DID values with cue windows (the output of obd_scan.py didpoll).

For every DID that changes, prints its values per cue segment and every change
with its time, so you can see which owner action moved which bytes.

    python tools/did_diff.py logs/15-abs-didpoll-actions.values.csv [--did 0100,4B0E]
"""
import argparse
import csv
from collections import defaultdict

ap = argparse.ArgumentParser()
ap.add_argument("values_csv")
ap.add_argument("--did", help="comma-separated DIDs to show change lists for")
a = ap.parse_args()
rows = list(csv.DictReader(open(a.values_csv)))
cues = [(float(r["host_time_s"]), r["raw"]) for r in rows if r["module"] == "CUE"]
series = defaultdict(list)
for r in rows:
    if r["module"] != "CUE":
        series[r["did"]].append((float(r["host_time_s"]), r["raw"]))


def seg(t):
    i = 0
    for j, (ct, _) in enumerate(cues):
        if ct <= t:
            i = j
    return i


print("cues:")
for i, (t, txt) in enumerate(cues):
    print(f"  [{i:2}] {t:6.1f}s {txt}")
print()
changing = {d: v for d, v in series.items() if len({x for _, x in v}) > 1}
print(f"{len(changing)} of {len(series)} DIDs changed\n")
for did, v in sorted(changing.items()):
    segs = defaultdict(set)
    for t, x in v:
        segs[seg(t)].add(x)
    print(f"{did}: " + " | ".join(f"[{i}] {'/'.join(sorted(s))[:20]}" for i, s in sorted(segs.items())))
    if a.did and did in a.did.split(","):
        ch = [(t, v[i - 1][1], x) for i, (t, x) in enumerate(v) if i and x != v[i - 1][1]]
        for t, old, new in ch:
            print(f"     {t:7.2f}s [{seg(t)}] {old} -> {new}")
