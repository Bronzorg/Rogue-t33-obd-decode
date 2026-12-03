#!/usr/bin/env python3
"""Load long-format value logs (host_time_s,module,did,raw) and decode signals.

The value CSVs written by obd_scan.py (`*.values.csv`) hold one row per reply:
time, module (hex address or 11-bit request id), request (OBD "010D" or UDS
"22XXXX"), and the raw reply payload after the echoed header (hex).

A signal is addressed as "MODULE:REQUEST[:ENCODING[:SCALE[:OFFSET]]]", e.g.

    15:010D                 OBD PID, decoded with the J1979 formula in diag.py
    2D:224B00:u16be:0.01    UDS DID, unsigned 16-bit big-endian x 0.01
    18:222210:f32be         IEEE-754 float32
    745:226290:u8           raw byte
    745:226290:bit:0        single bit (bit 0 of byte 0); "bit:12" = byte 1 bit 4

or by name, using a signal map JSON (dbc/rogue-2026-uds-map.json format).

Vehicle-independent: nothing here knows about any particular car.
"""
from __future__ import annotations

import csv
import json
import struct
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from diag import decode_pid  # noqa: E402


def load_values(path) -> dict[tuple[str, str], list[tuple[float, bytes]]]:
    """{(module, request): [(t, raw_bytes), ...]}; CUE rows go under ("CUE", "")."""
    out = defaultdict(list)
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            try:
                t = float(r["host_time_s"])
            except (TypeError, ValueError):
                continue
            if r["module"] == "CUE":
                out[("CUE", "")].append((t, r["raw"]))
                continue
            try:
                out[(r["module"].upper(), r["did"].upper())].append((t, bytes.fromhex(r["raw"])))
            except ValueError:
                pass
    return out


def _num(b: bytes, enc: str):
    if enc == "u8":
        return b[0]
    if enc == "s8":
        return struct.unpack(">b", b[:1])[0]
    if enc == "u16be":
        return struct.unpack(">H", b[:2])[0]
    if enc == "s16be":
        return struct.unpack(">h", b[:2])[0]
    if enc == "u32be":
        return struct.unpack(">I", b[:4])[0]
    if enc == "f32be":
        return struct.unpack(">f", b[:4])[0]
    raise ValueError(enc)


def parse_spec(spec: str):
    p = spec.split(":")
    mod, req = p[0].upper(), p[1].upper()
    if len(req) == 4 and not req.startswith("01") and not req.startswith("22"):
        req = "22" + req  # bare DID
    enc = p[2] if len(p) > 2 else ("pid" if req.startswith("01") else "u8")
    a = p[3] if len(p) > 3 else None
    b = p[4] if len(p) > 4 else None
    return mod, req, enc, a, b


def series(vals, spec: str, invalid=(0xFFFF,)):
    """Decode one signal -> (t ndarray, y ndarray). Unparseable samples dropped."""
    mod, req, enc, a, b = parse_spec(spec)
    t, y = [], []
    for ts, raw in vals.get((mod, req), []):
        try:
            if enc == "pid":
                v = decode_pid(int(req[2:4], 16), raw)[2]
                if isinstance(v, tuple) and v and isinstance(v[0], (int, float)):
                    v = v[int(a or 0)]  # multi-value PID: pick component (default first)
                if not isinstance(v, (int, float)):
                    continue
            elif enc == "bit":
                bit = int(a or 0)
                v = (raw[bit // 8] >> (bit % 8)) & 1
            else:
                n = _num(raw, enc)
                if enc == "u16be" and n in invalid:
                    continue
                v = n * float(a if a not in (None, "") else 1) + float(b if b not in (None, "") else 0)
        except (IndexError, struct.error, ValueError):
            continue
        t.append(ts)
        y.append(float(v))
    return np.asarray(t), np.asarray(y)


def from_map(map_path) -> dict[str, str]:
    """{signal name: spec} from a signal-map JSON."""
    d = json.loads(Path(map_path).read_text())
    out = {}
    for s in d.get("signals", []):
        enc = s.get("encoding", "")
        if enc not in ("u8", "s8", "u16be", "s16be", "u32be", "f32be"):
            continue
        try:
            sc = float(s.get("scale") or 1)
            off = float(s.get("offset") or 0)
        except ValueError:
            continue
        out[s["name"]] = f"{s['module']}:{s.get('service', '22')}{s['did']}:{enc}:{sc}:{off}"
    return out


def resample(t, y, grid):
    """Linear interpolation onto grid; NaN outside the sampled span."""
    if len(t) < 2:
        return np.full(len(grid), np.nan)
    out = np.interp(grid, t, y)
    out[(grid < t[0]) | (grid > t[-1])] = np.nan
    return out


def hold(t, y, grid):
    """Sample-and-hold (for enums / switches) onto grid."""
    if len(t) == 0:
        return np.full(len(grid), np.nan)
    idx = np.searchsorted(t, grid, side="right") - 1
    out = np.where(idx >= 0, y[np.clip(idx, 0, None)], np.nan)
    return out


def fit(x, y):
    """Least squares y = k*x + c -> (k, c, r2, rmse, n)."""
    m = ~(np.isnan(x) | np.isnan(y))
    x, y = x[m], y[m]
    if len(x) < 3 or np.ptp(x) == 0:
        return (np.nan, np.nan, np.nan, np.nan, len(x))
    k, c = np.polyfit(x, y, 1)
    res = y - (k * x + c)
    ss = np.sum((y - y.mean()) ** 2)
    r2 = 1 - np.sum(res ** 2) / ss if ss else np.nan
    return (k, c, r2, float(np.sqrt(np.mean(res ** 2))), len(x))


def transitions(t, y):
    """[(t, old, new)] where a sampled value changes."""
    return [(t[i], y[i - 1], y[i]) for i in range(1, len(y)) if y[i] != y[i - 1]]


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Print a decoded signal from a values CSV.")
    ap.add_argument("values")
    ap.add_argument("spec", help='e.g. "2D:224B00:u16be:0.01" or "15:010D"')
    ap.add_argument("--changes", action="store_true", help="only print transitions")
    a = ap.parse_args()
    v = load_values(a.values)
    t, y = series(v, a.spec)
    if a.changes:
        for ts, o, n in transitions(t, y):
            print(f"{ts:9.3f}  {o:g} -> {n:g}")
    else:
        for ts, val in zip(t, y):
            print(f"{ts:9.3f}  {val:g}")
