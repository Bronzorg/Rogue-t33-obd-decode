#!/usr/bin/env python3
"""Fit every polled value against a reference signal (e.g. OBD vehicle speed).

Reads a reqpoll/didpoll .values.csv, decodes each response under several
candidate encodings (u8, s8, u16/s16 BE at every byte offset, float32 BE),
resamples the reference to each sample time, and reports the linear fit
(scale, offset, R^2) of reference = scale*raw + offset, best first.

    python tools/correlate.py logs/18-drive.values.csv --ref 15:010D --ref-enc u8
"""
import argparse
import csv
import struct
from bisect import bisect_left
from collections import defaultdict


def encodings(b: bytes):
    for i in range(len(b)):
        yield f"u8@{i}", b[i]
        yield f"s8@{i}", b[i] - 256 if b[i] > 127 else b[i]
    for i in range(len(b) - 1):
        v = (b[i] << 8) | b[i + 1]
        yield f"u16@{i}", v
        yield f"s16@{i}", v - 65536 if v > 32767 else v
    if len(b) == 4:
        f = struct.unpack(">f", b)[0]
        if f == f and abs(f) < 1e7:
            yield "f32", f


def decode_ref(b: bytes, enc: str):
    return dict(encodings(b))[enc]


def fit(xs, ys):
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx == 0 or syy == 0:
        return None
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    k = sxy / sxx
    return k, my - k * mx, sxy * sxy / (sxx * syy)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("values_csv")
    ap.add_argument("--ref", required=True, help="module:request of the reference, e.g. 15:010D")
    ap.add_argument("--ref-enc", default="u8", help="encoding of the reference (e.g. u8@0, u16@0)")
    ap.add_argument("--ref-scale", type=float, default=1.0)
    ap.add_argument("--min-r2", type=float, default=0.9)
    ap.add_argument("--max-gap", type=float, default=1.0, help="max s between sample and reference")
    a = ap.parse_args()
    enc = a.ref_enc if "@" in a.ref_enc or a.ref_enc == "f32" else a.ref_enc + "@0"
    rm, rr = a.ref.split(":")
    ref, series = [], defaultdict(list)
    for r in csv.DictReader(open(a.values_csv)):
        if r["module"] == "CUE":
            continue
        t, b = float(r["host_time_s"]), bytes.fromhex(r["raw"])
        if r["module"] == rm and r["did"].upper() == rr.upper():
            ref.append((t, decode_ref(b, enc) * a.ref_scale))
        else:
            series[(r["module"], r["did"])].append((t, b))
    rt = [t for t, _ in ref]

    def ref_at(t):
        i = bisect_left(rt, t)
        if i == 0 or i >= len(rt):
            return None
        (t0, v0), (t1, v1) = ref[i - 1], ref[i]
        if t1 - t0 > a.max_gap:
            return None
        return v0 + (v1 - v0) * (t - t0) / (t1 - t0)

    out = []
    for key, pts in series.items():
        cols = defaultdict(lambda: ([], []))
        for t, b in pts:
            y = ref_at(t)
            if y is None:
                continue
            for name, x in encodings(b):
                cols[name][0].append(x)
                cols[name][1].append(y)
        best = None
        for name, (xs, ys) in cols.items():
            if len(xs) < 20 or len(set(xs)) < 5:
                continue
            f = fit(xs, ys)
            if f and (best is None or f[2] > best[3]):
                best = (name, f[0], f[1], f[2], len(xs))
        if best and best[3] >= a.min_r2:
            out.append((key, *best))
    out.sort(key=lambda r: -r[4])
    print(f"reference {a.ref} ({enc} x {a.ref_scale}), {len(ref)} samples; fits with R^2 >= {a.min_r2}:")
    for (m, did), name, k, c, r2, n in out:
        print(f"  {m} {did:<6} {name:<7} ref = {k:.6g} * raw + {c:.4g}   R2={r2:.5f}  n={n}")


if __name__ == "__main__":
    main()
