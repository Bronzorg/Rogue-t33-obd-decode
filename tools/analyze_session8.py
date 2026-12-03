#!/usr/bin/env python3
"""Analyse the session-8 commute capture (cold start, TPMS, session-7 re-check, VCR, gateway, breadth).

Inputs
  LOG                 the drive capture (logs/NN-s8-commute.csv or its .values.csv)
  --memo-offset S     memo time = capture time + S (from the spoken "Sync")
  --memo-words CSV    Whisper words CSV of the memo (finds "merge"; optional)
  --merge-memo-s S    memo time of the merge if there's no words file
  --bracket-start/--bracket-end   values CSVs of the two bracket reads (gateway 06FE delta)
  --dash "FL,FR,RL,RR" the tyre pressures read off the dash, with --dash-unit psi|kpa

Sections: 1 cold start (ECM coolant vs TCM 2128 vs AWD 0154 vs AWD 0156), 2 TPMS raw + scale fit,
3 session-7 re-check on fresh data, 4 net torque, 5 VCR 17 around the merge, 6 gateway delta,
7 breadth: DIDs that changed in this drive but never in an earlier recording.
Privacy: 7CA, 747 and 799 are printed as DIDs only, never values; gateway minute stamps are not printed.
Usage: python tools/analyze_session8.py logs/NN-s8-commute.csv --memo-offset 7.2 [--memo-words reports/X.words.csv]
"""
import argparse, csv, struct
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
PRIVATE_MODS = {"7CA", "747", "799"}
f32 = lambda b: struct.unpack(">f", b[:4])[0]


def load(path):
    p = Path(path)
    p = p if p.name.endswith(".values.csv") else p.with_suffix(".values.csv")
    seq, cues = defaultdict(list), []
    for r in csv.DictReader(open(p)):
        if r["module"] == "CUE":
            cues.append((float(r["host_time_s"]), r["raw"])); continue
        seq[(r["module"], r["did"][2:])].append((float(r["host_time_s"]), bytes.fromhex(r["raw"])))
    return seq, cues


def ser(seq, mod, did, fn):
    s = seq.get((mod, did), [])
    t = np.array([x for x, _ in s]); v = []
    for _, b in s:
        try:
            v.append(fn(b))
        except Exception:
            v.append(np.nan)
    return t, np.array(v, float)


def near(tq, t, v, tol):
    if len(t) == 0:
        return np.full(len(tq), np.nan), np.zeros(len(tq), bool)
    i = np.clip(np.searchsorted(t, tq), 1, max(len(t) - 1, 1))
    j = np.where(np.abs(t[i - 1] - tq) < np.abs(t[np.minimum(i, len(t) - 1)] - tq), i - 1, np.minimum(i, len(t) - 1))
    return v[j], np.abs(t[j] - tq) <= tol


def hdr(x):
    print("\n" + "=" * 8 + " " + x + " " + "=" * 8)


