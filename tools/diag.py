"""Diagnostic protocol knowledge: ISO-TP, OBD2 (SAE J1979) and UDS (ISO 14229).

Usage as a script: annotate every diagnostic frame in a log.

    python tools/diag.py logs/01-obd-pid-scan.csv

It reassembles ISO-TP messages, names the service, decodes PID-support
bitmaps and the common PIDs, and lists who requested what from whom.
"""
from __future__ import annotations

import sys
from collections import defaultdict
from dataclasses import dataclass

# ----------------------------------------------------------------- OBD2 service 01 PIDs
# pid: (name, unit, nbytes, formula(bytes) -> value)
def _u16(b): return (b[0] << 8) | b[1]

PIDS = {
    0x01: ("Monitor status since DTCs cleared", "bitfield", 4, lambda b: b.hex()),
    0x03: ("Fuel system status", "enum", 2, lambda b: b.hex()),
    0x04: ("Calculated engine load", "%", 1, lambda b: b[0] * 100 / 255),
    0x05: ("Engine coolant temperature", "degC", 1, lambda b: b[0] - 40),
    0x06: ("Short term fuel trim bank 1", "%", 1, lambda b: b[0] * 100 / 128 - 100),
    0x07: ("Long term fuel trim bank 1", "%", 1, lambda b: b[0] * 100 / 128 - 100),
    0x0B: ("Intake manifold absolute pressure", "kPa", 1, lambda b: b[0]),
    0x0C: ("Engine speed", "rpm", 2, lambda b: _u16(b) / 4),
    0x0D: ("Vehicle speed", "km/h", 1, lambda b: b[0]),
    0x0E: ("Timing advance", "deg", 1, lambda b: b[0] / 2 - 64),
    0x0F: ("Intake air temperature", "degC", 1, lambda b: b[0] - 40),
    0x10: ("MAF air flow rate", "g/s", 2, lambda b: _u16(b) / 100),
    0x11: ("Throttle position", "%", 1, lambda b: b[0] * 100 / 255),
    0x13: ("O2 sensors present (2 banks)", "bitfield", 1, lambda b: f"{b[0]:08b}"),
    0x15: ("O2 sensor 2 voltage / STFT", "V,%", 2, lambda b: (b[0] / 200, b[1] * 100 / 128 - 100)),
    0x1C: ("OBD standard", "enum", 1, lambda b: b[0]),
    0x1F: ("Run time since engine start", "s", 2, _u16),
    0x21: ("Distance with MIL on", "km", 2, _u16),
    0x24: ("O2 sensor 1 lambda / voltage", "ratio,V", 4, lambda b: (_u16(b[:2]) * 2 / 65536, _u16(b[2:]) * 8 / 65536)),
    0x2C: ("Commanded EGR", "%", 1, lambda b: b[0] * 100 / 255),
    0x2D: ("EGR error", "%", 1, lambda b: b[0] * 100 / 128 - 100),
    0x2E: ("Commanded evaporative purge", "%", 1, lambda b: b[0] * 100 / 255),
    0x2F: ("Fuel tank level input", "%", 1, lambda b: b[0] * 100 / 255),
    0x30: ("Warm-ups since codes cleared", "count", 1, lambda b: b[0]),
    0x31: ("Distance since codes cleared", "km", 2, _u16),
    0x32: ("Evap system vapor pressure", "Pa", 2, lambda b: int.from_bytes(b, "big", signed=True) / 4),
    0x33: ("Absolute barometric pressure", "kPa", 1, lambda b: b[0]),
    0x3C: ("Catalyst temperature B1S1", "degC", 2, lambda b: _u16(b) / 10 - 40),
    0x42: ("Control module voltage", "V", 2, lambda b: _u16(b) / 1000),
    0x43: ("Absolute load value", "%", 2, lambda b: _u16(b) * 100 / 255),
    0x44: ("Commanded air-fuel equivalence ratio", "ratio", 2, lambda b: _u16(b) * 2 / 65536),
    0x45: ("Relative throttle position", "%", 1, lambda b: b[0] * 100 / 255),
    0x46: ("Ambient air temperature", "degC", 1, lambda b: b[0] - 40),
    0x47: ("Absolute throttle position B", "%", 1, lambda b: b[0] * 100 / 255),
    0x49: ("Accelerator pedal position D", "%", 1, lambda b: b[0] * 100 / 255),
    0x4A: ("Accelerator pedal position E", "%", 1, lambda b: b[0] * 100 / 255),
    0x4C: ("Commanded throttle actuator", "%", 1, lambda b: b[0] * 100 / 255),
    0x4D: ("Time run with MIL on", "min", 2, _u16),
    0x4E: ("Time since codes cleared", "min", 2, _u16),
    0x51: ("Fuel type", "enum", 1, lambda b: b[0]),
    0x5C: ("Engine oil temperature", "degC", 1, lambda b: b[0] - 40),
    0x5E: ("Engine fuel rate", "L/h", 2, lambda b: _u16(b) / 20),
    0x61: ("Driver's demand engine torque", "%", 1, lambda b: b[0] - 125),
    0x62: ("Actual engine torque", "%", 1, lambda b: b[0] - 125),
    0x63: ("Engine reference torque", "Nm", 2, _u16),
    0x41: ("Monitor status this drive cycle", "bitfield", 4, lambda b: b.hex()),
    0x68: ("Intake air temp sensors (support, B1S1, B1S2, ...)", "degC", 7,
           lambda b: {"support": f"{b[0]:08b}", **{f"s{i}": b[i] - 40 for i in range(1, 7) if b[0] & (1 << (i - 1))}}),
    0x6B: ("EGR temperature (support, A1, ...)", "degC", 5,
           lambda b: {"support": f"{b[0]:08b}", **{f"s{i}": b[i] - 40 for i in range(1, 5) if b[0] & (1 << (i - 1))}}),
    0x6C: ("Commanded throttle actuator / relative position", "%", 5,
           lambda b: {"support": f"{b[0]:08b}", "cmd_A": b[1] * 100 / 255, "rel_A": b[2] * 100 / 255}),
    0x6D: ("Fuel pressure control: commanded / actual rail", "kPa", 11,
           lambda b: {"support": f"{b[0]:08b}", "commanded": _u16(b[1:3]) * 10, "actual": _u16(b[3:5]) * 10}),
    0x71: ("Variable geometry turbo control (raw)", "raw", 6, lambda b: b.hex(" ")),
    0x8E: ("Engine friction percent torque", "%", 1, lambda b: b[0] - 125),
    0x9D: ("Engine / vehicle fuel rate", "g/s", 4, lambda b: (_u16(b[:2]) * 0.02, _u16(b[2:]) * 0.02)),
    0x9E: ("Engine exhaust flow rate", "kg/h", 2, lambda b: _u16(b) * 0.2),
    0xA6: ("Odometer", "km", 4, lambda b: int.from_bytes(b, "big") / 10),
}

