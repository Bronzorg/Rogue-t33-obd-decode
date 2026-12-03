#!/usr/bin/env python3
"""Charts for the write-up from the session-6 drive (logs/94) and the decode map.

Writes PNGs into reports/plots/:
  drive94-overview.png        speed / drive mode / cruise + ProPILOT / radar distance (small multiples, one axis each)
  steering-three-modules.png  EPS vs AWD steering angle (and the ABS full-lock values) agree
  awd-torque-vs-pedal.png     AWD rear-torque request against accelerator pedal
  speed-copies.png            how many modules carry their own copy of vehicle speed
Usage: python tools/plots_session6.py [--values logs/94-buttontest-B.values.csv]
Palette: validated categorical order (dataviz reference palette), light surface.
"""
import argparse, csv
from collections import defaultdict
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "reports" / "plots"
C = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
INK, INK2, GRID = "#1a1a1a", "#6b6b6b", "#e6e6e6"
plt.rcParams.update({"font.size": 10, "axes.edgecolor": GRID, "axes.labelcolor": INK2, "xtick.color": INK2,
                     "ytick.color": INK2, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8,
                     "axes.spines.top": False, "axes.spines.right": False, "figure.dpi": 150})


def load(path):
    seq = defaultdict(list)
    for r in csv.DictReader(open(path)):
        if r["module"] != "CUE":
            seq[(r["module"], r["did"][2:])].append((float(r["host_time_s"]), bytes.fromhex(r["raw"])))
    return seq


def series(seq, mod, did, fn):
    s = seq[(mod, did)]
    return np.array([t for t, _ in s]) / 60, np.array([fn(b) for _, b in s], float)


def title(ax, text, sub=None):
    ax.set_title(text, loc="left", color=INK, fontsize=11, fontweight="bold", pad=14 if sub else 6)
    if sub:
        ax.text(0, 1.02, sub, transform=ax.transAxes, color=INK2, fontsize=9)


def overview(seq):
    st, sv = series(seq, "15", "F40D", lambda b: b[0])
    mt, mv = series(seq, "748", "0152", lambda b: b[0])
    ct, cv = series(seq, "15", "205D", lambda b: b[0])
    pt, pv = series(seq, "742", "01E4", lambda b: b[0])
    it, iv = series(seq, "15", "2012", lambda b: b[0])
    rt, rv = series(seq, "723", "6332", lambda b: (b[0] << 8 | b[1]) / 10)
    names = {0: "Auto", 8: "Off-road", 6: "Snow", 4: "Eco", 2: "Sport"}
    col = {0: C[0], 8: C[1], 6: C[2], 4: C[3], 2: C[4]}
    fig, ax = plt.subplots(3, 1, figsize=(11, 7.2), sharex=True, gridspec_kw={"height_ratios": [3, 1.1, 2]})
    # panel 1: speed with drive-mode bands, labelled in place
    a = ax[0]
    edges = [0] + [i for i in range(1, len(mv)) if mv[i] != mv[i - 1]] + [len(mv)]
    for i0, i1 in zip(edges, edges[1:]):
        t0, t1 = mt[i0], mt[min(i1, len(mt) - 1)]
        a.axvspan(t0, t1, color=col[int(mv[i0])], alpha=0.13, lw=0)
        a.text((t0 + t1) / 2, 128, names[int(mv[i0])], ha="center", va="top", color=INK, fontsize=9)
    a.plot(st, sv, color=INK, lw=1.6)
    a.set_ylim(0, 135); a.set_ylabel("km/h")
    title(a, "One narrated drive, decoded from the OBD port", "vehicle speed with the drive mode reported by the AWD unit (748 0152)")
    # panel 2: states as horizontal bars
    a = ax[1]
    for row, (t, v, lab, c) in enumerate([(ct, cv, "Cruise engaged (ECM 205D)", C[0]),
                                          (pt, pv, "ProPILOT steer assist (EPS 01E4)", C[6]),
                                          (it, iv, "Engine auto-stopped (ECM 2012)", C[5])]):
        on = None
        for tt, vv in zip(t, v):
            if vv and on is None: on = tt
            if not vv and on is not None:
                a.broken_barh([(on, tt - on)], (row - 0.32, 0.64), color=c); on = None
        a.text(-0.3, row, lab, ha="right", va="center", color=INK, fontsize=9)
    a.set_yticks([]); a.set_ylim(-0.6, 2.6); a.grid(False)
    # panel 3: radar lead distance
    a = ax[2]
    m = rv > 0
    a.scatter(rt[m], rv[m], s=8, color=C[0], lw=0)
    a.set_ylabel("m"); a.set_ylim(0, 140); a.set_xlabel("minutes from start")
    title(a, "Radar: distance to the vehicle ahead (723 6332, 0.1 m; target present only)")
    fig.subplots_adjust(left=0.24, right=0.98, top=0.92, bottom=0.08, hspace=0.35)
    fig.savefig(OUT / "drive94-overview.png"); plt.close(fig)