def cold_start(seq):
    hdr("1. Cold start: coolant vs TCM 2128 vs AWD 0154 vs AWD 0156")
    cool = ser(seq, "15", "F405", lambda b: b[0] - 40)
    cands = {"TCM 2128 (f32)": ser(seq, "18", "2128", f32), "AWD 0154 (u8)": ser(seq, "748", "0154", lambda b: b[0]),
             "AWD 0156 (u8 raw)": ser(seq, "748", "0156", lambda b: b[0])}
    if len(cool[0]) == 0:
        print("no ECM coolant (F405) in this capture"); return
    t_end = cool[0].max()
    print(f"{'t (s)':>6} {'coolant':>8} " + " ".join(f"{k:>18}" for k in cands))
    for t in np.arange(0, t_end + 1, max(60, t_end / 20)):
        row = [np.interp(t, *cool) if len(cool[0]) else np.nan]
        row += [np.interp(t, *c) if len(c[0]) else np.nan for c in cands.values()]
        print(f"{t:6.0f} {row[0]:8.1f} " + " ".join(f"{x:18.1f}" for x in row[1:]))
    for name, (t, v) in cands.items():
        if len(t) < 5:
            print(f"{name}: no data"); continue
        c = np.interp(t, *cool); d = v - c
        lag = None
        for thr in (50, 60, 70):  # time to reach threshold vs coolant
            tc = cool[0][np.argmax(cool[1] >= thr)] if (cool[1] >= thr).any() else None
            tv = t[np.argmax(v >= thr)] if (v >= thr).any() else None
            if tc is not None and tv is not None:
                lag = (lag or []) + [f"{thr} C: {tv - tc:+.0f} s"]
        print(f"{name}: mean diff vs coolant {np.nanmean(d):+.1f}, mean|d| {np.nanmean(np.abs(d)):.1f}; "
              f"time-to-threshold lag {lag}  -> {'COOLANT COPY' if np.nanmean(np.abs(d)) < 1 else 'NOT coolant (fluid candidate)'}")


def tpms(seq, dash, unit):
    hdr("2. Tyre pressures (BCM)")
    p = {w: ser(seq, "745", did, lambda b: b[0] << 8 | b[1]) for w, did in zip(("FL", "FR", "RL", "RR"), ("6304", "6305", "6306", "6307"))}
    q = ser(seq, "745", "6215", lambda b: int.from_bytes(b[:4], "big"))
    last = {w: (v[-1] if len(v) and not np.isnan(v[-1]) else None) for w, (t, v) in p.items()}
    q_last = seq.get(("745", "6215"), [(0, b"")])[-1][1]
    print("last raw 6304-6307:", last, " 6215:", q_last.hex(" "))
    print("status 6216/18/19:", [seq.get(("745", d), [(0, b"")])[-1][1].hex() for d in ("6216", "6218", "6219")])
    if any(v in (None, 1023) for v in last.values()):
        print("no live TPMS data (1023 = sensors asleep); read the dash right after driving")
    for w in ("FL", "FR", "RL", "RR"):
        t, v = p[w]
        ok = (v != 1023) & ~np.isnan(v)
        if ok.any():
            print(f"  {w}: raw {v[ok].min():.0f}..{v[ok].max():.0f} during the capture (warming: {v[ok][-1] - v[ok][0]:+.0f})")
    if dash and all(last.values()):
        d = [float(x) for x in dash.split(",")]
        kpa = [x * 6.894757 for x in d] if unit == "psi" else d
        raw = [last[w] for w in ("FL", "FR", "RL", "RR")]
        sc = np.array(kpa) / np.array(raw, float)
        print(f"  dash ({unit}) {d} -> kPa {[round(x, 1) for x in kpa]}; 6304-07 kPa per count: {np.round(sc, 4)} (mean {sc.mean():.4f})")
        if len(q_last) >= 4:
            sq = np.array(kpa) / np.array(list(q_last[:4]), float)
            print(f"  6215 kPa per count: {np.round(sq, 3)} (mean {sq.mean():.3f}); wheel order assumed FL FR RL RR")