# Service 09 info types
INFOTYPES = {0x00: "Supported infotypes", 0x02: "VIN", 0x04: "Calibration ID (CALID)",
             0x06: "Calibration verification number (CVN)", 0x08: "In-use performance tracking",
             0x0A: "ECU name", 0x0B: "In-use performance tracking (compression)",
             0x0D: "ESN"}

SERVICES = {
    0x01: "OBD show current data", 0x02: "OBD freeze frame", 0x03: "OBD stored DTCs",
    0x04: "OBD CLEAR DTCs", 0x06: "OBD monitor results", 0x07: "OBD pending DTCs",
    0x09: "OBD vehicle info", 0x0A: "OBD permanent DTCs",
    0x10: "UDS DiagnosticSessionControl", 0x11: "UDS ECUReset", 0x14: "UDS ClearDTCInfo",
    0x19: "UDS ReadDTCInformation", 0x22: "UDS ReadDataByIdentifier",
    0x23: "UDS ReadMemoryByAddress", 0x27: "UDS SecurityAccess", 0x28: "UDS CommunicationControl",
    0x2E: "UDS WriteDataByIdentifier", 0x2F: "UDS IOControl", 0x31: "UDS RoutineControl",
    0x3E: "UDS TesterPresent", 0x85: "UDS ControlDTCSetting",
}

