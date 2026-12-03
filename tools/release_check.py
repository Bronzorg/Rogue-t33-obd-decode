#!/usr/bin/env python3
"""Block private vehicle/owner data from leaking into a public release.

Loads the private identifiers of *this* vehicle at run time from the local scan
results (reports/didscan-*.json), never printing them:
  VIN (F190), ECU serial numbers (F18C), telematics IMEI/ICCID/carrier strings,
  key-fob IDs, airbag traceability strings, head-unit user strings (owner name),
and scans every file you intend to publish for them, both as text and as hex.
It also flags location-revealing memo names, private folders (logs/, audio/,
reports/private/) and transcripts.

Usage: python tools/release_check.py PATH [PATH ...]      exit code 1 if anything is found
Add vehicle-specific extra words with --extra "word1,word2" (e.g. street names).
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"

# (module, DID) -> label. Values are read from the local didscan JSONs.
SENSITIVE_DIDS = {
    ("*", "F190"): "VIN", ("*", "F18C"): "ECU serial", ("*", "F121"): "serial-like ID",
    ("7CA", "0104"): "telematics carrier", ("7CA", "0106"): "IMEI-like", ("7CA", "011A"): "ICCID-like",
    ("7CA", "0145"): "ICCID-like", ("747", "3000"): "head-unit user string (owner name)",
    ("799", "6179"): "key-fob ID", ("799", "61F1"): "key-fob ID",
    ("752", "A021"): "airbag traceability", ("752", "A022"): "airbag traceability",
    ("752", "A025"): "airbag traceability", ("752", "A026"): "airbag traceability",
    ("752", "A027"): "airbag traceability", ("752", "A084"): "airbag traceability",
    # usage histories / timestamps (session 7): reveal when and how far the car was used
    ("745", "DA70"): "BCM power-state history", ("745", "03AB"): "BCM event timestamp", ("745", "411A"): "BCM event timestamp",
    ("745", "10CC"): "BCM timestamp list", ("745", "10CD"): "BCM timestamp list", ("745", "622E"): "possible TPMS sensor ID",
    ("745", "622F"): "possible TPMS sensor ID", ("799", "4002"): "key-module odometer history", ("74D", "304E"): "IPDM event timestamps",
}
PRIVATE_PATHS = ("logs/", "audio/", "reports/private/")
# generic words that appear inside private strings but identify nobody (e.g. "<name>'s iPhone")
GENERIC = {"iphone", "android", "galaxy", "pixel", "nissan", "bosch", "continental", "renault"}
PRIVATE_NAME = re.compile(r"(\.words\.csv$|^transcribe-|\.m4a$)", re.I)
BLOCKLIST = REPORTS / "private" / "release-blocklist.txt"  # one private word per line (street names in memo titles, etc.)


def secrets():
    out = []
    for p in REPORTS.glob("didscan-*.json"):
        d = json.loads(p.read_text())
        mod = d.get("module", p.stem.split("-", 1)[1])
        for (m, did), label in SENSITIVE_DIDS.items():
            if m not in ("*", mod) or did not in d.get("found", {}):
                continue
            raw = bytes.fromhex(d["found"][did])
            txt = re.sub(r"[^ -~]", " ", raw.decode("latin-1")).strip()
            for tok in set(re.findall(r"[A-Za-z0-9]{6,}", txt)):
                if tok.lower() in GENERIC:
                    continue
                if not re.fullmatch(r"0+|F+|(.)\1+", tok, re.I):
                    out.append((label, tok))
            if len(raw) >= 4 and raw.strip(b"\x00\xff"):
                out.append((label + " (hex)", raw.hex()))
                out.append((label + " (hex spaced)", raw.hex(" ")))
    vins = [t for lab, t in out if lab == "VIN" and len(t) == 17]
    for v in vins:
        out.append(("VIN serial part", v[-8:]))
        out.append(("VIN prefix (WMI+VDS+year+plant)", v[:11]))
    return [(l, t) for l, t in out if len(t) >= 6]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--extra", default="", help="comma-separated extra words to block (street names, etc.)")
    a = ap.parse_args()
    sec = secrets()
    words = [w.strip() for w in a.extra.split(",") if w.strip()]
    if BLOCKLIST.exists():
        words += [w.strip() for w in BLOCKLIST.read_text().splitlines() if w.strip()]
    print(f"loaded {len(sec)} private identifiers from {REPORTS} (not shown) + {len(words)} extra words")
    files = []
    for p in map(Path, a.paths):
        files += [f for f in p.rglob("*") if f.is_file()] if p.is_dir() else [p]
    problems = 0
    for f in files:
        rel = f.resolve().relative_to(ROOT).as_posix() if f.resolve().is_relative_to(ROOT) else str(f)
        if rel.startswith(PRIVATE_PATHS) or PRIVATE_NAME.search(f.name):
            print(f"BLOCK  {rel}: private folder or file type"); problems += 1; continue
        try:
            text = f.read_text(errors="ignore")
        except Exception:
            continue
        low = text.lower()
        for label, tok in sec:
            if tok.lower() in low:
                line = low[: low.index(tok.lower())].count("\n") + 1
                print(f"BLOCK  {rel}:{line}: contains {label}"); problems += 1
        for w in words:
            if w.lower() in low:
                line = low[: low.index(w.lower())].count("\n") + 1
                print(f"BLOCK  {rel}:{line}: contains extra blocked word #{words.index(w) + 1}"); problems += 1
    print(f"{len(files)} files checked, {problems} problem(s)")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
