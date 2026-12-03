#!/usr/bin/env python3
"""Cross-validation of every decoded Rogue signal across all drive captures.

Vehicle-specific analysis (2026 Nissan Rogue) built on the generic
tools/signals.py. It re-derives every scale from raw data, independently in
each drive, so a decode only counts as validated if it holds on captures it
was not fitted on.

    .venv/bin/python tools/rogue_deep_dive.py > reports/deep-dive.md
    (plots go to reports/plots/)
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

_trapz = getattr(np, "trapezoid", None) or np.trapz

sys.path.insert(0, str(Path(__file__).resolve().parent))
from signals import fit, hold, load_values, resample, series, transitions  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DRIVES = {
    "18": ROOT / "logs/18-drive-ecm-abs-tcm.values.csv",
    "32": ROOT / "logs/32-drive-gas-rain.values.csv",
    "35": ROOT / "logs/35-drive-back.values.csv",
}
BCM_LOGS = {
    "29": ROOT / "logs/29-bcm-free-actions.values.csv",
    "30": ROOT / "logs/30-bcm-fast-actions.values.csv",
}
# Published 2021+ Rogue (T33) geometry, used only for the steering-ratio
# plausibility check. Approximate; not measured on this car.
WHEELBASE_M = 2.705
REAR_TRACK_M = 1.60

S = {
    "obd_speed": "15:010D",
    "obd_rpm": "15:010C",
    "obd_volt": "15:0142",
    "obd_fuel": "15:012F",
    "obd_odo": "15:01A6",
    "obd_fuelrate": "15:019D",
    "obd_ambient": "15:0146",
    "abs_speed": "2D:224B00:u16be:0.01",
    "FL": "2D:224B00:u16be:0.01",
    "FR": "2D:224B01:u16be:0.01",
    "RL": "2D:224B02:u16be:0.01",
    "RR": "2D:224B03:u16be:0.01",
    "VS": "2D:224B04:u16be:0.01",
    "FR2": "2D:22120C:u16be:1",
    "FL2": "2D:22120D:u16be:1",
    "RR2": "2D:22120E:u16be:1",
    "RL2": "2D:22120F:u16be:1",
    "steer": "2D:220100:u16be:0.1:-3276.8",
    "yawcand": "2D:224B0C:u16be:1",
    "brake": "2D:224B11:u8",
    "brk_p": "2D:224B0E:u8",
    "gear": "18:221119:u8",
    "tcm_rpm": "18:222204:f32be",
    "tcm_rpm2": "18:22220F:f32be",
    "prim": "18:222201:f32be",
    "sec": "18:22220E:f32be",
    "ratio": "18:222210:f32be",
    "ratio_tgt": "18:222218:f32be",
    "slip": "18:222180:f32be",
    "tcr": "18:222216:f32be",
    "tcm_v1": "18:222101:f32be",
    "tcm_v2": "18:222102:f32be",
    "tcm_v3": "18:222103:f32be",
    "tcm_v4": "18:222104:f32be",
    "fluid": "18:222128:f32be",
    "bcm_volt": "745:228000:u16be:0.01",
    "bcm_volt2": "745:2260B0:u16be:0.00030517578125",
    "wiper": "745:226012:u8",
    "turn_lamp": "745:226290:u8",
    "stalk": "745:2260A1:u8",
    "door_any": "745:226163:u8",
    "hl_switch": "745:226015:u8",
}

out = []


def p(s=""):
    out.append(s)


def fmt(x, n=4):
    return "–" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{n}g}"


def load_all():
    return {k: load_values(v) for k, v in DRIVES.items() if v.exists()}


def pair_fit(v, a, b, dt=0.25, mask=None):
    """Fit b = k*a + c on a common time grid. mask(grid, A, B) -> bool array."""
    ta, ya = series(v, S[a])
    tb, yb = series(v, S[b])
    if len(ta) < 3 or len(tb) < 3:
        return None
    lo, hi = max(ta[0], tb[0]), min(ta[-1], tb[-1])
    if hi <= lo:
        return None
    g = np.arange(lo, hi, dt)
    A, B = resample(ta, ya, g), resample(tb, yb, g)
    if mask is not None:
        m = mask(g, A, B)
        A, B = A[m], B[m]
    return fit(A, B)


def section_pairs(D):
    p("## 1. Pairwise cross-checks (every drive fitted independently)")
    p()
    p("`k`, `c`: least-squares fit B = k·A + c; R²; RMSE in B's units; n = samples on a 0.25 s grid.")
    p()
    checks = [
        ("OBD speed → ABS vehicle speed 4B04", "obd_speed", "VS", None),
        ("OBD speed → wheel FL 4B00", "obd_speed", "FL", None),
        ("OBD speed → wheel FR 4B01", "obd_speed", "FR", None),
        ("OBD speed → wheel RL 4B02", "obd_speed", "RL", None),
        ("OBD speed → wheel RR 4B03", "obd_speed", "RR", None),
        ("wheel FR 4B01 → 120C raw", "FR", "FR2", None),
        ("wheel FL 4B00 → 120D raw", "FL", "FL2", None),
        ("wheel RR 4B03 → 120E raw", "RR", "RR2", None),
        ("wheel RL 4B02 → 120F raw", "RL", "RL2", None),
        ("OBD speed → TCM 2101", "obd_speed", "tcm_v1", None),
        ("OBD speed → TCM 2102", "obd_speed", "tcm_v2", None),
        ("OBD speed → TCM 2103", "obd_speed", "tcm_v3", None),
        ("OBD speed → TCM 2104", "obd_speed", "tcm_v4", None),
        ("OBD rpm → TCM engine speed 2204", "obd_rpm", "tcm_rpm", None),
        ("OBD rpm → TCM 220F", "obd_rpm", "tcm_rpm2", None),
        ("ABS speed 4B04 → TCM secondary pulley 220E (rpm per km/h)", "VS", "sec",
         lambda g, A, B: A > 5),
        ("OBD module voltage 0142 → BCM 8000 (×0.01 V)", "obd_volt", "bcm_volt", None),
        ("BCM 8000 → BCM 60B0 (×10/32768 V)", "bcm_volt", "bcm_volt2", None),
    ]
    p("| Check | Drive | k | c | R² | RMSE | n |")
    p("|---|---|---|---|---|---|---|")
    res = {}
    for name, a, b, m in checks:
        for d, v in D.items():
            r = pair_fit(v, a, b, mask=m)
            if r is None or r[4] < 10:
                continue
            k, c, r2, rmse, n = r
            res[(name, d)] = r
            p(f"| {name} | {d} | {fmt(k)} | {fmt(c, 3)} | {fmt(r2, 5)} | {fmt(rmse, 3)} | {n} |")
    p()
    return res


def section_cvt(D):
    p("## 2. CVT: is 2210 really the pulley ratio?")
    p()
    p("Independent check: ratio = primary pulley speed (2201) / secondary pulley speed (220E), "
      "when the car is moving (secondary > 300 rpm). Also: slip 2180 = engine 2204 − primary 2201?")
    p()
    p("| Drive | 2210 vs 2201/220E: k | R² | RMSE | 2210 min | 2210 max | slip vs (2204−2201): k | R² |")
    p("|---|---|---|---|---|---|---|---|")
    for d, v in D.items():
        tp, yp = series(v, S["prim"])
        ts, ys = series(v, S["sec"])
        tr, yr = series(v, S["ratio"])
        te, ye = series(v, S["tcm_rpm"])
        tsl, ysl = series(v, S["slip"])
        if len(tp) < 10:
            continue
        g = np.arange(max(tp[0], ts[0], tr[0]), min(tp[-1], ts[-1], tr[-1]), 0.25)
        P, Sx, R = resample(tp, yp, g), resample(ts, ys, g), resample(tr, yr, g)
        m = Sx > 300
        k, c, r2, rmse, n = fit(P[m] / Sx[m], R[m])
        E, SL = resample(te, ye, g), resample(tsl, ysl, g)
        k2, c2, r22, _, _ = fit(E - P, SL)
        moving = yr[np.interp(tr, ts, ys) > 300] if len(ts) else yr
        p(f"| {d} | {fmt(k)} | {fmt(r2, 5)} | {fmt(rmse, 3)} | {fmt(moving.min() if len(moving) else None, 3)} | "
          f"{fmt(moving.max() if len(moving) else None, 3)} | {fmt(k2)} | {fmt(r22, 4)} |")
    p()


def integrate(t, y_kmh):
    if len(t) < 2:
        return float("nan")
    return float(_trapz(y_kmh, t) / 3600.0)


def section_odometer_fuel(D):
    p("## 3. Odometer, distance and fuel")
    p()
    p("| Drive | duration s | ∫ABS 4B04 dt km | ∫OBD 010D dt km | odometer A6 start→end km | Δodo km | "
      "∫fuel rate 9D L (g/s ÷ 745 g/L) | fuel 2F start→end % | ambient 46 °C |")
    p("|---|---|---|---|---|---|---|---|---|")
    for d, v in D.items():
        tv, yv = series(v, S["VS"])
        to, yo = series(v, S["obd_speed"])
        tod, yod = series(v, S["obd_odo"])
        tf, yf = series(v, S["obd_fuelrate"])
        tfl, yfl = series(v, S["obd_fuel"])
        ta, ya = series(v, S["obd_ambient"])
        dur = (to[-1] - to[0]) if len(to) else float("nan")
        odo = f"{yod[0]:.1f}→{yod[-1]:.1f}" if len(yod) else "–"
        dodo = (yod[-1] - yod[0]) if len(yod) else float("nan")
        # PID 9D engine fuel rate is g/s; petrol density ~0.745 kg/L (assumed)
        fuel_l = float(_trapz(yf, tf) / 745.0) if len(tf) > 1 else float("nan")
        fl = f"{yfl[0]:.1f}→{yfl[-1]:.1f} (median first/last 30 s {np.median(yfl[tfl < tfl[0] + 30]):.1f}→{np.median(yfl[tfl > tfl[-1] - 30]):.1f})" if len(tfl) else "–"
        amb = f"{np.median(ya):.0f}" if len(ya) else "–"
        p(f"| {d} | {fmt(dur, 4)} | {fmt(integrate(tv, yv), 4)} | {fmt(integrate(to, yo), 4)} | {odo} | {fmt(dodo, 3)} | "
          f"{fmt(fuel_l, 3)} | {fl} | {amb} |")
    p()
    p("Odometer PID A6 resolution is 0.1 km, so Δodo carries ±0.1 km quantisation per end. "
      "Fuel: litres from integrated PID 9D (engine fuel rate, g/s) at an assumed 0.745 kg/L; "
      "consumption = litres / Δodo. The fuel-level PID (2F, 0.39 % steps) moves too little and sloshes "
      "too much over a few km to give a tank size; that needs the pump litres at a fill-up.")
    for d, v in D.items():
        tf, yf = series(v, S["obd_fuelrate"])
        tod, yod = series(v, S["obd_odo"])
        if len(tf) > 1 and len(yod) and yod[-1] > yod[0]:
            p(f"- Drive {d}: {_trapz(yf, tf) / 745.0:.3f} L over {yod[-1] - yod[0]:.1f} km = "
              f"**{100 * _trapz(yf, tf) / 745.0 / (yod[-1] - yod[0]):.1f} L/100 km** (dash trip computer not recorded)")
    p()


def section_steering(D):
    p("## 4. Steering angle scale: plausibility from vehicle kinematics")
    p()
    p(f"Yaw rate from rear wheel-speed difference: ψ̇ = (v_RR − v_RL)/track (track {REAR_TRACK_M} m, approx.). "
      f"Path curvature κ = ψ̇/v. Road-wheel angle δ ≈ atan(L·κ) (L = {WHEELBASE_M} m, approx.). "
      "Overall steering ratio = steering-wheel angle / δ. A 2021+ Rogue's published ratio is in the mid-teens; "
      "a scale error in 0100 would show up as a ratio far from that. Samples: speed 8-40 km/h, |angle| > 20°.")
    p()
    p("| Drive | n | median ratio | IQR | fit angle = k·δ(deg): k | R² | 4B0C vs ψ̇ (deg/s): k | c | R² |")
    p("|---|---|---|---|---|---|---|---|---|")
    for d, v in D.items():
        tl, yl = series(v, S["RL"])
        trr, yrr = series(v, S["RR"])
        tst, yst = series(v, S["steer"])
        tvs, yvs = series(v, S["VS"])
        if len(tl) < 10 or len(tst) < 10:
            continue
        g = np.arange(max(tl[0], trr[0], tst[0], tvs[0]), min(tl[-1], trr[-1], tst[-1], tvs[-1]), 0.25)
        RL, RR, ST, V = (resample(tl, yl, g), resample(trr, yrr, g), resample(tst, yst, g),
                         resample(tvs, yvs, g))
        vm = V / 3.6
        yaw = (RR - RL) / 3.6 / REAR_TRACK_M  # rad/s, + = left turn (right wheel faster)
        with np.errstate(divide="ignore", invalid="ignore"):
            kappa = yaw / vm
            delta = np.degrees(np.arctan(WHEELBASE_M * kappa))
        m = (V > 8) & (V < 40) & (np.abs(ST) > 20) & np.isfinite(delta) & (np.abs(delta) > 0.5)
        ratio = ST[m] / delta[m]
        ratio = ratio[(ratio > 0) & (ratio < 60)]
        k, c, r2, _, n = fit(delta[m], ST[m])
        ty, yy = series(v, S["yawcand"])
        yk = yc = yr2 = float("nan")
        if len(ty) > 10:
            Y = resample(ty, yy, g)
            mm = (V > 5) & np.isfinite(yaw)
            yk, yc, yr2, _, _ = fit(np.degrees(yaw[mm]), Y[mm])
        if len(ratio):
            q1, q3 = np.percentile(ratio, [25, 75])
            p(f"| {d} | {len(ratio)} | {np.median(ratio):.1f} | {q1:.1f}–{q3:.1f} | {fmt(k, 3)} | {fmt(r2, 3)} | "
              f"{fmt(yk, 4)} | {fmt(yc, 5)} | {fmt(yr2, 4)} |")
    p()
    p("Sign: positive steering angle coincides with positive ψ̇ (right rear wheel faster = turning left), "
      "i.e. left positive, if the fitted k is positive.")
    p()


def section_enums(D):
    p("## 5. Enumerations and switches seen on the drives")
    p()
    for d, v in D.items():
        p(f"**Drive {d}**")
        p()
        for key, label in [("gear", "TCM 1119 selector"), ("wiper", "BCM 6012 wiper"),
                           ("turn_lamp", "BCM 6290 turn lamp"), ("stalk", "BCM 60A1 stalk"),
                           ("hl_switch", "BCM 6015 headlight switch"), ("brake", "ABS 4B11 brake")]:
            t, y = series(v, S[key])
            if not len(t):
                continue
            tr = transitions(t, y)
            vals = sorted(set(int(x) for x in y))
            p(f"- {label}: values {vals}, {len(tr)} transitions"
              + (f"; first: " + ", ".join(f"{a:.0f}s {int(o)}→{int(n)}" for a, o, n in tr[:8]) if tr else ""))
        p()


def section_brake(D):
    p("## 6. Brake pressure candidate 4B0E vs deceleration")
    p()
    p("Deceleration from ABS vehicle speed (d/dt of 4B04, 1 s smoothing), brake switch on, speed > 5 km/h.")
    p()
    p("| Drive | n | fit decel(m/s²) = k·4B0E + c: k | c | R² | 4B0E max |")
    p("|---|---|---|---|---|---|")
    for d, v in D.items():
        tv, yv = series(v, S["VS"])
        tb, yb = series(v, S["brk_p"])
        ts, ys = series(v, S["brake"])
        if len(tv) < 20 or len(tb) < 20:
            continue
        g = np.arange(max(tv[0], tb[0]), min(tv[-1], tb[-1]), 0.25)
        V = resample(tv, yv, g) / 3.6
        k = np.ones(4) / 4
        Vs = np.convolve(V, k, mode="same")
        dec = -np.gradient(Vs, g)
        B = resample(tb, yb, g)
        SW = hold(ts, ys, g) if len(ts) else np.ones(len(g))
        m = (SW > 0) & (V > 5 / 3.6) & np.isfinite(B)
        kk, cc, r2, _, n = fit(B[m], dec[m])
        p(f"| {d} | {n} | {fmt(kk, 3)} | {fmt(cc, 3)} | {fmt(r2, 3)} | {fmt(np.nanmax(B), 3)} |")
    p()


def section_bcm_static():
    p("## 7. BCM 0x745 DID inventory (from the full scan)")
    p()
    import json
    scan = json.loads((ROOT / "reports/didscan-745.json").read_text())["found"]
    from collections import Counter
    by = Counter()
    lens = {}
    for d, val in scan.items():
        by[d[:2]] += 1
        lens.setdefault(d[:2], Counter())[len(val) // 2] += 1
    changed = set()
    for lp in BCM_LOGS.values():
        if lp.exists():
            v = load_values(lp)
            for (m, r), rows in v.items():
                if m == "745" and len({x[1] for x in rows}) > 1:
                    changed.add(r[2:])
    for lp in DRIVES.values():
        if lp.exists():
            v = load_values(lp)
            for (m, r), rows in v.items():
                if m == "745" and len({x[1] for x in rows}) > 1:
                    changed.add(r[2:])
    p("| High byte | DIDs | lengths (bytes: count) | seen changing |")
    p("|---|---|---|---|")
    for hb in sorted(by):
        ch = sum(1 for c in changed if c[:2] == hb)
        p(f"| {hb}xx | {by[hb]} | {', '.join(f'{k}:{n}' for k, n in sorted(lens[hb].items()))} | {ch} |")
    p()
    p(f"Total {len(scan)} DIDs; {len(changed)} seen changing in any capture.")
    p()
    return changed


def plots(D):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        p("_(matplotlib not installed: no plots)_")
        return
    outdir = ROOT / "reports/plots"
    outdir.mkdir(parents=True, exist_ok=True)
    INK, MUTED, GRID = "#1f2328", "#59636e", "#d8dee4"
    C = ["#2f6feb", "#d1242f", "#1a7f37", "#9a6700", "#8250df"]
    plt.rcParams.update({"font.size": 9, "axes.edgecolor": GRID, "axes.labelcolor": MUTED,
                         "xtick.color": MUTED, "ytick.color": MUTED, "axes.grid": True,
                         "grid.color": GRID, "grid.linewidth": 0.6, "axes.spines.top": False,
                         "axes.spines.right": False})
    for d, v in D.items():
        rows = [
            ("Speed (km/h)", [("obd_speed", "OBD 010D"), ("VS", "ABS 4B04")]),
            ("Engine (rpm)", [("obd_rpm", "OBD 010C"), ("prim", "TCM 2201 primary")]),
            ("CVT ratio", [("ratio", "TCM 2210 actual"), ("ratio_tgt", "TCM 2218 target")]),
            ("Steering (°, left +)", [("steer", "ABS 0100")]),
            ("Selector / switches", [("gear", "TCM 1119 gear"), ("brake", "ABS 4B11 brake"),
                                     ("wiper", "BCM 6012 wiper"), ("turn_lamp", "BCM 6290 turn lamp")]),
        ]
        fig, axes = plt.subplots(len(rows), 1, figsize=(11, 10), sharex=True)
        for ax, (title, sigs) in zip(axes, rows):
            for i, (key, lab) in enumerate(sigs):
                t, y = series(v, S[key])
                if len(t):
                    if title.startswith("Selector"):
                        ax.step(t, y + i * 0.0, where="post", color=C[i % len(C)], lw=1.2, label=lab)
                    else:
                        ax.plot(t, y, color=C[i % len(C)], lw=1.1, label=lab)
            ax.set_ylabel(title, fontsize=8)
            ax.legend(loc="upper right", fontsize=7, frameon=False, ncol=4)
        cues = v.get(("CUE", ""), [])
        for t, _ in cues:
            for ax in axes:
                ax.axvline(t, color=MUTED, lw=0.5, ls=":")
        axes[-1].set_xlabel("log time (s)")
        fig.suptitle(f"2026 Rogue: drive {d} overview (logs/{DRIVES[d].name})", color=INK, fontsize=11, x=0.01, ha="left")
        fig.tight_layout()
        fig.savefig(outdir / f"drive-{d}-overview.png", dpi=110)
        plt.close(fig)
    # steering vs rear-wheel yaw, all drives
    fig, ax = plt.subplots(figsize=(6.5, 5))
    for i, (d, v) in enumerate(D.items()):
        tl, yl = series(v, S["RL"]); trr, yrr = series(v, S["RR"]); tst, yst = series(v, S["steer"]); tvs, yvs = series(v, S["VS"])
        if len(tl) < 10:
            continue
        g = np.arange(max(tl[0], trr[0], tst[0], tvs[0]), min(tl[-1], trr[-1], tst[-1], tvs[-1]), 0.25)
        RL, RR, ST, V = resample(tl, yl, g), resample(trr, yrr, g), resample(tst, yst, g), resample(tvs, yvs, g)
        with np.errstate(divide="ignore", invalid="ignore"):
            delta = np.degrees(np.arctan(WHEELBASE_M * ((RR - RL) / 3.6 / REAR_TRACK_M) / (V / 3.6)))
        m = (V > 8) & (V < 40) & np.isfinite(delta)
        ax.scatter(delta[m], ST[m], s=4, alpha=0.5, color=C[i], label=f"drive {d}")
    ax.set_xlabel("road-wheel angle from rear wheel speeds (°)")
    ax.set_ylabel("ABS 0100 steering-wheel angle (°)")
    ax.legend(frameon=False, fontsize=8)
    ax.set_title("Steering angle vs kinematic road-wheel angle (8-40 km/h)", fontsize=10, loc="left")
    fig.tight_layout()
    fig.savefig(outdir / "steering-vs-kinematics.png", dpi=110)
    plt.close(fig)
    # CVT ratio map
    fig, ax = plt.subplots(figsize=(6.5, 5))
    for i, (d, v) in enumerate(D.items()):
        tr, yr = series(v, S["ratio"]); tvs, yvs = series(v, S["VS"])
        if len(tr) < 10:
            continue
        V = resample(tvs, yvs, tr)
        ax.scatter(V, yr, s=4, alpha=0.5, color=C[i], label=f"drive {d}")
    ax.set_xlabel("ABS vehicle speed 4B04 (km/h)")
    ax.set_ylabel("TCM 2210 CVT ratio")
    ax.legend(frameon=False, fontsize=8)
    ax.set_title("CVT ratio vs speed", fontsize=10, loc="left")
    fig.tight_layout()
    fig.savefig(outdir / "cvt-ratio-vs-speed.png", dpi=110)
    plt.close(fig)
    p("Plots: `reports/plots/drive-{18,32,35}-overview.png`, `steering-vs-kinematics.png`, `cvt-ratio-vs-speed.png`.")
    p()


def main():
    D = load_all()
    p("# Rogue 2026: cross-validation deep dive")
    p()
    p(f"Generated by `tools/rogue_deep_dive.py` from drives {', '.join('logs/' + DRIVES[k].name for k in D)}.")
    p()
    section_pairs(D)
    section_cvt(D)
    section_odometer_fuel(D)
    section_steering(D)
    section_brake(D)
    section_enums(D)
    section_bcm_static()
    plots(D)
    print("\n".join(out))


if __name__ == "__main__":
    main()
