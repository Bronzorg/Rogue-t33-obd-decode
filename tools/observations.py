#!/usr/bin/env python3
"""Extract every diagnostic reply from every raw log into one observation table,
then classify each data identifier as constant or changing across recordings.

Reads every raw log in logs/ (diCAN CSV / .trc; *.values.csv summaries are
skipped because the raw frames are the source of truth), reassembles ISO-TP,
and keeps each positive reply:
  * UDS 0x62 (ReadDataByIdentifier)   -> key "22DDDD"
  * OBD 0x41 (service 01 PID)         -> key "01PP"
The responder is taken from the CAN ID: 29-bit 18DAF1xx -> module xx;
11-bit response IDs are mapped back to their request IDs with
reports/module-sweep-11bit.json.

Outputs (both contain raw vehicle data: VIN, serials, keyless logbook, so keep them PRIVATE):
  reports/private/observations.csv.gz   log, t, module, key, value_hex
  reports/private/did-variability.csv   per (module, key): n_obs, n_logs, n_values,
                                        first/last value, logs where it changed

Usage: python tools/observations.py [--logs 'logs/*.csv']
"""
import argparse
import csv
import glob
import gzip
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from canio import read_log  # noqa: E402
from diag import IsoTpReassembler  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "reports" / "private"


def response_map():
    p = ROOT / "reports" / "module-sweep-11bit.json"
    m = {}
    if p.exists():
        for req, replies in json.loads(p.read_text()).get("responders", {}).items():
            for r in replies:
                m[int(r["resp_id"], 16)] = req
    return m


def responder(f, rmap):
    if f.ext:
        if (f.arb_id & 0xFFFFFF00) == 0x18DAF100:
            return f"{f.arb_id & 0xFF:02X}"
        return None
    return rmap.get(f.arb_id)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--logs", default=str(ROOT / "logs" / "*"))
    a = ap.parse_args()
    rmap = response_map()
    OUT.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in glob.glob(a.logs)
                   if p.endswith((".csv", ".trc")) and not p.endswith(".values.csv"))
    stats = defaultdict(lambda: {"n": 0, "logs": [], "values": {}, "first": None, "last": None})
    n_total = 0
    with gzip.open(OUT / "observations.csv.gz", "wt", newline="") as gz:
        w = csv.writer(gz)
        w.writerow(["log", "t", "module", "key", "value_hex"])
        for path in files:
            name = Path(path).stem
            try:
                frames = read_log(path)
            except Exception as e:  # unreadable/partial log: report and continue
                print(f"skip {name}: {e}", file=sys.stderr)
                continue
            r = IsoTpReassembler()
            n = 0
            for f in frames:
                if f.direction != "Rx" or f.error:
                    continue
                mod = responder(f, rmap)
                if mod is None:
                    continue
                msg = r.feed(f)
                if msg is None or not msg.payload:
                    continue
                p = msg.payload
                if p[0] == 0x62 and len(p) >= 3:
                    key, val = f"22{p[1]:02X}{p[2]:02X}", p[3:].hex()
                elif p[0] == 0x41 and len(p) >= 2:
                    key, val = f"01{p[1]:02X}", p[2:].hex()
                else:
                    continue
                w.writerow([name, f"{f.t:.3f}", mod, key, val])
                s = stats[(mod, key)]
                s["n"] += 1
                if not s["logs"] or s["logs"][-1] != name:
                    s["logs"].append(name)
                s["values"].setdefault(val, name)
                if s["first"] is None:
                    s["first"] = val
                if s["last"] is not None and val != s["last"]:
                    s.setdefault("changed_in", set()).add(name)
                s["last"] = val
                n += 1
            n_total += n
            print(f"{name}: {n} replies", file=sys.stderr)
    with open(OUT / "did-variability.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["module", "key", "n_obs", "n_logs", "n_values", "first", "last", "changed_in"])
        for (mod, key), s in sorted(stats.items()):
            w.writerow([mod, key, s["n"], len(s["logs"]), len(s["values"]), s["first"], s["last"],
                        " ".join(sorted(s.get("changed_in", ())))])
    print(f"{n_total} replies, {len(stats)} distinct (module, key) -> {OUT}")


if __name__ == "__main__":
    main()
