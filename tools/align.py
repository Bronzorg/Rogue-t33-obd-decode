#!/usr/bin/env python3
"""Align a transcribed voice memo with a polled capture and print a merged timeline.

The capture's first spoken cue ("Sync. Sync. Sync.", logged as CUE at t=0 by
obd_scan.py) is found in the transcript by --sync-word; offset = its start.
Each transcript segment is printed with log time and a snapshot of chosen signals.

    python tools/align.py reports/memo.txt reports/memo.words.csv logs/18.values.csv \\
        --sync-word sync,sink --sig "15:010D:u8:1:km/h" --sig "18:221119:u8:1:gear"
Signal spec: module:request:encoding(u8|u16|s16o8000|f32):scale:label
"""
import argparse
import csv
import re
import struct
from bisect import bisect_right


def dec(b, enc):
    if enc == "u8":
        return b[0]
    if enc == "u16":
        return (b[0] << 8) | b[1]
    if enc == "s16o8000":
        return ((b[0] << 8) | b[1]) - 0x8000
    if enc == "f32":
        return struct.unpack(">f", b[:4])[0]
    raise ValueError(enc)


ap = argparse.ArgumentParser()
ap.add_argument("segments_txt")
ap.add_argument("words_csv")
ap.add_argument("values_csv")
ap.add_argument("--sync-word", default="sync,sink,think")
ap.add_argument("--sig", action="append", default=[])
a = ap.parse_args()
keys = [w.strip().lower() for w in a.sync_word.split(",")]
off = next(float(r["start_s"]) for r in csv.DictReader(open(a.words_csv))
           if any(r["word"].lower().strip(",.").startswith(k) for k in keys))
sigs = []
for s in a.sig:
    m, req, enc, scale, label = s.split(":")
    sigs.append((m, req.upper(), enc, float(scale), label))
series = {}
for r in csv.DictReader(open(a.values_csv)):
    if r["module"] != "CUE":
        series.setdefault((r["module"], r["did"].upper()), []).append((float(r["host_time_s"]), bytes.fromhex(r["raw"])))


def snap(t):
    out = []
    for m, req, enc, scale, label in sigs:
        s = series.get((m, req), [])
        i = bisect_right([x for x, _ in s], t) - 1
        out.append(f"{label}={dec(s[i][1], enc) * scale:.4g}" if i >= 0 else f"{label}=?")
    return " ".join(out)


print(f"sync word at audio {off:.2f}s -> log t = audio t - {off:.2f}")
for ln in open(a.segments_txt):
    m = re.match(r"\[\s*([\d.]+) -\s*([\d.]+)\] (.*)", ln)
    if m:
        t_audio = float(m.group(1))
        t_log = t_audio - off
        print(f"audio {t_audio:7.2f}  log {t_log:7.2f}  {snap(t_log + 1.0):<70}  {m.group(3)}")
