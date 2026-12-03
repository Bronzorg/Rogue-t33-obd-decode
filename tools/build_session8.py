#!/usr/bin/env python3
"""Build the session-8 commute poll lists: a two-tier, all-module list for `reqpoll --concurrent`.

Tier A: priority DIDs (target >= 1 Hz each), validated against the didscans (dropped if they never answered).
Tier B: breadth = every UDS DID that changed in any earlier recording
        (reports/private/did-variability.csv, from tools/observations.py) plus every decoded map signal.
Excluded everywhere: identity F1xx, DID directories DF/EC/ED/EE, gateway log slots D4 0400-05F3,
values > 64 bytes (except 748 DA70), DIDs that never answered positively in the didscans, and known
private identity DIDs (VIN, serials, IMEI/ICCID, fob IDs, owner string).

Weighting: each module's pipeline cycles through its own list; Tier-A DIDs are repeated after every
k Tier-B reads (k chosen per module from its rate cap so Tier A stays >= 1.25 Hz). Rate caps bound the
total bus load (measured natural rates of all 24 modules sum to ~2,400 req/s, far above what the
OBD stub handled). Expected rate per module = min(cap, 0.8 x best measured concurrent rate).

Writes tools/requests/session8-commute.txt and session8-tierA.txt, prints the per-module plan and
the --module-rates string for the command line.
Usage: python tools/build_session8.py
"""
import csv, glob, json, math
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REQ = ROOT / "tools" / "requests"

TIER_A = {
    "15": "F40C F40D F405 F404 F40B F449 F462 F48E 12A6 1169 2B0D 2B06 2B23 205D 172D 1106",
    "18": "1119 1124 111B 2128 2210 2211 2212 2106",
    "17": " ".join(f"{x:04X}" for x in range(0x1000, 0x101A)),      # hex 1000-1019
    "748": "0152 0154 0156 0136 0101 DA70",
    "745": "6304 6305 6306 6307 6215 6216 6218 6219",
    "744": "4337 4450 444E 4004 4338",
    "742": "0100 0103 0185",
    "723": "0110",
}
# best measured concurrent reply rates (req/s), logs 59-94 (see session-8 prep); 7D4 never measured
NATURAL = {"15": 358, "17": 211, "713": 182, "D4": 123, "744": 100, "745": 95, "12": 95, "742": 92, "18": 92,
           "799": 90, "7C3": 88, "73D": 86, "743": 80, "748": 76, "7DC": 75, "74D": 70, "70C": 50, "723": 42,
           "752": 39, "2D": 35, "747": 34, "79D": 29, "7CA": 11, "7D4": 20}
# rate caps (req/s): Tier-A modules get headroom, breadth-only modules a small share. Total ~650.
CAPS = {"15": 90, "18": 45, "17": 40, "748": 40, "745": 55, "744": 40, "742": 30, "723": 20,
        "74D": 20, "799": 15, "2D": 15, "7C3": 15, "D4": 4, "12": 12, "79D": 12, "713": 6, "70C": 12,
        "743": 15, "752": 12, "7DC": 12, "73D": 8, "747": 8, "7CA": 6, "7D4": 5}
PRIVATE = {("*", "F190"), ("*", "F18C"), ("*", "F121"), ("7CA", "0104"), ("7CA", "0106"), ("7CA", "011A"), ("7CA", "0145"),
           ("747", "3000"), ("799", "6179"), ("799", "61F1"), ("752", "A021"), ("752", "A022"), ("752", "A025"),
           ("752", "A026"), ("752", "A027"), ("752", "A084")}
TARGET_A_HZ = 1.25


def excluded(mod, did, found):
    if did[:2] == "F1" or did[:2] in ("DF", "EC", "ED", "EE"):
        return "identity/directory"
    if mod == "D4" and 0x0400 <= int(did, 16) <= 0x05F3:
        return "gateway log slot"
    if ("*", did) in PRIVATE or (mod, did) in PRIVATE:
        return "private"
    if did not in found:
        return "never answered in didscan"
    if len(found[did]) // 2 > 64 and not (mod == "748" and did == "DA70"):
        return "> 64 bytes"
    return None


