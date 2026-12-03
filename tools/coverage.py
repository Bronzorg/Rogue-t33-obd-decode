#!/usr/bin/env python3
"""Scan-coverage summary for every module that has a reports/didscan-XX.json.

For each module: how much of the 0000-FFFF DID space was swept, how many DIDs
answered, how many of those are "live" (not identification F1xx, not DID
directory DF/EC/ED/EE pages), how many are still unanswered, and how many the
module lists in its own DFxx directory but refuses to read in the default
session.

Usage:
  python tools/coverage.py            # markdown table to stdout
  python tools/coverage.py --json     # machine-readable
Works for any vehicle: it only reads the didscan JSON files.
"""
import argparse
import json
from pathlib import Path

REPORTS = Path(__file__).resolve().parent.parent / "reports"


def swept(ranges):
    seen = set()
    for r in ranges:
        a, b = (int(x, 16) for x in r.split("-"))
        seen.update(range(a, b + 1))
    return len(seen)


def directory_dids(found):
    idx = bytes.fromhex(found["DFDF"]) if "DFDF" in found else None
    out = set()
    for k, v in found.items():
        if not k.startswith("DF") or k == "DFDF":
            continue
        hi = int(k[2:], 16)
        if idx is not None and len(idx) == 32 and not (idx[hi // 8] >> (7 - hi % 8)) & 1:
            continue
        b = bytes.fromhex(v)
        if len(b) == 32:
            out |= {hi * 256 + i for i in range(256) if (b[i // 8] >> (7 - i % 8)) & 1}
    return out


def summarise(path):
    d = json.loads(path.read_text())
    f = d["found"]
    live = [k for k in f if not k.startswith(("DF", "EC", "ED", "EE", "F1"))]
    listed = directory_dids(f)
    refused = sorted(x for x in listed if f"{x:04X}" not in f and f"{x:04X}" not in d["silent"])
    n = swept(d["scanned"])
    return {
        "module": d["module"], "swept": n, "swept_pct": round(100 * n / 65536, 1),
        "found": len(f), "live": len(live), "silent": len(set(d["silent"])),
        "directory_listed": len(listed), "listed_but_refused": len(refused),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    rows = [summarise(p) for p in sorted(REPORTS.glob("didscan-*.json"))
            if not p.name.endswith((".progress.json",))]
    rows.sort(key=lambda r: (len(r["module"]), r["module"]))
    if a.json:
        print(json.dumps(rows, indent=1))
        return
    print("| Module | DID space swept | Answered | Live | Still unanswered | Listed in own directory | Listed but refused |")
    print("|---|---|---|---|---|---|---|")
    for r in rows:
        print(f"| {r['module']} | {r['swept_pct']}% | {r['found']} | {r['live']} | {r['silent']} | "
              f"{r['directory_listed'] or '-'} | {r['listed_but_refused'] or '-'} |")
    full = sum(r["swept_pct"] == 100.0 for r in rows)
    print(f"\n{full}/{len(rows)} modules swept over the full 0000-FFFF range; "
          f"{sum(r['live'] for r in rows)} live DIDs in total.")


if __name__ == "__main__":
    main()