def recheck(seq):
    hdr("3. Session-7 signals re-checked on fresh data")
    def agree(a, b, tol=1.0, fa=lambda x: x, fb=lambda x: x, label=""):
        ta, va = ser(seq, *a, lambda x: x[0]); tb, vb = ser(seq, *b, lambda x: x[0])
        if len(ta) < 5 or len(tb) < 5:
            print(f"  {label}: not enough data ({len(ta)}/{len(tb)})"); return
        r, ok = near(ta, tb, vb, tol)
        if ok.sum() < 5:
            print(f"  {label}: too few paired samples"); return
        ct = Counter(zip(np.vectorize(fb)(r[ok]).astype(int), np.vectorize(fa)(va[ok]).astype(int)))
        print(f"  {label}: n={ok.sum()} {dict(sorted(ct.items()))}")
    def corr(a, b, tol, label, fa, fb):
        ta, va = ser(seq, a[0], a[1], fa); tb, vb = ser(seq, b[0], b[1], fb)
        if len(ta) < 5 or len(tb) < 5:
            print(f"  {label}: not enough data"); return
        r, ok = near(ta, tb, vb, tol); ok &= ~np.isnan(va) & ~np.isnan(r)
        if ok.sum() < 5 or np.std(va[ok]) == 0 or np.std(r[ok]) == 0:
            print(f"  {label}: no variation / too few pairs ({ok.sum()})"); return
        sl, ic = np.polyfit(va[ok], r[ok], 1)
        print(f"  {label}: n={ok.sum()} r={np.corrcoef(va[ok], r[ok])[0, 1]:.3f} ref = {sl:.4f}*cand {ic:+.2f}")
    u8 = lambda b: b[0]
    def mode_tab(cand, fn, label):
        ta, va = ser(seq, *cand, fn); tb, vb = ser(seq, "748", "0152", u8)
        if len(ta) < 5 or len(tb) < 5:
            print(f"  {label}: not enough data"); return
        r, ok = near(ta, tb, vb, 1.0)
        print(f"  {label} vs drive mode 748 0152: {dict(sorted(Counter(zip(r[ok].astype(int), va[ok].astype(int))).items()))}")
    mode_tab(("18", "1124"), u8, "TCM 1124 shift program")
    mode_tab(("723", "0110"), lambda b: b[7], "radar 0110 b7")
    for cand, label in ((("15", "2B23"), "ECM 2B23 reverse"), (("15", "2B06"), "ECM 2B06 P/N"), (("18", "111B"), "TCM 111B manual"),
                        (("743", "0E0F"), "cluster 0E0F b3 not-P")):
        fn = (lambda b: b[3]) if cand[1] == "0E0F" else u8
        ta, va = ser(seq, *cand, fn); tb, vb = ser(seq, "18", "1119", u8)
        if len(ta) >= 5 and len(tb) >= 5:
            r, ok = near(ta, tb, vb, 1.0)
            print(f"  {label} vs selector 18 1119 (1P 2R 3N 4D 14h M1): {dict(sorted(Counter(zip(r[ok].astype(int), va[ok].astype(int))).items()))}")
        else:
            print(f"  {label}: not enough data")
    corr(("748", "0154"), ("15", "F405"), 1.0, "AWD 0154 vs coolant", u8, lambda b: b[0] - 40)
    corr(("15", "1106"), ("15", "F40F"), 1.0, "ECM 1106 vs IAT (PID 0F)", u8, lambda b: b[0] - 40)
    corr(("15", "1143"), ("15", "F46B"), 1.0, "ECM 1143 vs EGR (PID 6B)", u8, lambda b: b[1] - 40)
    corr(("15", "29FE"), ("15", "F442"), 1.0, "ECM 29FE vs voltage (PID 42)", lambda b: b[0] << 8 | b[1], lambda b: (b[0] << 8 | b[1]) / 1000)
    corr(("79D", "2102"), ("15", "F442"), 1.0, "SBW 2102 vs voltage", u8, lambda b: (b[0] << 8 | b[1]) / 1000)
    corr(("742", "0103"), ("742", "0100"), 0.6, "EPS 0103 vs 0100", lambda b: b[0] << 8 | b[1], lambda b: ((b[0] << 8 | b[1]) - 0x8000) / 10)
    corr(("748", "0136"), ("7DC", "2405"), 0.5, "AWD 0136 vs camera yaw 2405", lambda b: int.from_bytes(b[:2], "big", signed=True), lambda b: (b[0] << 8 | b[1]) - 1000)
    corr(("18", "2106"), ("15", "F449"), 0.6, "TCM 2106 vs pedal (PID 49)", f32, lambda b: b[0] * 100 / 255)
    ts_, vs_ = ser(seq, "748", "0104", lambda b: (b[0] << 8 | b[1]) * 0.01025)   # fine-resolution wheel speed
    ta_, va_ = ser(seq, "18", "2211", f32)
    if len(ts_) > 20 and len(ta_) > 20:
        grid = np.arange(ts_.min(), ts_.max(), 0.5); v = np.convolve(np.interp(grid, ts_, vs_) / 3.6, np.ones(5) / 5, "same")
        acc = np.interp(ta_, grid, np.gradient(v, grid)); ok = (ta_ > grid[3]) & (ta_ < grid[-3])
        sl, ic = np.polyfit(va_[ok], acc[ok], 1)
        print(f"  TCM 2211 vs dv/dt (AWD wheel speed): n={ok.sum()} r={np.corrcoef(va_[ok], acc[ok])[0, 1]:.3f}, {sl:.2f} m/s2 per unit (g = 9.81; smoothing lowers it)")
    else:
        print("  TCM 2211 vs dv/dt: not enough data")
    for a, b, label in ((("744", "425D"), ("744", "424A"), "HVAC 425D vs 424A"), (("744", "4005"), ("744", "4338"), "HVAC 4005 vs 4338"),
                        (("799", "411E"), ("745", "4191"), "keyless 411E vs BCM 4191 (DIDs only)")):
        agree(a, b, label=label)
    for did, label in (("4337", "fan 0-7"), ("4450", "passenger seat heater"), ("444E", "driver seat heater")):
        s = seq.get(("744", did), [])
        ch = [(round(t1, 1), b[0]) for (t0, a), (t1, b) in zip(s, s[1:]) if a != b]
        print(f"  HVAC {did} {label} changes (capture s, value): {ch[:20]}")
    for did in ("61A1", "61A2"):
        s = seq.get(("745", did), [])
        print(f"  BCM {did} rear-window switch changes: {[(round(t1, 1), b.hex()) for (t0, a), (t1, b) in zip(s, s[1:]) if a != b][:10]}")