NRC = {0x10: "generalReject", 0x11: "serviceNotSupported", 0x12: "subFunctionNotSupported",
       0x13: "incorrectMessageLength", 0x14: "responseTooLong", 0x22: "conditionsNotCorrect",
       0x24: "requestSequenceError", 0x31: "requestOutOfRange", 0x33: "securityAccessDenied",
       0x78: "responsePending", 0x7E: "subFunctionNotSupportedInActiveSession",
       0x7F: "serviceNotSupportedInActiveSession"}

# Well-known UDS DIDs (ISO 14229-1 Annex C)
DIDS = {0xF186: "Active diagnostic session", 0xF187: "Spare part number",
        0xF188: "ECU software number", 0xF18A: "System supplier ID", 0xF18C: "ECU serial number",
        0xF190: "VIN", 0xF191: "ECU hardware number", 0xF192: "Supplier HW number",
        0xF194: "Supplier SW number", 0xF195: "Supplier SW version", 0xF197: "System name",
        0xF19E: "ODX file ID", 0xF1A0: "Vehicle manufacturer specific"}


def decode_bitmap(base: int, bm: bytes) -> list[int]:
    """PID-support bitmap (01 00, 01 20, ..., 09 00): MSB of byte 0 = base+1."""
    out = []
    for i, byte in enumerate(bm):
        for bit in range(8):
            if byte & (0x80 >> bit):
                out.append(base + i * 8 + bit + 1)
    return out


def decode_pid(pid: int, b: bytes):
    if pid % 0x20 == 0:
        return ("Supported PIDs", "list", [f"{p:02X}" for p in decode_bitmap(pid, b[:4])])
    if pid in PIDS:
        name, unit, n, fn = PIDS[pid]
        try:
            return (name, unit, fn(b[:n]))
        except Exception:
            return (name, unit, b.hex())
    return (f"PID {pid:02X}", "raw", b.hex(" "))


def describe_payload(payload: bytes) -> str:
    """Human description of a reassembled diagnostic request or response."""
    if not payload:
        return ""
    sid = payload[0]
    if sid == 0x7F and len(payload) >= 3:
        return f"NEGATIVE to {SERVICES.get(payload[1], hex(payload[1]))}: {NRC.get(payload[2], hex(payload[2]))}"
    if sid >= 0x40 and (sid - 0x40) in SERVICES:
        req = sid - 0x40
        if req == 0x01 and len(payload) >= 2:
            name, unit, val = decode_pid(payload[1], payload[2:])
            return f"resp 01 PID {payload[1]:02X} {name} = {val} {unit}"
        if req == 0x09 and len(payload) >= 2:
            it = payload[1]
            body = payload[2:]
            if it == 0x00:
                return f"resp 09 supported infotypes {[f'{p:02X}' for p in decode_bitmap(0, body[:4])]}"
            txt = bytes(c for c in body[1:] if 32 <= c < 127).decode()
            return f"resp 09 {INFOTYPES.get(it, hex(it))}: n={body[:1].hex()} {txt!r} raw={body.hex()}"
        if req == 0x22 and len(payload) >= 3:
            did = (payload[1] << 8) | payload[2]
            body = payload[3:]
            txt = bytes(c for c in body if 32 <= c < 127).decode()
            return f"resp 22 DID {did:04X} {DIDS.get(did, '')} = {body.hex(' ')} {txt!r}"
        return f"resp {SERVICES[req]} {payload[1:].hex(' ')}"
    if sid in SERVICES:
        extra = ""
        if sid == 0x22 and len(payload) >= 3:
            dids = [(payload[i] << 8) | payload[i + 1] for i in range(1, len(payload) - 1, 2)]
            extra = " DIDs " + ", ".join(f"{d:04X}{' ' + DIDS[d] if d in DIDS else ''}" for d in dids)
        elif sid in (0x01, 0x09) and len(payload) >= 2:
            extra = " " + " ".join(f"{p:02X}" for p in payload[1:])
        return f"req {SERVICES[sid]}{extra}"
    return f"unknown service {sid:02X}: {payload.hex(' ')}"