def steering(seq):
    et, ev = series(seq, "742", "0100", lambda b: ((b[0] << 8 | b[1]) - 0x8000) / 10)
    at, av = series(seq, "748", "0132", lambda b: -int.from_bytes(b[:2], "big", signed=True) / 10)
    y = np.interp(at, et, ev)
    fig, a = plt.subplots(figsize=(6.2, 5.6))
    a.plot([-480, 480], [-480, 480], color=INK2, lw=1, ls=(0, (4, 3)))
    a.scatter(y, av, s=9, color=C[0], lw=0)
    a.scatter([462, -452], [462, -452], s=60, color=C[1], edgecolor="white", lw=2, zorder=3)
    a.annotate("ABS full lock, session 3\n(+462° / −452°)", (-452, -452), (-300, -430), color=INK, fontsize=9)
    a.set_xlabel("EPS steering angle 742 0100 (°)"); a.set_ylabel("AWD steering angle 748 0132, sign-flipped (°)")
    title(a, "Three modules agree on the steering angle", f"r = {np.corrcoef(y, av)[0,1]:.3f} over the drive; dashed = equal")
    fig.tight_layout(); fig.savefig(OUT / "steering-three-modules.png"); plt.close(fig)


def awd(seq):
    pt, pv = series(seq, "15", "F449", lambda b: b[0] * 100 / 255)
    at, av = series(seq, "748", "0101", lambda b: b[0] << 8 | b[1])
    x = np.interp(at, pt, pv)
    fig, a = plt.subplots(figsize=(6.6, 4.6))
    a.scatter(x, av, s=9, color=C[0], lw=0, alpha=0.8)
    a.set_xlabel("accelerator pedal (%, OBD 0x49 via ECM mirror)"); a.set_ylabel("AWD rear-torque request 748 0101 (raw)")
    title(a, "The AWD coupling asks for rear torque as you press harder", "BorgWarner unit, one urban + highway drive")
    fig.tight_layout(); fig.savefig(OUT / "awd-torque-vs-pedal.png"); plt.close(fig)


def copies():
    mods = [("TCM (0x18)", 15), ("ECM (0x15)", 8), ("AWD (748)", 5), ("ABS (0x2D)*", 5), ("EPS (742)", 2), ("Cluster (743)", 2), ("Camera (7DC)", 1)]
    fig, a = plt.subplots(figsize=(6.6, 3.6))
    ys = np.arange(len(mods))[::-1]
    a.barh(ys, [n for _, n in mods], color=C[0], height=0.62)
    for yy, (lab, n) in zip(ys, mods):
        a.text(n + 0.15, yy, str(n), va="center", color=INK, fontsize=9)
    a.set_yticks(ys, [m for m, _ in mods]); a.grid(axis="y", visible=False); a.set_xlabel("values proportional to speed (r ≥ 0.999)   *ABS: session-3 drives")
    title(a, "38 values move in lockstep with vehicle speed")
    fig.tight_layout(); fig.savefig(OUT / "speed-copies.png"); plt.close(fig)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--values", default=str(ROOT / "logs" / "94-buttontest-B.values.csv"))
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    seq = load(a.values)
    overview(seq); steering(seq); awd(seq); copies()
    print("wrote", ", ".join(p.name for p in sorted(OUT.glob("*.png"))))


if __name__ == "__main__":
    main()