def torque(seq):
    hdr("4. TCM 2212 vs net torque (PID62 - PID8E) x reference torque")
    t62, v62 = ser(seq, "15", "F462", lambda b: b[0] - 125); t8e, v8e = ser(seq, "15", "F48E", lambda b: b[0] - 125)
    t63, v63 = ser(seq, "15", "F463", lambda b: b[0] << 8 | b[1]); tq, vq = ser(seq, "18", "2212", f32)
    if min(len(t62), len(t8e), len(tq)) < 5:
        print("not enough data"); return
    ref = np.median(v63) if len(v63) else 331.0
    p62, o1 = near(tq, t62, v62, 0.6); p8e, o2 = near(tq, t8e, v8e, 0.6); ok = o1 & o2
    net = (p62 - p8e) * ref / 100
    if ok.sum() >= 5:
        sl, ic = np.polyfit(net[ok], vq[ok], 1)
        print(f"reference torque {ref:.0f} Nm; strict pairing n={ok.sum()}: 2212 = {sl:.3f}*net {ic:+.1f} Nm, r={np.corrcoef(net[ok], vq[ok])[0, 1]:.3f}")


def vcr(seq, merge_t):
    hdr("5. VCR (module 17) around the merge")
    dids = [f"{x:04X}" for x in range(0x1000, 0x101A)]
    tm, vm = ser(seq, "15", "F40B", lambda b: b[0]); tl, vl = ser(seq, "15", "F404", lambda b: b[0] * 100 / 255)
    if merge_t is None:
        print("no merge time (use --memo-words or --merge-memo-s); showing whole-drive correlation with MAP")
    for did in dids:
        s = seq.get(("17", did), [])
        if not s:
            continue
        L = min(len(b) for _, b in s)
        for off in range(0, min(L, 8), 2):
            t = np.array([x for x, _ in s]); v = np.array([int.from_bytes(b[off:off + 2], "big") for _, b in s], float)
            if np.std(v) == 0:
                continue
            m, ok = near(t, tm, vm, 1.0)
            r = np.corrcoef(v[ok], m[ok])[0, 1] if ok.sum() > 5 and np.std(m[ok]) > 0 else float("nan")
            win = ""
            if merge_t is not None:
                w = (t > merge_t - 20) & (t < merge_t + 20)
                if w.any():
                    win = f" merge +-20 s: {v[w].min():.0f}..{v[w].max():.0f} (outside median {np.median(v[~w]) if (~w).any() else float('nan'):.0f})"
            print(f"  17 {did} u16@{off}: range {v.min():.0f}..{v.max():.0f}, r vs MAP {r:+.2f}{win}")