def main():
    found = {}
    for f in glob.glob(str(ROOT / "reports" / "didscan-*.json")):
        d = json.loads(Path(f).read_text())
        found[d["module"].upper()] = d["found"]
    m = json.loads((ROOT / "dbc" / "rogue-2026-uds-map.json").read_text())
    tierA, dropped = {}, []
    for mod, ds in TIER_A.items():
        for did in ds.split():
            why = excluded(mod, did, found.get(mod, {}))
            (dropped.append((mod, did, why)) if why else tierA.setdefault(mod, []).append(did))
    tierB = {}
    for r in csv.DictReader(open(ROOT / "reports" / "private" / "did-variability.csv")):
        if r["key"].startswith("22") and int(r["n_values"]) > 1:
            tierB.setdefault(r["module"], set()).add(r["key"][2:])
    for s in m["signals"]:
        if s.get("service") == "22":
            tierB.setdefault(s["module"], set()).add(s["did"].upper())
    if not tierB.get("7D4"):  # 7D4 = second logical ECU of the 73D Aptiv unit; never changed: use 73D's moving DIDs
        tierB["7D4"] = {d for d in tierB.get("73D", set()) if d in found.get("7D4", {})}
    excl_count = {}
    for mod in list(tierB):
        keep = []
        for did in sorted(tierB[mod]):
            why = excluded(mod, did, found.get(mod, {}))
            if why:
                excl_count[why] = excl_count.get(why, 0) + 1
            elif did not in tierA.get(mod, []):
                keep.append(did)
        tierB[mod] = keep
    mods = sorted(set(tierA) | set(tierB), key=lambda x: (len(x), x))
    lines_all, lines_a, plan = [], [], []
    for mod in mods:
        A, B = tierA.get(mod, []), tierB.get(mod, [])
        R = min(CAPS.get(mod, 10), 0.8 * NATURAL.get(mod, 20))
        if A and B:
            k = max(1, math.floor(R / TARGET_A_HZ - len(A)))
            seq = []
            for i in range(0, len(B), k):
                seq += A + B[i:i + k]
            a_hz = R / (len(A) + k)
            b_hz = R * k / (len(A) + k) / len(B)
        elif A:
            seq, a_hz, b_hz, k = list(A), R / len(A), 0.0, 0
        else:
            seq, a_hz, b_hz, k = list(B), 0.0, R / len(B), len(B)
        lines_all += [f"{mod} 22{d}" for d in seq]
        lines_a += [f"{mod} 22{d}" for d in A]
        plan.append((mod, len(A), len(B), R, k, a_hz, b_hz, len(seq)))
    head = ("# Session 8 commute: two-tier poll of all 24 modules (tools/build_session8.py). Read-only (UDS 0x22 only).\n"
            "# Tier-A DIDs repeat after every k Tier-B reads in each module's pipeline. Use with --concurrent --max-parallel 24 "
            "--module-rates (printed by the builder).\n")
    (REQ / "session8-commute.txt").write_text(head + "\n".join(lines_all) + "\n")
    (REQ / "session8-tierA.txt").write_text("# Session 8 fallback: Tier A only (8 modules). Read-only. --concurrent --max-parallel 8\n"
                                            + "\n".join(lines_a) + "\n")
    print(f"{'mod':>4} {'A':>3} {'B':>4} {'req/s':>6} {'k':>4} {'TierA Hz/DID':>12} {'TierB Hz/DID':>12} {'list':>5}")
    for mod, a, b, R, k, ah, bh, n in plan:
        flag = "  <-- Tier A under 1 Hz" if a and ah < 1 else ""
        print(f"{mod:>4} {a:>3} {b:>4} {R:6.1f} {k:>4} {ah:12.2f} {bh:12.3f} {n:>5}{flag}")
    tot = sum(p[3] for p in plan)
    print(f"\nmodules {len(plan)}; requests in the list {len(lines_all)} (Tier A unique {sum(len(v) for v in tierA.values())}, "
          f"Tier B {sum(len(v) for v in tierB.values())}); expected total {tot:.0f} req/s")
    print("dropped from Tier A:", dropped or "none")
    print("excluded from Tier B:", excl_count)
    print("--module-rates \"" + ",".join(f"{mod}:{CAPS.get(mod, 10)}" for mod in mods) + "\"")


if __name__ == "__main__":
    main()