# ----------------------------------------------------------------- addressing

def diag_addr(arb_id: int, ext: bool):
    """Return (kind, target, source) for diagnostic IDs, else None.
    29-bit normal-fixed: 18DA<TA><SA> physical, 18DB<TA><SA> functional."""
    if ext:
        prio_pf = arb_id >> 16
        if prio_pf in (0x18DA, 0x18DB):
            return ("phys" if prio_pf == 0x18DA else "func", (arb_id >> 8) & 0xFF, arb_id & 0xFF)
        return None
    if arb_id == 0x7DF:
        return ("func", 0x33, 0xF1)
    if 0x7E0 <= arb_id <= 0x7E7:
        return ("phys", arb_id - 0x7E0, 0xF1)
    if 0x7E8 <= arb_id <= 0x7EF:
        return ("phys", 0xF1, arb_id - 0x7E8)
    return None


# ----------------------------------------------------------------- ISO-TP reassembly

@dataclass
class IsoTpMessage:
    t: float
    arb_id: int
    ext: bool
    direction: str
    payload: bytes
    frames: int
    pad: int | None   # padding byte observed, if any


class IsoTpReassembler:
    """Feed frames per arbitration ID; yields complete messages."""

    def __init__(self):
        self.partial = {}

    def feed(self, f) -> IsoTpMessage | None:
        d = f.data
        if not d:
            return None
        pci = d[0] >> 4
        key = (f.arb_id, f.ext)
        if pci == 0:
            n = d[0] & 0x0F
            pad = d[1 + n] if len(d) > 1 + n else None
            return IsoTpMessage(f.t, f.arb_id, f.ext, f.direction, bytes(d[1:1 + n]), 1, pad)
        if pci == 1:
            total = ((d[0] & 0x0F) << 8) | d[1]
            self.partial[key] = [f.t, total, bytearray(d[2:]), 1, f.direction]
            return None
        if pci == 2 and key in self.partial:
            p = self.partial[key]
            p[2] += d[1:]
            p[3] += 1
            if len(p[2]) >= p[1]:
                del self.partial[key]
                return IsoTpMessage(p[0], f.arb_id, f.ext, p[4], bytes(p[2][:p[1]]), p[3], None)
            return None
        if pci == 3:
            return IsoTpMessage(f.t, f.arb_id, f.ext, f.direction, b"", 1, None)  # flow control
        return None


def annotate(frames) -> list[str]:
    out = []
    r = IsoTpReassembler()
    for f in frames:
        addr = diag_addr(f.arb_id, f.ext)
        m = r.feed(f) if addr else None
        if addr and m:
            kind, ta, sa = addr
            desc = "flow control" if not m.payload else describe_payload(m.payload)
            pad = f" pad={m.pad:02X}" if m.pad is not None else ""
            out.append(f"{f.t:10.3f} {f.direction} {f.id_str:>8} {kind} {sa:02X}->{ta:02X}{pad}  {desc}")
        elif not addr:
            out.append(f"{f.t:10.3f} {f.direction} {f.id_str:>8} (non-diagnostic) {f.data.hex(' ')}")
    return out


if __name__ == "__main__":
    sys.path.insert(0, __file__.rsplit("/", 1)[0])
    from canio import read_log
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    for path in sys.argv[1:]:
        frames = read_log(path)
        print(f"== {path}: {len(frames)} frames")
        for line in annotate(frames):
            print(line)
        # who talked to whom
        pairs = defaultdict(int)
        for f in frames:
            a = diag_addr(f.arb_id, f.ext)
            if a:
                pairs[(f.direction, a[0], a[2], a[1])] += 1
        print("\n-- conversations (dir, kind, src->dst: frames)")
        for (d, k, s, t), n in sorted(pairs.items()):
            print(f"   {d} {k} {s:02X}->{t:02X}: {n}")