def gateway(start, end):
    hdr("6. Gateway 06FE delta and new log slots (odometer + target only)")
    if not (start and end):
        print("pass --bracket-start and --bracket-end"); return
    s0, _ = load(start); s1, _ = load(end)
    g = lambda s, d: s.get(("D4", d), [(0, b"")])[-1][1]
    a, b = g(s0, "06FE"), g(s1, "06FE")
    print(f"06FE: {a.hex()} -> {b.hex()}  ({int.from_bytes(b, 'big') - int.from_bytes(a, 'big') if a and b else '?'} new records)")
    for slot in range(0x0400, 0x0429):
        k = f"{slot:04X}"
        x, y = g(s0, k), g(s1, k)
        if y and x != y:
            print(f"  slot {k}: odo {int.from_bytes(y[3:6], 'big')} km, CAN ID 0x{int.from_bytes(y[9:11], 'big'):03X}, data {y[14:22].hex(' ')}")


def breadth(seq):
    hdr("7. Breadth: DIDs that changed in this drive but never in an earlier recording")
    seen = {}
    for r in csv.DictReader(open(ROOT / "reports" / "private" / "did-variability.csv")):
        if r["key"].startswith("22"):
            seen[(r["module"], r["key"][2:])] = int(r["n_values"])
    new = []
    for (m, d), s in seq.items():
        vals = {b for _, b in s}
        if len(vals) > 1 and seen.get((m, d), 1) <= 1:
            new.append((m, d, len(vals)))
    for m, d, n in sorted(new):
        print(f"  {m} {d}: {n} distinct values" + ("" if m not in PRIVATE_MODS else " (private module: values not shown)"))
    print(f"{len(new)} newly-changing DIDs")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("log"); ap.add_argument("--memo-offset", type=float, default=0.0)
    ap.add_argument("--memo-words"); ap.add_argument("--merge-memo-s", type=float)
    ap.add_argument("--bracket-start"); ap.add_argument("--bracket-end")
    ap.add_argument("--dash"); ap.add_argument("--dash-unit", default="psi", choices=["psi", "kpa"])
    a = ap.parse_args()
    seq, cues = load(a.log)
    span = max((t for s in seq.values() for t, _ in s), default=0)
    print(f"{a.log}: {len(seq)} DIDs, {sum(len(s) for s in seq.values())} replies over {span:.0f} s; cues {len(cues)}")
    merge_t = None
    if a.merge_memo_s is not None:
        merge_t = a.merge_memo_s - a.memo_offset
    elif a.memo_words:
        for r in csv.DictReader(open(a.memo_words)):
            if r["word"].strip(".,!?\"").lower() == "merge":
                merge_t = float(r["start_s"]) - a.memo_offset; break
    print(f"merge at capture t = {merge_t}" if merge_t is not None else "merge time: not found")
    cold_start(seq); tpms(seq, a.dash, a.dash_unit); recheck(seq); torque(seq); vcr(seq, merge_t)
    gateway(a.bracket_start, a.bracket_end); breadth(seq)


if __name__ == "__main__":
    main()
