#!/usr/bin/env python3
"""Correlate every changing polled value in a drive capture against physical references.

Each (module, DID) with >= MIN samples is decoded as u8/s8/u16/s16/u24/u32/f32 (big-endian)
at every byte offset; each candidate is time-interpolated onto the reference timeline
and Pearson-correlated with every reference (and derived references). The best
|r| per candidate is reported with the linear fit (physical = a*raw + b).

References come from the ECM's UDS mirror of the OBD PIDs (22F4pp), EPS steering angle,
and TCM speed, so this works on any capture that polled them.
Usage: python tools/correlate_drive.py VALUES_CSV [--min-r 0.9] [--out reports/x.csv]
"""
import argparse, csv, struct
from collections import defaultdict
import numpy as np

REFS = {  # (module, did): (name, decode)
    ("15", "22F40D"): ("speed_kmh", lambda b: b[0]),
    ("15", "22F40C"): ("rpm", lambda b: (b[0] * 256 + b[1]) / 4),
    ("15", "22F411"): ("throttle_pct", lambda b: b[0] * 100 / 255),
    ("15", "22F449"): ("pedal_pct", lambda b: b[0] * 100 / 255),
    ("15", "22F404"): ("load_pct", lambda b: b[0] * 100 / 255),
    ("15", "22F410"): ("maf_gs", lambda b: (b[0] * 256 + b[1]) / 100),
    ("15", "22F45E"): ("fuel_lph", lambda b: (b[0] * 256 + b[1]) / 20),
    ("15", "22F40B"): ("map_kpa", lambda b: b[0]),
    ("15", "22F405"): ("coolant_c", lambda b: b[0] - 40),
    ("15", "22F45C"): ("oil_c", lambda b: b[0] - 40),
    ("742", "220100"): ("steer_deg", lambda b: ((b[0] << 8 | b[1]) - 0x8000) / 10),
}


def candidates(raw):
    L = min(len(r) for r in raw)
    out = {}
    for off in range(min(L, 16)):
        for name, w, fn in (("u8", 1, lambda x: x[0]), ("s8", 1, lambda x: x[0] - 256 * (x[0] > 127)),
                            ("u16", 2, lambda x: x[0] << 8 | x[1]), ("s16", 2, lambda x: struct.unpack(">h", x)[0]),
                            ("u24", 3, lambda x: x[0] << 16 | x[1] << 8 | x[2]),
                            ("u32", 4, lambda x: struct.unpack(">I", x)[0]), ("f32", 4, lambda x: struct.unpack(">f", x)[0])):
            if off + w > L:
                continue
            try:
                v = np.array([fn(bytes(r[off:off + w])) for r in raw], float)
            except Exception:
                continue
            if not np.all(np.isfinite(v)) or v.std() == 0 or len(np.unique(v)) < 4:
                continue
            if name == "f32" and (np.abs(v).max() > 1e7 or np.abs(v).min() < 1e-30 and np.abs(v).max() < 1e-20):
                continue
            out[f"{name}@{off}"] = v
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("values"); ap.add_argument("--min-r", type=float, default=0.9)
    ap.add_argument("--min-samples", type=int, default=50); ap.add_argument("--out")
    a = ap.parse_args()
    seq = defaultdict(list)
    for r in csv.DictReader(open(a.values)):
        if r["module"] != "CUE":
            seq[(r["module"], r["did"])].append((float(r["host_time_s"]), bytes.fromhex(r["raw"])))
    refs = {}
    for k, (name, fn) in REFS.items():
        if len(seq.get(k, [])) >= a.min_samples:
            t = np.array([x[0] for x in seq[k]]); v = np.array([fn(x[1]) for x in seq[k]], float)
            refs[name] = (t, v)
    if "speed_kmh" in refs:
        t, v = refs["speed_kmh"]
        acc = np.gradient(v / 3.6, t)
        refs["accel_ms2"] = (t, acc)
    if "steer_deg" in refs:
        t, v = refs["steer_deg"]; refs["abs_steer"] = (t, np.abs(v))
        if "speed_kmh" in refs:
            st, sv = refs["speed_kmh"]
            refs["lat_proxy"] = (t, v * np.interp(t, st, sv) ** 2)   # steer x v^2 ~ lateral accel
            refs["yaw_proxy"] = (t, v * np.interp(t, st, sv))        # steer x v ~ yaw rate
    print("references:", ", ".join(refs))
    rows = []
    for k, s in seq.items():
        if k in REFS or len(s) < a.min_samples:
            continue
        t = np.array([x[0] for x in s]); raw = [x[1] for x in s]
        if len(set(raw)) < 4:
            continue
        best = None
        for cn, x in candidates(raw).items():
            for rn, (rt, rv) in refs.items():
                y = np.interp(t, rt, rv)
                if y.std() == 0:
                    continue
                c = np.corrcoef(x, y)[0, 1]
                if np.isfinite(c) and (best is None or abs(c) > abs(best[2])):
                    aa, bb = np.polyfit(x, y, 1)
                    best = (cn, rn, c, aa, bb, x.min(), x.max())
        if best and abs(best[2]) >= a.min_r:
            rows.append((k[0], k[1][2:], *best, len(s)))
    rows.sort(key=lambda r: (r[3], -abs(r[4])))
    w = csv.writer(open(a.out, "w", newline="")) if a.out else None
    if w:
        w.writerow(["module", "did", "field", "ref", "r", "scale", "offset", "raw_min", "raw_max", "n"])
    for r in rows:
        print(f"{r[0]:>4} {r[1]:>5} {r[2]:>7} ~ {r[3]:<11} r={r[4]:+.4f}  phys = {r[5]:.6g}*raw + {r[6]:.4g}  raw[{r[7]:.6g}..{r[8]:.6g}] n={r[9]}")
        if w:
            w.writerow([r[0], r[1], r[2], r[3], f"{r[4]:.4f}", f"{r[5]:.6g}", f"{r[6]:.4g}", r[7], r[8], r[9]])


if __name__ == "__main__":
    main()
