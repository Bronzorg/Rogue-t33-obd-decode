#!/usr/bin/env python3
"""Read-only OBD2 / UDS scanner for gs_usb adapters.

Every frame on the bus (ours and theirs) is logged to a diCAN-layout CSV in
logs/, and every transmit is checked by readonly_guard (read requests only).

Subcommands
  listen  DURATION        passive capture, adapter in listen-only mode
  pids                    walk the service-01 support chain (00, 20, 40, ...)
                          for every responder; writes reports/pid-support.json
  info                    service 09 (VIN, CALID, CVN, ECU name ...) per module
  dtc                     read stored (03), pending (07), permanent (0A) DTCs
  sweep                   physical-address discovery: send UDS 22 F190 (and
                          OBD 01 00) to 18DAxxF1 for xx = 00..FF, record replies
  sweep11                 11-bit discovery: probe every request ID 0x700-0x7E7
                          with UDS 22 F190 and OBD 01 00; records any 11-bit
                          reply (any response ID); writes reports/module-sweep-11bit.json
  dids                    UDS 22 read of --dids (default: ISO 14229 identification
                          DIDs F180-F19E) from each of --modules; writes
                          reports/module-dids.json
  didscan                 UDS 22 sweep of DID range --range START-END (hex) on
                          --modules (several = concurrent); writes reports/didscan-XX.json
  didpoll DURATION        poll the DIDs found by didscan (--modules XX, values
                          <= --maxlen bytes) round-robin; optional --cues file
                          of "SECONDS text" lines, spoken aloud (macOS `say`)
                          and logged as cue rows, to time owner actions
  reqpoll DURATION        poll an arbitrary list of read requests across modules
                          (--requests file: "<module hex> <request hex>" per
                          line), with optional --cues; for drives
  poll  DURATION          poll every supported PID round-robin, write a long-
                          format value CSV next to the raw log

Common options
  --bitrate 500000   --addr29 / --addr11   --out logs/NN-name.csv
  --sim              run against a built-in simulated vehicle (no hardware)

Examples
  python tools/obd_scan.py listen 600 --out logs/02-passive-ignition-cycle.csv
  python tools/obd_scan.py pids   --out logs/03-pid-chain.csv
  python tools/obd_scan.py sweep  --out logs/04-address-sweep.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from canio import CsvLogWriter, Frame, GsUsbBus  # noqa: E402
from diag import (INFOTYPES, IsoTpReassembler, decode_bitmap, decode_pid,  # noqa: E402
                  describe_payload, diag_addr)
from readonly_guard import check_tx  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"  # redirected next to the log in --sim mode
DEFAULT_PAIRS = REPORTS / "module-sweep-11bit.json"  # 11-bit request/response map from sweep11
REQ_PAD = 0x00  # padding we use on requests (the Rogue accepted 00 padding in session 1)


# =========================================================================== addressing

class Addressing:
    """29-bit normal-fixed (18DB33F1 / 18DAxxF1) or 11-bit (7DF / 7E0+n)."""

    def __init__(self, bits: int = 29, tester: int = 0xF1, pairs: dict | None = None):
        """pairs: explicit 11-bit {request_id: response_id} map (OEM addressing,
        e.g. from sweep11). With pairs, a module is named by its request ID."""
        self.bits, self.tester = bits, tester
        self.pairs = pairs or {}
        self.rev = {v: k for k, v in self.pairs.items()}

    @property
    def ext(self):
        return self.bits == 29

    def functional(self):
        return 0x18DB33F1 if self.ext else 0x7DF

    def ext_for(self, module: int | None) -> bool:
        """Frame format for a request to module. With pairs, a module that is
        not an 11-bit request ID (i.e. <= 0xFF) is a 29-bit address, so one
        request list can mix 29-bit (ECM/TCM/ABS) and 11-bit (body) modules."""
        if self.pairs and module is not None:
            return module not in self.pairs and module <= 0xFF
        return self.ext

    def physical(self, module: int):
        if self.pairs and module in self.pairs:
            return module
        if module > 0xFF:
            raise ValueError(f"module {module:X} is not a 29-bit address and not an 11-bit pair "
                             "(11-bit modules need --pairs)")
        if self.pairs:
            return 0x18DA0000 | (module << 8) | self.tester
        return (0x18DA0000 | (module << 8) | self.tester) if self.ext else 0x7E0 + module

    def flow_control_id(self, responder: int):
        return self.physical(responder)

    def responder_of(self, f: Frame):
        """Module address if f is a response to our tester, else None."""
        if f.direction != "Rx":
            return None
        if self.pairs and not f.ext:
            return self.rev.get(f.arb_id)
        if not self.pairs and f.ext != self.ext:
            return None
        a = diag_addr(f.arb_id, f.ext)
        if a and a[0] == "phys" and a[1] == self.tester:
            return a[2]
        return None


# =========================================================================== client

class DiagClient:
    """Single-frame requests, multi-frame responses (sends flow control),
    handles responsePending (7F xx 78), collects replies from any number of
    modules for functional requests."""

    def __init__(self, bus, addressing: Addressing, timeout: float = 0.25):
        self.bus, self.a, self.timeout = bus, addressing, timeout
        self.bystanders: list[Frame] = []  # frames that weren't answers to us
        self.late: list = []  # positive replies that echoed an earlier DID
        self.timed_out: set = set()

    def _send_sf(self, arb_id: int, payload: bytes, ext: bool):
        data = bytes([len(payload)]) + payload
        data = data + bytes([REQ_PAD]) * (8 - len(data))
        self.bus.send(arb_id, data, ext)

    def request(self, payload: bytes, module: int | None = None, timeout: float | None = None,
                expect: set | None = None):
        """Send payload (functional if module is None). Returns {module: payload_bytes}."""
        timeout = timeout or self.timeout
        self.drain_late()
        target = self.a.functional() if module is None else self.a.physical(module)
        ext = self.a.ext_for(module)
        check_tx(target, ext, bytes([len(payload)]) + payload)
        self._send_sf(target, payload, ext)
        r = IsoTpReassembler()
        replies: dict[int, bytes] = {}
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            f = self.bus.recv(0.02)
            if f is None:
                continue
            src = self.a.responder_of(f)
            if src is None or (module is not None and src != module):
                if f.direction == "Rx":
                    self.bystanders.append(f)
                continue
            if f.data and f.data[0] >> 4 == 1:  # first frame -> send flow control
                self.bus.send(self.a.flow_control_id(src), bytes([0x30, 0, 0]) + bytes([REQ_PAD] * 5),
                              self.a.ext_for(src))
                deadline = time.monotonic() + max(timeout, 1.0)
            m = r.feed(f)
            if m is None or not m.payload:
                continue
            p = m.payload
            if p[0] == 0x7F and len(p) >= 3 and p[2] == 0x78:  # response pending
                deadline = time.monotonic() + 5.0
                continue
            if payload[0] == 0x22 and p[0] == 0x62 and p[1:3] != payload[1:3]:
                self.late.append((src, p))  # answer to an earlier DID: keep waiting
                continue
            if p[0] == 0x7F or p[0] == payload[0] + 0x40:
                replies[src] = p
                if module is not None or (expect and expect <= replies.keys()):
                    break
        if module is not None and module not in replies:
            self.timed_out = {module}
        return replies

    def request_multi(self, reqs: dict, timeout: float | None = None) -> dict:
        """Send one single-frame request to each of several modules back-to-back,
        then collect the replies together ({module: payload}). Each module has
        at most one request outstanding and answers on its own response ID, so
        this overlaps the modules' response latency (≈2x faster scans of two
        modules). Every request still goes through check_tx."""
        timeout = timeout or self.timeout
        for m, payload in reqs.items():
            target = self.a.physical(m)
            ext = self.a.ext_for(m)
            check_tx(target, ext, bytes([len(payload)]) + payload)
        self.drain_late()
        for m, payload in reqs.items():
            self._send_sf(self.a.physical(m), payload, self.a.ext_for(m))
        r = IsoTpReassembler()
        replies: dict[int, bytes] = {}
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and len(replies) < len(reqs):
            f = self.bus.recv(0.02)
            if f is None:
                continue
            src = self.a.responder_of(f)
            if src is None or src not in reqs or src in replies:
                if f.direction == "Rx":
                    self.bystanders.append(f)
                continue
            if f.data and f.data[0] >> 4 == 1:  # first frame -> flow control
                self.bus.send(self.a.flow_control_id(src), bytes([0x30, 0, 0]) + bytes([REQ_PAD] * 5),
                              self.a.ext_for(src))
                deadline = max(deadline, time.monotonic() + max(timeout, 1.0))
            msg = r.feed(f)
            if msg is None or not msg.payload:
                continue
            pl = msg.payload
            if pl[0] == 0x7F and len(pl) >= 3 and pl[2] == 0x78:
                deadline = max(deadline, time.monotonic() + 5.0)
                continue
            want = reqs[src]
            if pl[0] == want[0] + 0x40 and want[0] == 0x22 and pl[1:3] != want[1:3]:
                self.late.append((src, pl))  # positive reply to an earlier DID: keep waiting
                continue
            if pl[0] == 0x7F or pl[0] == want[0] + 0x40:
                replies[src] = pl
        self.timed_out = set(reqs) - set(replies)
        return replies

    def drain_late(self, window: float = 0.3):
        """If a module timed out on the previous request, its reply may still
        arrive and would be taken as the answer to the next request. Absorb
        anything that arrives within `window` first (it stays in the raw log)."""
        if not getattr(self, "timed_out", None):
            return
        end = time.monotonic() + window
        while time.monotonic() < end:
            f = self.bus.recv(0.02)
            if f is not None and f.direction == "Rx":
                self.bystanders.append(f)
        self.timed_out = set()


# =========================================================================== commands

def cmd_listen(bus, args):
    end = time.monotonic() + args.duration
    n = 0
    ids = {}
    last_report = time.monotonic()
    while time.monotonic() < end:
        f = bus.recv(0.1)
        if f is None:
            continue
        n += 1
        ids[f.id_str] = ids.get(f.id_str, 0) + 1
        if time.monotonic() - last_report > 5:
            print(f"  {n} frames, {len(ids)} IDs, {end - time.monotonic():.0f}s left", flush=True)
            last_report = time.monotonic()
    print(f"captured {n} frames, {len(ids)} distinct IDs")
    for k, v in sorted(ids.items()):
        print(f"  {k:>8}: {v}")


def walk_pid_chain(client: DiagClient, service: int = 0x01, modules=None):
    """Return {module: [supported pids]} by walking 00, 20, 40, ..."""
    support: dict[int, list[int]] = {}
    base = 0x00
    active = None  # modules still claiming the next range
    while base <= 0xE0:
        replies = client.request(bytes([service, base]))
        if modules:
            replies = {m: p for m, p in replies.items() if m in modules}
        got_any = False
        for mod, p in replies.items():
            if active is not None and mod not in active:
                continue
            if p[0] != service + 0x40 or len(p) < 6 or p[1] != base:
                print(f"  {mod:02X} range {base:02X}: {describe_payload(p)}")
                continue
            got_any = True
            pids = decode_bitmap(base, p[2:6])
            support.setdefault(mod, []).extend(pids)
            print(f"  {mod:02X} {service:02X} {base:02X}: {p[2:6].hex(' ').upper()} -> "
                  + " ".join(f"{x:02X}" for x in pids))
        active = {m for m, pids in support.items() if (base + 0x20) in pids}
        if not got_any or not active:
            break
        base += 0x20
    return support


def cmd_pids(bus, args):
    c = DiagClient(bus, args.addressing)
    support = walk_pid_chain(c)
    out = REPORTS / "pid-support.json"
    data = {f"{m:02X}": {"service01": [f"{p:02X}" for p in pids]} for m, pids in support.items()}
    # sample one value of each data PID so the JSON doubles as a snapshot
    for m, pids in support.items():
        vals = {}
        for p in pids:
            if p % 0x20 == 0:
                continue
            r = c.request(bytes([0x01, p]), module=m)
            if m in r:
                rp = r[m]
                if rp[0] == 0x41:
                    name, unit, v = decode_pid(p, rp[2:])
                    vals[f"{p:02X}"] = {"name": name, "unit": unit, "value": v, "raw": rp[2:].hex()}
                else:
                    vals[f"{p:02X}"] = {"raw": rp.hex(), "note": describe_payload(rp)}
                print(f"  {m:02X} PID {p:02X}: {vals[f'{p:02X}']}")
        data[f"{m:02X}"]["sample"] = vals
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(data, indent=2, default=str))
    print(f"wrote {out}")


def cmd_info(bus, args):
    c = DiagClient(bus, args.addressing, timeout=0.5)
    sup = walk_pid_chain(c, service=0x09)
    for m, its in sup.items():
        for it in its:
            if it % 0x20 == 0:
                continue
            r = c.request(bytes([0x09, it]), module=m, timeout=1.0)
            print(f"  {m:02X} 09 {it:02X} {INFOTYPES.get(it, '')}: "
                  + (describe_payload(r[m]) if m in r else "no reply"))


def cmd_dtc(bus, args):
    c = DiagClient(bus, args.addressing, timeout=0.5)
    for svc, name in ((0x03, "stored"), (0x07, "pending"), (0x0A, "permanent")):
        r = c.request(bytes([svc]))
        for m, p in sorted(r.items()):
            print(f"  {m:02X} {name}: {p.hex(' ')}  {decode_dtcs(p) if p[0] == svc + 0x40 else describe_payload(p)}")
        if not r:
            print(f"  {name}: no replies")


def decode_dtcs(p: bytes) -> list[str]:
    body = p[2:] if len(p) % 2 == 0 else p[1:]  # CAN: byte 1 is the DTC count
    out = []
    for i in range(0, len(body) - 1, 2):
        a, b = body[i], body[i + 1]
        if a == 0 and b == 0:
            continue
        out.append("PCBU"[a >> 6] + f"{(a >> 4) & 3}{a & 0xF:X}{b:02X}")
    return out


def cmd_sweep(bus, args):
    c = DiagClient(bus, args.addressing, timeout=args.timeout)
    found = {}
    probes = [bytes([0x22, 0xF1, 0x90]), bytes([0x01, 0x00])]
    rng = range(0x00, 0x100) if args.addressing.ext else range(0x00, 0x08)
    for mod in rng:
        if mod == args.addressing.tester:
            continue
        for probe in probes:
            r = c.request(probe, module=mod)
            if mod in r:
                found.setdefault(f"{mod:02X}", []).append(
                    {"probe": probe.hex(), "reply": r[mod].hex(), "desc": describe_payload(r[mod])})
                print(f"  {mod:02X} <- {probe.hex(' ')}: {describe_payload(r[mod])}", flush=True)
        if mod % 0x20 == 0x1F:
            print(f"  ... swept to {mod:02X}, {len(found)} modules so far", flush=True)
    others = sorted({f.id_str for f in c.bystanders})
    print(f"\n{len(found)} modules answered: {', '.join(found)}")
    print(f"other IDs seen during sweep: {others}")
    out = REPORTS / "module-sweep.json"
    out.write_text(json.dumps({"addressing": args.addressing.bits, "modules": found,
                               "bystander_ids": others}, indent=2))
    print(f"wrote {out}")


IDENT_DIDS = [0xF180, 0xF181, 0xF182, 0xF183, 0xF184, 0xF185, 0xF186, 0xF187, 0xF188, 0xF189,
              0xF18A, 0xF18B, 0xF18C, 0xF18E, 0xF190, 0xF191, 0xF192, 0xF193, 0xF194, 0xF195,
              0xF197, 0xF198, 0xF199, 0xF19D, 0xF19E]


def cmd_dids(bus, args):
    c = DiagClient(bus, args.addressing, timeout=0.3)
    mods = [int(m, 16) for m in (args.modules or "12,15,17,18,2D,D4").split(",")]
    dids = [int(d, 16) for d in args.dids.split(",")] if args.dids else IDENT_DIDS
    out = {}
    for m in mods:
        for d in dids:
            r = c.request(bytes([0x22, d >> 8, d & 0xFF]), module=m)
            if m not in r:
                continue
            p = r[m]
            out.setdefault(f"{m:03X}" if m > 0xFF else f"{m:02X}", {})[f"{d:04X}"] = {"reply": p.hex(), "desc": describe_payload(p)}
            if p[0] == 0x62:
                print(f"  {m:02X} {describe_payload(p)}", flush=True)
        print(f"  -- {m:02X}: {sum(1 for v in out.get(f'{m:02X}', {}).values() if v['reply'].startswith('62'))}"
              f"/{len(dids)} DIDs answered", flush=True)
    path = REPORTS / "module-dids.json"
    old = json.loads(path.read_text()) if path.exists() else {}
    for m, v in out.items():
        old.setdefault(m, {}).update(v)
    path.write_text(json.dumps(old, indent=2))
    print(f"wrote {path}")


def cmd_didscan(bus, args):
    """Try ReadDataByIdentifier on every DID in a range for one or more modules.

    Several --modules are scanned concurrently (one request outstanding per
    module, replies collected together), each into its own
    reports/didscan-XX.json. Records positive replies (with data) and a
    histogram of negative codes. Progress is saved every 256 DIDs and on any
    exit (Ctrl+C, adapter error). A module that leaves --stop-after-silent
    requests in a row unanswered is dropped from the scan with its resume
    range printed; when no module is left, the scan stops (e.g. ignition off)."""
    if not args.modules:
        raise SystemExit("didscan needs --modules (e.g. --modules 2D, or --pairs ... --modules 743,744)")
    if args.rescan_silent or args.from_directory:
        return _didscan_rescan_silent(bus, args)
    mods = [int(x, 16) for x in args.modules.split(",") if x.strip()]
    lo, hi = (int(x, 16) for x in args.range.split("-"))
    c = DiagClient(bus, args.addressing, timeout=args.timeout)
    paths, res, found_here, silent_here = {}, {}, {}, {}
    for mod in mods:
        paths[mod] = REPORTS / f"didscan-{mod:02X}.json"
        res[mod] = (json.loads(paths[mod].read_text()) if paths[mod].exists() else
                    {"module": f"{mod:02X}", "found": {}, "nrc": {}, "silent": [], "scanned": []})
        found_here[mod] = silent_here[mod] = 0
    names = ",".join(f"{m:02X}" for m in mods)
    print(f"scanning {lo:04X}-{hi:04X} on {names}" + (" concurrently" if len(mods) > 1 else ""), flush=True)
    active = list(mods)
    run = {m: 0 for m in mods}          # consecutive unanswered requests per module
    block_start = {m: lo for m in mods}  # first DID not yet recorded in "scanned"
    stopped = {}                         # module -> first DID of its silent run
    last_done = lo - 1                   # last DID fully processed
    t0 = time.monotonic()

    def save(mod, upto):
        if upto >= block_start[mod]:
            res[mod]["scanned"].append(f"{block_start[mod]:04X}-{upto:04X}")
            block_start[mod] = upto + 1
        paths[mod].write_text(json.dumps(res[mod], indent=1))

    try:
        for did in range(lo, hi + 1):
            if not active:
                break
            req = bytes([0x22, did >> 8, did & 0xFF])
            try:
                if len(active) == 1:
                    r = c.request(req, module=active[0])
                else:
                    r = c.request_multi({m: req for m in active})
            except RuntimeError as e:  # adapter refused the frame (bus off / asleep)
                print(f"\nadapter error at {did:04X}: {e}", flush=True)
                for m in active:
                    stopped[m] = did  # `finally` saves everything up to did-1
                break
            for mod in list(active):
                if mod not in r:
                    res[mod]["silent"].append(f"{did:04X}")
                    silent_here[mod] += 1
                    run[mod] += 1
                    if run[mod] >= args.stop_after_silent:
                        first = did - run[mod] + 1
                        stopped[mod] = first
                        # the trailing silent run was never really scanned: un-record it
                        del res[mod]["silent"][-run[mod]:]
                        silent_here[mod] -= run[mod]
                        trimmed = []  # a block saved during the silent run must not claim it
                        for rg in res[mod]["scanned"]:
                            a_, b_ = (int(x, 16) for x in rg.split("-"))
                            if a_ >= first and b_ >= first and a_ >= lo:
                                continue
                            trimmed.append(rg if b_ < first or a_ < lo or a_ > hi
                                           else f"{a_:04X}-{first - 1:04X}")
                        res[mod]["scanned"] = trimmed
                        block_start[mod] = min(block_start[mod], first)
                        save(mod, first - 1)
                        active.remove(mod)
                        print(f"\n{mod:02X}: {run[mod]} requests in a row unanswered -> dropped at {first:04X}",
                              flush=True)
                    continue
                run[mod] = 0
                p = r[mod]
                if p[0] == 0x62 and len(p) >= 3:
                    got = (p[1] << 8) | p[2]
                    res[mod]["found"][f"{got:04X}"] = p[3:].hex()
                    found_here[mod] += 1
                    print(f"  {mod:02X} {got:04X} [{len(p) - 3}] {p[3:].hex(' ')}"
                          + ("" if got == did else f" (asked {did:04X})"), flush=True)
                elif p[0] == 0x7F and len(p) >= 3:
                    k = f"{p[2]:02X}"
                    res[mod]["nrc"][k] = res[mod]["nrc"].get(k, 0) + 1
            last_done = did
            if did % 256 == 255 or did == hi:
                for m in active:
                    save(m, did)
                el = time.monotonic() - t0
                done = did - lo + 1
                print(f"  .. {did:04X}  " + "  ".join(
                    f"{m:02X}: {found_here[m]} found, nrc={res[m]['nrc']}, silent={silent_here[m]}"
                    + ("" if m in active else " (dropped)") for m in mods)
                    + f"  {done / el:.0f} DID/s  eta {(hi - did) / (done / el) / 60:.1f} min", flush=True)
    finally:
        for m in active:  # Ctrl+C / error / normal end: keep everything answered so far
            if last_done >= block_start[m]:
                save(m, last_done)
            if last_done < hi and m not in stopped:
                stopped[m] = last_done + 1
    if stopped:
        for m, first in stopped.items():
            print(f"{m:02X}: incomplete. Resume with: --modules {m:02X} --range {first:04X}-{hi:04X}", flush=True)
        if all(m in stopped for m in mods):
            _say("Scan stopped. No replies. Is the ignition still on?")
        else:
            _say("Warning. One module stopped answering. The others finished.")
    print("done: " + ", ".join(f"{m:02X} {found_here[m]} DIDs, {silent_here[m]} silent" for m in mods)
          + f" in {lo:04X}-{hi:04X}; wrote " + ", ".join(str(paths[m]) for m in mods))
    if not stopped and len(mods) > 1:
        _say("Scan finished.")


def _directory_dids(found: dict) -> set:
    """DIDs a module lists in its own DID directory: DFxx pages are 256-bit
    MSB-first presence bitmaps of DIDs xx00-xxFF, and DFDF is the index of
    which pages are populated. Needs the DF pages in `found` (scan DF00-DFFF
    first). Directories are a guide, not ground truth: some modules answer
    DIDs they don't list, and list DIDs that need another session."""
    idx = bytes.fromhex(found["DFDF"]) if "DFDF" in found else None
    out = set()
    for k, v in found.items():
        if not k.startswith("DF") or k == "DFDF":
            continue
        hi = int(k[2:], 16)
        if idx is not None and len(idx) == 32 and not (idx[hi // 8] >> (7 - hi % 8)) & 1:
            continue
        b = bytes.fromhex(v)
        if len(b) != 32:
            continue
        out |= {hi * 256 + i for i in range(256) if (b[i // 8] >> (7 - i % 8)) & 1}
    return out


def _didscan_rescan_silent(bus, args):
    """Re-ask only the DIDs a previous didscan left unanswered ("silent" in
    reports/didscan-XX.json), typically with a longer --timeout. Modules are
    worked concurrently, each through its own list. A DID that now answers
    moves to "found" (positive) or the NRC histogram (negative) and leaves
    "silent"; a DID that is still silent stays listed. Saved every 64 rounds
    and on exit."""
    mods = [int(x, 16) for x in args.modules.split(",") if x.strip()]
    c = DiagClient(bus, args.addressing, timeout=args.timeout)
    paths, res, todo = {}, {}, {}
    for m in mods:
        paths[m] = REPORTS / f"didscan-{m:02X}.json"
        res[m] = json.loads(paths[m].read_text())
        if args.from_directory:
            have = set(res[m]["found"]) | set(res[m]["silent"])
            todo[m] = [f"{d:04X}" for d in sorted(_directory_dids(res[m]["found"])) if f"{d:04X}" not in have]
            res[m]["silent"] = sorted(set(res[m]["silent"]) | set(todo[m]), key=lambda x: int(x, 16))
        else:
            todo[m] = sorted(set(res[m]["silent"]), key=lambda x: int(x, 16))
    print(("reading directory-listed DIDs not read yet: " if args.from_directory else "rescanning silent DIDs: ") + ", ".join(f"{m:02X}={len(todo[m])}" for m in mods)
          + f" (timeout {args.timeout}s)", flush=True)
    still = {m: [] for m in mods}
    stats = {m: {"found": 0, "nrc": 0} for m in mods}
    run = {m: 0 for m in mods}
    i = 0

    def save():
        for m in mods:
            done = set(todo[m][:i]) - set(still[m])
            res[m]["silent"] = [d for d in res[m]["silent"] if d not in done]
            paths[m].write_text(json.dumps(res[m], indent=1))

    try:
        while True:
            batch = {m: todo[m][i] for m in mods if i < len(todo[m]) and run[m] < args.stop_after_silent}
            if not batch:
                break
            reqs = {m: bytes([0x22]) + bytes.fromhex(d) for m, d in batch.items()}
            r = c.request_multi(reqs) if len(reqs) > 1 else c.request(*reqs.values(), module=next(iter(reqs)))
            for m, d in batch.items():
                p = r.get(m)
                if not p:
                    still[m].append(d)
                    run[m] += 1
                    if run[m] == args.stop_after_silent:
                        print(f"\n{m:02X}: {run[m]} in a row unanswered -> stopped at {d}", flush=True)
                    continue
                run[m] = 0
                if p[0] == 0x62 and len(p) >= 3 and p[1:3].hex().upper() == d:
                    res[m]["found"][d] = p[3:].hex()
                    stats[m]["found"] += 1
                    print(f"  {m:02X} {d} [{len(p) - 3}] {p[3:].hex(' ')}", flush=True)
                elif p[0] == 0x7F and len(p) >= 3:
                    k = f"{p[2]:02X}"
                    res[m]["nrc"][k] = res[m]["nrc"].get(k, 0) + 1
                    stats[m]["nrc"] += 1
                else:
                    still[m].append(d)
            i += 1
            if i % 64 == 0:
                save()
                print(f"  .. {i} " + "  ".join(f"{m:02X}: +{stats[m]['found']} found, {stats[m]['nrc']} nrc, "
                                              f"{len(still[m])} still silent" for m in mods), flush=True)
    finally:
        # anything not reached (stopped module / Ctrl+C) stays silent
        for m in mods:
            for d in todo[m][i:]:
                if d not in still[m]:
                    still[m].append(d)
        save()
    print("done: " + ", ".join(f"{m:02X} +{stats[m]['found']} found, {stats[m]['nrc']} negative, "
                               f"{len(still[m])} still silent" for m in mods), flush=True)


def _load_cues(path):
    cues = []
    if path:
        for ln in Path(path).read_text().splitlines():
            ln = ln.strip()
            if ln and not ln.startswith("#"):
                sec, text = ln.split(None, 1)
                cues.append((float(sec), text))
    return cues


def _say(text):
    import shutil
    import subprocess
    if shutil.which("say"):
        subprocess.Popen(["say", text])
    print(f"\n>>> {text}\n", flush=True)


def cmd_didpoll(bus, args):
    if not args.modules:
        raise SystemExit("didpoll needs --modules")
    mod = int(args.modules.split(",")[0], 16)
    scan = json.loads((REPORTS / f"didscan-{mod:02X}.json").read_text())
    dids = [int(d, 16) for d, v in sorted(scan["found"].items()) if len(v) // 2 <= args.maxlen]
    print(f"polling {len(dids)} DIDs on {mod:02X}")
    cues = _load_cues(args.cues)
    c = DiagClient(bus, args.addressing, timeout=0.1)
    vpath = Path(args.out).with_suffix(".values.csv")
    if cues:
        _say("Rogue capture. Get ready. Starting in fifteen seconds.")
        time.sleep(15)
    with open(vpath, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["host_time_s", "module", "did", "raw"])
        t0 = time.monotonic()
        end = t0 + args.duration
        rounds = 0
        while time.monotonic() < end:
            for did in dids:
                now = time.monotonic() - t0
                while cues and cues[0][0] <= now:
                    _, text = cues.pop(0)
                    w.writerow([f"{now:.3f}", "CUE", "", text])
                    _say(text)
                if now >= args.duration:
                    break
                r = c.request(bytes([0x22, did >> 8, did & 0xFF]), module=mod)
                p = r.get(mod)
                if p and p[0] == 0x62 and len(p) >= 3 and ((p[1] << 8) | p[2]) == did:
                    w.writerow([f"{time.monotonic() - t0:.3f}", f"{mod:02X}", f"{did:04X}", p[3:].hex()])
            fh.flush()
            rounds += 1
    print(f"{rounds} rounds; wrote {vpath}")


def cmd_reqpoll(bus, args):
    reqs = []
    for ln in Path(args.requests).read_text().splitlines():
        ln = ln.split("#")[0].strip()
        if ln:
            m, r = ln.split()[:2]
            reqs.append((int(m, 16), bytes.fromhex(r)))
    for m, r in reqs:  # validate the whole list before touching the bus
        check_tx(args.addressing.physical(m), args.addressing.ext_for(m), bytes([len(r)]) + r)
    print(f"polling {len(reqs)} requests" + (" (modules concurrently)" if args.concurrent else ""))
    if args.concurrent:
        mods = {m for m, _ in reqs}
        if len(mods) > args.max_parallel:
            raise SystemExit(f"--concurrent polls at most --max-parallel {args.max_parallel} modules at once "
                             f"(list has {len(mods)}). 23 at once overloaded the OBD stub and wedged the adapter "
                             "(session 6). Split the list or raise --max-parallel deliberately.")
        return _reqpoll_concurrent(bus, args, reqs)
    cues = _load_cues(args.cues)
    c = DiagClient(bus, args.addressing, timeout=0.1)
    vpath = Path(args.out).with_suffix(".values.csv")
    with open(vpath, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["host_time_s", "module", "did", "raw"])
        t0 = time.monotonic()
        rounds = 0
        silent = 0
        while time.monotonic() - t0 < args.duration:
            for m, r in reqs:
                now = time.monotonic() - t0
                while cues and cues[0][0] <= now:
                    _, text = cues.pop(0)
                    w.writerow([f"{now:.3f}", "CUE", "", text])
                    _say(text)
                if now >= args.duration:
                    break
                p = c.request(r, module=m).get(m)
                silent = 0 if p else silent + 1
                hdr = len(r)  # positive reply echoes service+id: 41 PID / 62 DIDhi DIDlo
                if p and p[0] == r[0] + 0x40 and p[1:hdr] == r[1:]:
                    w.writerow([f"{time.monotonic() - t0:.3f}", f"{m:02X}", r.hex().upper(), p[hdr:].hex()])
                if silent >= args.stop_after_silent:
                    break
            fh.flush()
            if silent >= args.stop_after_silent:
                # nobody is answering (ignition off / bus asleep): stop instead of
                # transmitting into a dead bus, which can wedge the adapter
                msg = "No replies. Capture stopped."
                w.writerow([f"{time.monotonic() - t0:.3f}", "CUE", "", msg])
                print(f"  {silent} requests in a row unanswered at {now:.0f}s -> stopping", flush=True)
                _say(msg)
                cues = []  # drop the remaining time marks; they'd all be spoken at once
                break
            rounds += 1
            if rounds % 100 == 0:
                print(f"  {rounds} rounds, {now:.0f}s", flush=True)
        while cues:  # speak any final cue (e.g. "capture finished")
            _, text = cues.pop(0)
            w.writerow([f"{time.monotonic() - t0:.3f}", "CUE", "", text])
            _say(text)
    print(f"{rounds} rounds; wrote {vpath}")


def _reqpoll_concurrent(bus, args, reqs):
    """reqpoll with an independent request pipeline per module.

    Every module has at most one request outstanding and moves to its next
    request as soon as its own reply (or timeout) arrives, so a slow or
    partly silent module never holds up the others, and the total rate is the
    sum of the modules' own rates (each ECU answers ~100 requests/s). Each
    module cycles through its own share of the list, so short lists are polled
    more often than long ones. After a timeout, that module alone pauses 0.3 s
    and discards anything it still sends, so a late reply can't be taken as the
    answer to its next request. Output format is identical to plain reqpoll.
    Stops when every module has left --stop-after-silent requests in a row
    unanswered (ignition off)."""
    queues: dict[int, list[bytes]] = {}
    for m, r in reqs:
        queues.setdefault(m, []).append(r)
    mods = list(queues)
    pos = {m: 0 for m in mods}
    laps = {m: 0 for m in mods}
    silent = {m: 0 for m in mods}
    out = {m: None for m in mods}         # (request, deadline) while waiting
    pause = {m: 0.0 for m in mods}        # monotonic time until which m is drained
    # optional per-module request-rate caps ("15:80,17:40,default:15", requests/s): bounds the
    # total bus load when many modules run at once (24 uncapped pipelines would ask ~2,400 req/s)
    caps = {}
    for item in (args.module_rates or "").split(","):
        if ":" in item:
            k, v = item.split(":")
            caps[k.strip().upper()] = float(v)
    rate = {m: caps.get(f"{m:02X}", caps.get("DEFAULT", 0.0)) for m in mods}
    next_ok = {m: 0.0 for m in mods}
    if caps:
        print("  rate caps (req/s): " + ", ".join(f"{m:02X}={rate[m]:g}" for m in mods if rate[m]), flush=True)
    cues = _load_cues(args.cues)
    c = DiagClient(bus, args.addressing, timeout=0.1)
    a = args.addressing
    reasm = IsoTpReassembler()
    vpath = Path(args.out).with_suffix(".values.csv")
    stopfile = Path(args.out).with_suffix(".stop")  # `touch` it to end the capture cleanly
    longest = max(mods, key=lambda m: len(queues[m]))
    print("  per module: " + ", ".join(f"{m:02X}={len(q)}" for m, q in queues.items()), flush=True)

    def advance(m):
        out[m] = None
        pos[m] += 1
        if pos[m] == len(queues[m]):
            pos[m] = 0
            laps[m] += 1
            if m == longest and laps[m] % 5 == 0:
                print(f"  {laps[m]} rounds of {m:02X}, {time.monotonic() - t0:.0f}s", flush=True)

    with open(vpath, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["host_time_s", "module", "did", "raw"])
        t0 = time.monotonic()
        last_flush = t0
        while True:
            mono = time.monotonic()
            now = mono - t0
            while cues and cues[0][0] <= now:
                _, text = cues.pop(0)
                w.writerow([f"{now:.3f}", "CUE", "", text])
                _say(text)
            if stopfile.exists() and args.duration > now:  # graceful stop on request
                args.duration = now
                print(f"  stop file seen at {now:.0f}s -> draining and closing", flush=True)
            draining = now >= args.duration
            if draining and (all(o is None for o in out.values()) or now >= args.duration + 2.0):
                # Stop only once every module's outstanding request has been answered (or after
                # a 2 s grace): closing the adapter with requests and multi-frame replies still in
                # flight wedged its firmware on the next open (session 5/6).
                break
            for m in mods:  # launch the next request of every idle module
                if not draining and out[m] is None and mono >= pause[m] and mono >= next_ok[m]:
                    r = queues[m][pos[m]]
                    try:
                        c._send_sf(a.physical(m), r, a.ext_for(m))
                    except RuntimeError as e:  # adapter refused (bus off / asleep)
                        print(f"adapter error at {now:.0f}s: {e}", flush=True)
                        pause[m] = mono + 0.5
                        silent[m] += 1
                        continue
                    out[m] = (r, mono + 0.1)
                    if rate[m] > 0:
                        next_ok[m] = mono + 1.0 / rate[m]
            # handle every frame already waiting (not just one per loop): with many modules, one
            # frame per iteration let replies queue up past their 0.1 s window (session-6 starvation)
            frames, f = [], bus.recv(0.005)
            while f is not None and len(frames) < 256:
                frames.append(f)
                f = bus.recv(0.0005)
            mono = time.monotonic()
            for f in frames:
                src = a.responder_of(f)
                if src in out and out[src] is not None and mono >= pause[src]:
                    r, dl = out[src]
                    if f.data and f.data[0] >> 4 == 1:  # first frame -> flow control
                        bus.send(a.flow_control_id(src), bytes([0x30, 0, 0]) + bytes([REQ_PAD] * 5),
                                 a.ext_for(src))
                        out[src] = (r, max(dl, mono + 1.0))
                    msg = reasm.feed(f)
                    if msg is not None and msg.payload:
                        p = msg.payload
                        hdr = len(r)
                        if p[0] == 0x7F and len(p) >= 3 and p[2] == 0x78:  # response pending
                            out[src] = (r, mono + 5.0)
                        elif p[0] == r[0] + 0x40 and p[1:hdr] != r[1:]:
                            pass  # positive answer to an earlier request: keep waiting
                        elif p[0] == 0x7F or p[0] == r[0] + 0x40:
                            silent[src] = 0
                            if p[0] == r[0] + 0x40:
                                w.writerow([f"{mono - t0:.3f}", f"{src:02X}", r.hex().upper(), p[hdr:].hex()])
                            advance(src)
            for m in mods:  # timeouts
                if out[m] is not None and mono > out[m][1]:
                    if draining:
                        out[m] = None
                        continue
                    silent[m] += 1
                    pause[m] = mono + 0.3
                    advance(m)
            if mono - last_flush > 1.0:
                fh.flush()
                last_flush = mono
            if all(s >= args.stop_after_silent for s in silent.values()):
                msg = "No replies. Capture stopped."
                w.writerow([f"{now:.3f}", "CUE", "", msg])
                print(f"  every module silent for {args.stop_after_silent} requests at {now:.0f}s -> stopping",
                      flush=True)
                _say(msg)
                cues = []
                break
        # an early stop (stop file / time limit) must not read out every future time mark at once
        end = time.monotonic() - t0
        cues = [c for c in cues if c[0] <= end + 0.5]
        while cues:
            _, text = cues.pop(0)
            w.writerow([f"{time.monotonic() - t0:.3f}", "CUE", "", text])
            _say(text)
    print("rounds per module: " + ", ".join(f"{m:02X}={laps[m]}" for m in mods) + f"; wrote {vpath}")


def cmd_sweep11(bus, args):
    found = {}
    probes = [bytes([0x22, 0xF1, 0x90]), bytes([0x01, 0x00])]
    others = set()
    for req in range(0x700, 0x7E8):
        if req == 0x7DF:
            continue
        for probe in probes:
            data = bytes([len(probe)]) + probe
            bus.send(req, data + bytes([REQ_PAD]) * (8 - len(data)), False)
            deadline = time.monotonic() + args.timeout
            while time.monotonic() < deadline:
                f = bus.recv(0.02)
                if f is None or f.direction != "Rx":
                    continue
                if f.ext or not (0x700 <= f.arb_id <= 0x7FF):
                    others.add(f.id_str)
                    continue
                if f.data and f.data[0] >> 4 == 1:  # multi-frame reply: flow control on the request ID
                    bus.send(req, bytes([0x30, 0, 0]) + bytes([REQ_PAD] * 5), False)
                found.setdefault(f"{req:03X}", []).append(
                    {"probe": probe.hex(), "resp_id": f.id_str, "data": f.data.hex(" ")})
                print(f"  {req:03X} <- {probe.hex(' ')}: {f.id_str} {f.data.hex(' ')}", flush=True)
        if req % 0x20 == 0x1F:
            print(f"  ... swept to {req:03X}, {len(found)} request IDs answered", flush=True)
    print(f"\n{len(found)} request IDs answered: {', '.join(found)}")
    print(f"non-11-bit-diag IDs seen: {sorted(others)}")
    out = REPORTS / "module-sweep-11bit.json"
    out.write_text(json.dumps({"responders": found, "other_ids": sorted(others)}, indent=2))
    print(f"wrote {out}")


def cmd_poll(bus, args):
    """Functional request per PID (reaches modules that refuse physical 01,
    e.g. the Rogue's TCM); stops waiting once every module that supports
    the PID has replied."""
    sup = json.loads((REPORTS / "pid-support.json").read_text())
    who = {}
    for m, d in sup.items():
        for p in d["service01"]:
            pid = int(p, 16)
            if pid % 0x20 and pid not in (0x01, 0x03, 0x13, 0x1C, 0x51, 0x63):
                who.setdefault(pid, set()).add(int(m, 16))
    c = DiagClient(bus, args.addressing)
    vpath = Path(args.out).with_suffix(".values.csv")
    with open(vpath, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["host_time_s", "module", "pid", "name", "value", "unit", "raw"])
        end = time.monotonic() + args.duration
        t0 = time.monotonic()
        rounds = 0
        while time.monotonic() < end:
            for pid, mods in sorted(who.items()):
                if time.monotonic() >= end:
                    break
                r = c.request(bytes([0x01, pid]), expect=mods)
                for mod, p in sorted(r.items()):
                    if p[0] == 0x41 and len(p) > 2 and p[1] == pid:
                        name, unit, v = decode_pid(pid, p[2:])
                        w.writerow([f"{time.monotonic() - t0:.3f}", f"{mod:02X}", f"{pid:02X}", name, v,
                                    unit, p[2:].hex()])
            fh.flush()
            rounds += 1
            if rounds % 10 == 0:
                print(f"  {rounds} rounds, {end - time.monotonic():.0f}s left", flush=True)
    print(f"{rounds} rounds; wrote {vpath}")


# =========================================================================== simulator

class SimBus:
    """Tiny simulated Rogue for testing tools without hardware. Responds like
    the 2026 Rogue did in session 1 (modules 0x15 and 0x18, AA padding)."""

    def __init__(self, log=None):
        self.q: list[Frame] = []
        self.t = 0.0
        self.log = log
        self.listen_only = False
        self.data = {
            0x15: {0x00: "BE3DA813", 0x20: "901FE011", 0x40: "40000000", 0x0C: "12F8", 0x05: "5A"},
            0x18: {0x00: "98188003", 0x20: "80000001", 0x40: "00000000", 0x0C: "12B3", 0x05: "58"},
        }
        self.data[0x2D] = {}
        self.vin = b"5N1BT3BB0TC000000"
        self.pairs: dict[int, int] = {}

    def _emit(self, arb, data, d="Rx", ext=True):
        self.t += 0.001
        f = Frame(self.t, arb, ext, bytes(data), d)
        if self.log:
            self.log.write(f)
        if d == "Rx":
            self.q.append(f)

    def _reply(self, mod, payload):
        arb = 0x18DAF100 | mod
        if len(payload) <= 7:
            self._emit(arb, bytes([len(payload)]) + payload + b"\xAA" * (7 - len(payload)))
        else:
            self._emit(arb, bytes([0x10, len(payload)]) + payload[:6])
            self._pending = (mod, payload[6:])

    def _send11(self, arb_id, data):
        """11-bit OEM pair: answer on the paired response id (single frames only)."""
        resp = self.pairs.get(arb_id)
        if resp is None or data[0] >> 4 != 0:
            return
        p = data[1:1 + (data[0] & 0xF)]
        if p[0] == 0x22:
            r = bytes([0x62]) + p[1:3] + (b"SIM" + bytes([arb_id & 0xFF]) if p[1] == 0xF1 else b"\x00")
        else:
            r = bytes([0x7F, p[0], 0x11])
        self._emit(resp, bytes([len(r)]) + r + b"\xFF" * (7 - len(r)), ext=False)

    def send(self, arb_id, data, ext=True):
        check_tx(arb_id, ext, data)
        self._emit(arb_id, data, "Tx", ext=ext)
        if not ext and arb_id in self.pairs:
            return self._send11(arb_id, data)
        a = diag_addr(arb_id, ext)
        if a is None:
            return
        if data[0] >> 4 == 3 and getattr(self, "_pending", None):
            mod, rest = self._pending
            seq = 1
            while rest:
                chunk = rest[:7]
                self._emit(0x18DAF100 | mod, bytes([0x20 | seq]) + chunk + b"\xAA" * (7 - len(chunk)))
                rest, seq = rest[7:], (seq + 1) & 0xF
            self._pending = None
            return
        n = data[0] & 0xF
        p = data[1:1 + n]
        mods = list(self.data) if a[0] == "func" else [a[1]]
        for mod in mods:
            if mod not in self.data:
                continue
            if p[0] == 0x01:
                v = self.data[mod].get(p[1])
                if v is not None:
                    self._reply(mod, bytes([0x41, p[1]]) + bytes.fromhex(v))
            elif p[0] == 0x09 and p[1] == 0x00:
                self._reply(mod, bytes.fromhex("4900") + bytes.fromhex("55400000" if mod == 0x15 else "14000000"))
            elif p[0] == 0x09 and p[1] == 0x02:
                self._reply(mod, bytes([0x49, 0x02, 0x01]) + self.vin)
            elif p[0] == 0x22 and p[1:3] == b"\xF1\x90":
                self._reply(mod, bytes([0x62, 0xF1, 0x90]) + self.vin)
            elif p[0] == 0x22 and p[1] == 0xF1:
                self._reply(mod, bytes([0x62]) + p[1:3] + b"SIM" + bytes([mod]))
            elif p[0] in (0x03, 0x07, 0x0A):
                self._reply(mod, bytes([p[0] + 0x40, 0x00]))
            elif a[0] == "phys":
                self._reply(mod, bytes([0x7F, p[0], 0x11]))

    def recv(self, timeout=0.1):
        return self.q.pop(0) if self.q else None

    def close(self):
        if self.log:
            self.log.close()


# =========================================================================== ready

IDENT_PREF = ["F187", "F195", "F18A", "F191", "F180", "F182", "F188", "F194", "F197"]


def next_log_number(logdir: Path) -> int:
    nums = [int(m.group(1)) for f in logdir.glob("*") if (m := re.match(r"(\d+)", f.name))]
    return max(nums, default=0) + 1


def cmd_ready(bus, args):
    """Fast, complete start-of-session check (~5-10 s):
    1. ACK-only window (no transmit) to catch wake frames / foreign testers.
    2. One identification read per known module (all modules ever found),
       compared with the stored identity: proves the link, the ignition state
       and that no ECU was swapped or reflashed since discovery.
    3. OBD 01 01 (MIL + stored-DTC count) on the 29-bit ECUs.
    Anything that doesn't match is printed with the command that refreshes it,
    so a fast start never silently skips a change in the car."""
    t_start = time.monotonic()
    # 1. passive window: transmit nothing, ACK whatever arrives
    seen = {}
    end = time.monotonic() + args.passive
    while time.monotonic() < end:
        f = bus.recv(0.05)
        if f is not None and f.direction == "Rx":
            seen[f.id_str] = seen.get(f.id_str, 0) + 1
    # 2. identity of every known module
    ident = json.loads((REPORTS / "module-dids.json").read_text()) if (REPORTS / "module-dids.json").exists() else {}
    ref = {}  # module -> [(did, stored reply)]: part number + software version when both exist
    for mod, dids in ident.items():
        pos = [(d, dids[d]["reply"]) for d in IDENT_PREF + sorted(dids)
               if d in dids and dids[d].get("reply", "").startswith("62") and d != "F190"]
        seen_d, pick = set(), []
        for d, r in pos:
            if d not in seen_d:
                seen_d.add(d)
                pick.append((d, r))
        ids = [x for x in pick if x[0] in ("F187", "F195")] or pick[:1]
        if ids:
            ref[mod] = ids
    c = DiagClient(bus, args.addressing, timeout=args.timeout)
    results, silent_run = {}, 0
    for mod, checks in sorted(ref.items(), key=lambda kv: (len(kv[0]), kv[0])):
        m = int(mod, 16)
        if m > 0xFF and m not in args.addressing.pairs:
            results[mod] = ("skip", checks[0][0], "no 11-bit pair (run with --pairs)")
            continue
        status, notes = "ok", []
        for did, want in checks:
            got = c.request(bytes([0x22]) + bytes.fromhex(did), module=m).get(m)
            if got is None:
                status = "silent" if status == "ok" else status
                notes.append(f"{did} no reply")
                break
            if got.hex() != want:
                status = "changed"
                notes.append(f"{did} stored {want} now {got.hex()}")
        results[mod] = (status, "+".join(d for d, _ in checks), "; ".join(notes))
        if status == "silent":
            silent_run += 1
            if silent_run >= 4 and not any(v[0] in ("ok", "changed") for v in results.values()):
                break  # nothing answers: ignition off or adapter frozen; stop transmitting
        else:
            silent_run = 0
    # 3. MIL / DTC count
    mil = {}
    answered = [k for k, v in results.items() if v[0] in ("ok", "changed")]
    if answered:
        # OBD2 on this car is 29-bit only (7DF is ignored) and the TCM answers
        # service 01 only functionally: one 18DB33F1 request reaches both.
        c29 = DiagClient(bus, Addressing(29), timeout=max(args.timeout, 0.3))
        r = c29.request(bytes([0x01, 0x01]), module=None, expect={0x15, 0x18})
        for mod, pl in r.items():
            if pl[0] == 0x41 and len(pl) >= 3:
                mil[f"{mod:02X}"] = {"mil_on": bool(pl[2] & 0x80), "dtc_count": pl[2] & 0x7F}
        for want in ("15", "18"):
            if want not in mil:
                mil[want] = {"mil_on": None, "dtc_count": None, "note": "no 01 01 reply"}
    ok = [k for k, v in results.items() if v[0] == "ok"]
    changed = [k for k, v in results.items() if v[0] == "changed"]
    silent = [k for k, v in results.items() if v[0] == "silent"]
    nxt = next_log_number(ROOT / "logs")
    report = {"time": datetime.now(timezone.utc).isoformat(), "passive_ids": seen,
              "modules": {k: {"status": v[0], "did": v[1], "note": v[2]} for k, v in results.items()},
              "unchecked": sorted(set(ref) - set(results)), "mil": mil, "next_log": nxt,
              "elapsed_s": round(time.monotonic() - t_start, 2)}
    (REPORTS / "ready-latest.json").write_text(json.dumps(report, indent=1))
    print(f"passive {args.passive:.0f}s: {sum(seen.values())} frames {sorted(seen) or ''}")
    for k, v in results.items():
        print(f"  {k:>4} {v[0]:<8} {v[1]} {v[2]}")
    for k, v in sorted(mil.items()):
        if v["mil_on"] is None:
            print(f"  OBD {k}: no reply to 01 01")
        else:
            print(f"  OBD {k}: MIL {'ON' if v['mil_on'] else 'off'}, {v['dtc_count']} stored DTC(s)")
    print(f"{len(ok)}/{len(ref)} modules verified, {len(changed)} changed, {len(silent)} silent, "
          f"{len(report['unchecked'])} unchecked; next log number {nxt:02d}; {report['elapsed_s']} s")
    if not answered:
        msg = ("No module answered. If the ignition is on, unplug and replug the adapter. "
               "If it is off, switch it on and run ready again.")
        verdict = "Not ready. No module answered."
    elif changed or silent or report["unchecked"]:
        msg = ("Some modules differ from the stored map: " + ", ".join(changed + silent + report["unchecked"])
               + ". Changed: re-run dids for them. Silent: they may sleep with the engine off, or need didscan again.")
        verdict = f"Rogue ready with warnings. {len(ok)} of {len(ref)} modules verified."
    else:
        msg = "All modules match the stored map."
        verdict = f"Rogue ready. All {len(ok)} modules verified."
    if seen:
        verdict += " Bus traffic seen before transmitting; check the log."
    if any(v["mil_on"] or v["dtc_count"] for v in mil.values()):
        verdict += " Engine light or stored codes present."
    print(msg)
    print(verdict)
    _say(verdict)


# =========================================================================== main

def mode_name(args):
    if args.cmd != "listen":
        return "normal (read requests only)"
    return "normal, ACK-only, transmit disabled" if args.ack else "listen-only (no ACK)"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["ready", "listen", "pids", "info", "dtc", "sweep", "sweep11", "dids", "didscan", "didpoll", "reqpoll", "poll"])
    ap.add_argument("duration", nargs="?", type=float, default=60.0)
    ap.add_argument("--bitrate", type=int, default=500_000)
    ap.add_argument("--addr11", action="store_true", help="use 11-bit 7DF/7E0 addressing")
    ap.add_argument("--timeout", type=float, default=0.15, help="per-request reply window (sweep)")
    ap.add_argument("--out", help="raw log CSV (default logs/<timestamp>-<cmd>.csv)")
    ap.add_argument("--pairs", help="11-bit request/response pairs from a sweep11 JSON "
                                    "(then --modules are request IDs, e.g. 743,745)")
    ap.add_argument("--modules", help="hex module addresses (dids default: 12,15,17,18,2D,D4; "
                    "didscan: required, several = concurrent scan)")
    ap.add_argument("--requests", help="reqpoll: request list file")
    ap.add_argument("--module-rates", help='reqpoll --concurrent: per-module request-rate caps, e.g. "15:80,17:40,default:15" (requests/s)')
    ap.add_argument("--max-parallel", type=int, default=8, help="reqpoll --concurrent: refuse lists spanning more modules than this (default 8)")
    ap.add_argument("--concurrent", action="store_true", help="reqpoll: poll the modules in parallel, one request outstanding per module")
    ap.add_argument("--cues", help="didpoll: cue script (SECONDS text per line)")
    ap.add_argument("--maxlen", type=int, default=8, help="didpoll: skip DIDs with longer values")
    ap.add_argument("--range", default="0000-FFFF", help="didscan: hex DID range START-END")
    ap.add_argument("--from-directory", action="store_true", help="didscan: read the DIDs a module lists in its DFxx directory that weren't read yet (scan DF00-DFFF first)")
    ap.add_argument("--rescan-silent", action="store_true", help="didscan: re-ask only the DIDs a previous scan left unanswered (use a longer --timeout)")
    ap.add_argument("--dids", help="dids: comma-separated hex DIDs (default: identification DIDs)")
    ap.add_argument("--stop-after-silent", type=int, default=40, help="reqpoll/didscan: stop after N requests in a row get no reply (ignition off); default 40")
    ap.add_argument("--ack", action="store_true",
                    help="listen: normal mode (ACK frames) with transmit disabled, instead of listen-only")
    ap.add_argument("--passive", type=float, default=3.0, help="ready: seconds of ACK-only listening before any transmit")
    ap.add_argument("--no-one-shot", action="store_true",
                    help="disable adapter one-shot mode. By default every transmitting command sends each "
                         "frame once: if nobody ACKs it (vehicle asleep) it is dropped instead of being "
                         "retransmitted forever, which has wedged the adapter firmware")
    ap.add_argument("--sim", action="store_true", help="simulated vehicle, no hardware")
    args = ap.parse_args()
    pairs = None
    if args.pairs:
        sw = json.loads(Path(args.pairs).read_text())["responders"]
        pairs = {int(r, 16): int(v[0]["resp_id"], 16) for r, v in sw.items()}
    args.addressing = Addressing(11 if (args.addr11 or pairs) else 29, pairs=pairs)
    if args.cmd == "ready" and not args.pairs and DEFAULT_PAIRS.exists():
        args.pairs = str(DEFAULT_PAIRS)
        sw = json.loads(DEFAULT_PAIRS.read_text())["responders"]
        pairs = {int(r, 16): int(v[0]["resp_id"], 16) for r, v in sw.items()}
        args.addressing = Addressing(11, pairs=pairs)
    if args.cmd == "ready":
        args.timeout = 0.25 if args.timeout == 0.15 else args.timeout
    if not args.out:
        args.out = str(ROOT / "logs" / f"{datetime.now():%Y%m%d-%H%M%S}-{args.cmd}.csv")
    elif args.out.startswith("auto:"):
        # auto:NAME -> logs/NN-NAME.csv with the next free number
        args.out = str(ROOT / "logs" / f"{next_log_number(ROOT / 'logs'):02d}-{args.out[5:]}.csv")
    hdr = [f"tool: obd_scan.py {' '.join(sys.argv[1:])}",
           f"started: {datetime.now(timezone.utc).isoformat()}",
           f"bitrate: {args.bitrate}", f"mode: {mode_name(args)}",
           "timestamps: adapter hardware clock (us), relative to first frame",
           "sim: yes" if args.sim else "sim: no"]
    if args.sim:
        global REPORTS
        REPORTS = Path(args.out).parent
    log = CsvLogWriter(args.out, hdr)
    if args.sim:
        bus = SimBus(log)
        bus.pairs = dict(args.addressing.pairs)
    else:
        passive = args.cmd == "listen"
        bus = GsUsbBus(args.bitrate, listen_only=passive and not args.ack, log=log,
                       tx_enabled=not passive, one_shot=not passive and not args.no_one_shot)
    print(f"logging to {args.out}")
    try:
        {"ready": cmd_ready, "listen": cmd_listen, "pids": cmd_pids, "info": cmd_info, "dtc": cmd_dtc,
         "sweep": cmd_sweep, "sweep11": cmd_sweep11, "dids": cmd_dids, "didscan": cmd_didscan, "didpoll": cmd_didpoll, "reqpoll": cmd_reqpoll, "poll": cmd_poll}[args.cmd](bus, args)
    except KeyboardInterrupt:
        print("interrupted")
    finally:
        bus.close()


if __name__ == "__main__":
    main()
