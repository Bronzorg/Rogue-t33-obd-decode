#!/usr/bin/env python3
"""Per-ID inventory of a CAN log: the first thing to run on any new capture.

For every arbitration ID: frame count, DLC(s), mean period and jitter
(periodic vs event-driven), and per-byte statistics: number of distinct
values, number of changes, Shannon entropy, and a classification:

    const    never changes
    counter  increments by a fixed step (mod 2^n) almost every frame
    low      few distinct values (flags / enums / slow signals)
    live     many distinct values (continuous signal, checksum, ...)

Usage:
    python tools/inventory.py logs/02-passive.csv [--rx-only] [--markdown]
"""
from __future__ import annotations

import argparse
import math
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from canio import read_log  # noqa: E402


def classify(values: list[int]) -> str:
    distinct = len(set(values))
    if distinct == 1:
        return "const"
    if len(values) > 8:
        steps = Counter((b - a) & 0xFF for a, b in zip(values, values[1:]))
        step, n = steps.most_common(1)[0]
        if step != 0 and n >= 0.9 * (len(values) - 1):
            return f"counter(+{step})"
        # nibble counters (e.g. low 4 bits counting, high bits other)
        lo = [v & 0x0F for v in values]
        lsteps = Counter((b - a) & 0x0F for a, b in zip(lo, lo[1:]))
        lstep, ln = lsteps.most_common(1)[0]
        if lstep != 0 and ln >= 0.9 * (len(values) - 1):
            return f"lo-nibble counter(+{lstep})"
    return "low" if distinct <= 8 else "live"


def entropy(values: list[int]) -> float:
    c = Counter(values)
    n = len(values)
    return abs(-sum(k / n * math.log2(k / n) for k in c.values()))


def inventory(frames, rx_only=False):
    by_id = defaultdict(list)
    for f in sorted(frames, key=lambda f: f.t):
        if rx_only and f.direction != "Rx":
            continue
        by_id[(f.id_str, f.ext)].append(f)
    rows = []
    for (ident, ext), fs in sorted(by_id.items()):
        ts = [f.t for f in fs]
        dts = [b - a for a, b in zip(ts, ts[1:])]
        period = statistics.median(dts) if dts else None
        jitter = statistics.pstdev(dts) / period if dts and period else None
        dlcs = sorted({len(f.data) for f in fs})
        nbytes = max(dlcs)
        per_byte = []
        for i in range(nbytes):
            vals = [f.data[i] for f in fs if len(f.data) > i]
            changes = sum(1 for a, b in zip(vals, vals[1:]) if a != b)
            per_byte.append({"i": i, "distinct": len(set(vals)), "changes": changes,
                             "entropy": entropy(vals), "class": classify(vals),
                             "first": vals[0]})
        kind = "single" if len(fs) == 1 else (
            "periodic" if jitter is not None and jitter < 0.25 else "event/irregular")
        rows.append({"id": ident, "ext": ext, "count": len(fs), "dlc": dlcs,
                     "period_ms": period * 1000 if period else None, "jitter": jitter,
                     "kind": kind, "first_t": ts[0], "last_t": ts[-1], "bytes": per_byte})
    return rows


def print_text(rows):
    for r in rows:
        p = f"{r['period_ms']:.1f} ms" if r["period_ms"] else "-"
        print(f"{r['id']:>8} n={r['count']:<6} dlc={r['dlc']} period={p:<10} {r['kind']:<16}"
              f" t={r['first_t']:.2f}..{r['last_t']:.2f}")
        for b in r["bytes"]:
            print(f"           B{b['i']}: {b['class']:<20} distinct={b['distinct']:<4} "
                  f"changes={b['changes']:<5} H={b['entropy']:.2f} first={b['first']:02X}")


def print_markdown(rows):
    print("| ID | n | DLC | period | kind | byte classes |")
    print("|---|---|---|---|---|---|")
    for r in rows:
        p = f"{r['period_ms']:.1f} ms" if r["period_ms"] else "-"
        cls = " ".join(f"B{b['i']}:{b['class']}" for b in r["bytes"])
        print(f"| `{r['id']}` | {r['count']} | {r['dlc']} | {p} | {r['kind']} | {cls} |")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--rx-only", action="store_true")
    ap.add_argument("--markdown", action="store_true")
    a = ap.parse_args()
    for path in a.logs:
        rows = inventory(read_log(path), a.rx_only)
        print(f"== {path}: {len(rows)} IDs")
        (print_markdown if a.markdown else print_text)(rows)
