#!/usr/bin/env python3
"""Validate the generated DBC against real reply frames and an independent decode.

For every single-frame positive UDS 0x22 reply in the given raw logs whose DID is in
the JSON map, decode it twice: (1) with cantools + the DBC, (2) directly from the map's
encoding/scale/offset. Report matches, mismatches, and replies shorter than the map's
encoding (a sign the map's encoding is wrong). Exit code 1 on any mismatch.

Usage: python tools/validate_dbc.py LOG.csv [LOG.csv ...] [--dbc dbc/rogue.dbc] [--map dbc/rogue-2026-uds-map.json]
"""
import argparse, json, struct, sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import cantools  # noqa: E402
from canio import read_log  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ENC = {"u8": (">B", 1), "s8": (">b", 1), "u16be": (">H", 2), "s16be": (">h", 2), "u32be": (">I", 4), "s32be": (">i", 4), "f32be": (">f", 4)}


def num(x, default):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--dbc", default=str(ROOT / "dbc" / "rogue.dbc"))
    ap.add_argument("--map", default=str(ROOT / "dbc" / "rogue-2026-uds-map.json"))
    a = ap.parse_args()
    db = cantools.database.load_file(a.dbc)
    m = json.loads(Path(a.map).read_text())
    rid2mod = {int(x["response_id"], 16): x["key"] for x in m["modules"]}
    sigs = {(s["module"], s["did"].upper()): s for s in m["signals"] if s.get("service") == "22"}
    stats, bad, seen, short = Counter(), [], defaultdict(int), Counter()
    for log in [x for x in a.logs if not x.endswith(".values.csv")]:  # raw logs only
        for f in read_log(log):
            if f.direction != "Rx" or f.error or f.arb_id not in rid2mod:
                continue
            d = f.data
            if len(d) < 4 or d[0] >> 4 != 0 or d[1] != 0x62:
                continue
            n, did, mod = d[0] & 0xF, f"{d[2]:02X}{d[3]:02X}", rid2mod[f.arb_id]
            s = sigs.get((mod, did))
            if not s:
                continue
            payload, enc = bytes(d[4:1 + n]), s["encoding"].strip()
            if enc == "u24be":
                if len(payload) < 3:
                    short[(mod, did)] += 1; continue
                exp = int.from_bytes(payload[:3], "big")
            elif enc in ENC:
                fmt, size = ENC[enc]
                if len(payload) < size:
                    short[(mod, did)] += 1; continue
                exp = struct.unpack(fmt, payload[:size])[0]
            elif enc.startswith("u8 bits"):
                hi, lo = map(int, enc.split()[-1].split("-"))
                exp = (payload[0] >> lo) & ((1 << (hi - lo + 1)) - 1)
            else:
                continue
            sc, off = num(s.get("scale"), 1.0), num(s.get("offset"), 0.0)  # same fallback as gen_dbc.py
            exp = exp * sc + off
            dec = db.decode_message(f.arb_id, bytes(d) + bytes(8 - len(d)), decode_choices=False)
            got = [v for k, v in dec.items() if k.endswith("_" + did)]
            if not got:
                stats["missing"] += 1; bad.append((mod, did, "not decoded")); continue
            ok = abs(float(got[0]) - exp) <= max(1e-6, abs(exp) * 1e-6)
            stats["match" if ok else "mismatch"] += 1
            seen[(mod, did)] += 1
            if not ok:
                bad.append((mod, did, got[0], exp))
    print(f"frames: {stats['match']} match, {stats['mismatch']} mismatch, {stats['missing']} not decoded; "
          f"{len(seen)} distinct signals exercised")
    for k, v in short.items():
        print(f"  reply shorter than map encoding: {k[0]} {k[1]} ({v}x) -> check the map")
    for b in bad[:20]:
        print("  problem:", b)
    sys.exit(1 if stats["mismatch"] or stats["missing"] else 0)


if __name__ == "__main__":
    main()
