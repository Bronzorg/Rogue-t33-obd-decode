#!/usr/bin/env python3
"""Generate a Torque Pro custom-PID CSV (importable by Car Scanner) from the decode map.

Includes map signals that are UDS 0x22, high or medium-high confidence, and a plain
integer encoding (u8/s8/u16/s16/u24/u32). Floats (Torque formulas can't express them),
clocks, counters and identity-like values are left out. Header = request CAN ID
(11-bit like `745`, or 29-bit like `18DA2DF1`). Enum value tables go into the name.

Usage: python tools/gen_pidpack.py [--map dbc/rogue-2026-uds-map.json] [--out pidpack/rogue-2026-torque-pids.csv]
"""
import argparse, csv, json, re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ABBR = {"15": "ECM", "18": "TCM", "2D": "ABS", "12": "VTC", "17": "VCR", "D4": "GW", "745": "BCM", "744": "HVAC",
        "743": "MTR", "742": "EPS", "752": "SRS", "723": "RAD", "7DC": "CAM", "748": "AWD", "79D": "SBW", "799": "KEY",
        "74D": "IPDM", "747": "AV", "7CA": "TCU", "70C": "CDM", "7C3": "AVM", "73D": "APT", "7D4": "APT2", "713": "BRS"}
SKIP = re.compile(r"clock|counter|tick|minute|odometer_copy", re.I)
RAW = {"u8": "A", "s8": "SIGNED(A)", "u16be": "(A*256+B)", "s16be": "(SIGNED(A)*256+B)",
       "u24be": "(A*65536+B*256+C)", "u32be": "(A*16777216+B*65536+C*256+D)"}


def num(x, d):
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--map", default=str(ROOT / "dbc" / "rogue-2026-uds-map.json"))
    ap.add_argument("--out", default=str(ROOT / "pidpack" / "rogue-2026-torque-pids.csv"))
    a = ap.parse_args()
    m = json.loads(Path(a.map).read_text())
    mods = {x["key"]: x for x in m["modules"]}
    rows = []
    for s in m["signals"]:
        if s.get("service") != "22" or s["module"] not in mods or SKIP.search(s["name"]):
            continue
        if not s["confidence"].startswith(("high", "medium-high")) or s["encoding"] not in RAW:
            continue
        sc, off = num(s.get("scale"), 1.0), num(s.get("offset"), 0.0)
        raw = RAW[s["encoding"]]
        eq = raw if (sc == 1 and off == 0) else f"{raw}*{sc:g}" + (f"{off:+g}" if off else "")
        name = "Rogue " + s["name"].replace("_", " ")
        if isinstance(s.get("values"), dict):
            name += " [" + ", ".join(f"{int(k, 16)}={v}" for k, v in s["values"].items() if re.fullmatch(r"[0-9A-Fa-f]+", k)) + "]"
        unit = s["unit"] if len(s["unit"]) < 14 else ""
        rows.append([name[:80], f'{ABBR.get(s["module"], s["module"])}{s["did"]}', f'22{s["did"]}', eq, "", "", unit,
                     mods[s["module"]]["request_id"]])
    assert len({r[1] for r in rows}) == len(rows), "short names must be unique"
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Name", "ShortName", "ModeAndPID", "Equation", "Min Value", "Max Value", "Units", "Header"])
        w.writerows(rows)
    print(f"wrote {a.out}: {len(rows)} PIDs")


if __name__ == "__main__":
    main()
