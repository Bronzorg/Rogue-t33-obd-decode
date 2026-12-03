#!/usr/bin/env python3
"""Export the decode map as flat CSV tables: data/signals.csv and data/modules.csv.

One row per signal (with the module's addressing and the exact request bytes) and one
row per module. Generated from dbc/rogue-2026-uds-map.json; never edit the CSVs by hand.
Usage: python tools/gen_data_csv.py [--map dbc/rogue-2026-uds-map.json] [--out data]
"""
import argparse, csv, json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--map", default=str(ROOT / "dbc" / "rogue-2026-uds-map.json"))
    ap.add_argument("--out", default=str(ROOT / "data"))
    a = ap.parse_args()
    m = json.loads(Path(a.map).read_text())
    mods = {x["key"]: x for x in m["modules"]}
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    with open(out / "signals.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["module", "module_name", "addressing", "request_id", "response_id", "service", "did", "request_hex",
                    "name", "encoding", "scale", "offset", "unit", "values", "confidence", "evidence"])
        for s in m["signals"]:
            mo = mods.get(s["module"], {})
            vals = ";".join(f"{k}={v}" for k, v in s["values"].items()) if isinstance(s.get("values"), dict) else ""
            req = f'22{s["did"]}' if s.get("service") == "22" else f'01{s["did"]}'
            w.writerow([s["module"], mo.get("name", ""), mo.get("addressing", ""), mo.get("request_id", ""), mo.get("response_id", ""),
                        s.get("service", ""), s["did"], req, s["name"], s["encoding"], s["scale"], s["offset"], s["unit"], vals,
                        s["confidence"], s.get("evidence", "")])
    with open(out / "modules.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["module", "name", "addressing", "request_id", "response_id", "part_number", "supplier", "supplier_sw_version", "confidence"])
        for x in m["modules"]:
            i = x.get("ident", {})
            w.writerow([x["key"], x["name"], x.get("addressing", ""), x.get("request_id", ""), x.get("response_id", ""),
                        i.get("part_number", ""), i.get("supplier", ""), i.get("supplier_sw_version", ""), x.get("confidence", "")])
    print(f"wrote {out}/signals.csv ({len(m['signals'])} signals) and {out}/modules.csv ({len(m['modules'])} modules)")


if __name__ == "__main__":
    main()
