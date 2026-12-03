"""CAN I/O: log readers/writers and a live gs_usb bus wrapper.

Log formats read:
  * diCAN CSV export (header comments starting with '#', then
    time_s,dir,id,ext,fd,brs,esi,rtr,len,data,raw)
  * PEAK .trc (v1.1 and v2.x, the common column layouts)
  * anything python-can's LogReader understands (.asc, .blf, .log, ...)

Logs written by these tools use the diCAN CSV column layout so every script
reads diCAN exports and our own captures the same way.

Live bus: `GsUsbBus` talks to any gs_usb / candleLight adapter (CANable,
SH-C31G, ...) via the `gs_usb` package, so it can open the adapter in true
listen-only mode (python-can's gs_usb wrapper always opens in normal mode,
which ACKs frames). Every transmit is checked by readonly_guard.check_tx().
"""
from __future__ import annotations

import csv
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator

from readonly_guard import check_tx

CSV_COLUMNS = ["time_s", "dir", "id", "ext", "fd", "brs", "esi", "rtr", "len", "data", "raw"]


@dataclass
class Frame:
    t: float                 # seconds (relative to log start unless stated)
    arb_id: int
    ext: bool
    data: bytes
    direction: str = "Rx"    # "Rx" or "Tx"
    rtr: bool = False
    error: bool = False
    meta: dict = field(default_factory=dict)

    @property
    def id_str(self) -> str:
        return f"{self.arb_id:08X}" if self.ext else f"{self.arb_id:03X}"

    def __str__(self) -> str:
        return f"{self.t:12.6f} {self.direction} {self.id_str:>8} [{len(self.data)}] {self.data.hex(' ').upper()}"


# --------------------------------------------------------------------------- readers

def _read_dican_csv(path: Path) -> list[Frame]:
    header_lines = []
    rows = []
    with open(path, newline="") as fh:
        lines = [ln for ln in fh]
    body = []
    for ln in lines:
        if ln.startswith("#"):
            header_lines.append(ln[1:].strip())
        elif ln.strip():
            body.append(ln)
    for r in csv.DictReader(body):
        data = bytes.fromhex(r["data"]) if r.get("data") else b""
        rows.append(Frame(
            t=float(r["time_s"]),
            arb_id=int(r["id"], 16),
            ext=r.get("ext", "0") == "1",
            data=data,
            direction=r.get("dir", "Rx") or "Rx",
            rtr=r.get("rtr", "0") == "1",
        ))
    if rows:
        rows[0].meta["header"] = header_lines
    return rows


def _read_trc(path: Path) -> list[Frame]:
    """PEAK trace. Handles v1.1 (`1)  12.3  Rx  0123  8  00 11 ..`) and
    v2.x (`1  12.300 DT 0123 Rx 8 00 11 ..`). Times are in ms in the file."""
    frames = []
    version = "1.1"
    for ln in open(path, errors="replace"):
        s = ln.strip()
        if s.startswith(";$FILEVERSION="):
            version = s.split("=", 1)[1]
        if not s or s.startswith(";"):
            continue
        p = s.split()
        try:
            if version.startswith("1"):
                # 1)  1059.9  Rx  0300  8  00 00 ...   (id may be 8 hex digits => ext)
                t_ms, d, ident, dlc = float(p[1]), p[2], p[3], int(p[4])
                data = bytes(int(b, 16) for b in p[5:5 + dlc])
            else:
                # 2.x: N  time  type  id  [bus]  dir  dlc  data...  (bus col in 2.1+)
                t_ms = float(p[1])
                if p[2] not in ("DT", "FD", "FB", "FE", "BI", "RR"):
                    continue
                ident = p[3]
                rest = p[4:]
                if rest[0] not in ("Rx", "Tx"):
                    rest = rest[1:]  # skip bus column
                d, dlc = rest[0], int(rest[1])
                data = bytes(int(b, 16) for b in rest[2:2 + dlc])
        except (ValueError, IndexError):
            continue
        frames.append(Frame(t=t_ms / 1000.0, arb_id=int(ident, 16), ext=len(ident) > 4,
                            data=data, direction=d))
    return frames


def read_log(path: str | Path) -> list[Frame]:
    """Load any supported log. Frames are returned in file order (diCAN host
    timestamps can go backwards; sort by .t yourself if you need time order)."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with open(path) as fh:
            first = fh.readline()
        if first.startswith("#") or first.startswith("time_s"):
            return _read_dican_csv(path)
    if suffix == ".trc":
        return _read_trc(path)
    import can  # python-can fallback
    frames = []
    t0 = None
    for m in can.LogReader(str(path)):
        t0 = m.timestamp if t0 is None else t0
        frames.append(Frame(t=m.timestamp - t0, arb_id=m.arbitration_id, ext=m.is_extended_id,
                            data=bytes(m.data), direction="Rx" if m.is_rx else "Tx",
                            rtr=m.is_remote_frame, error=m.is_error_frame))
    return frames


# --------------------------------------------------------------------------- writer

class CsvLogWriter:
    """Writes frames in the diCAN CSV layout, flushing every frame so a crash
    or unplugged cable never loses data."""

    def __init__(self, path: str | Path, header: Iterable[str] = ()):
        self.path = Path(path)
        if self.path.exists():
            raise FileExistsError(f"{self.path} exists; logs are never overwritten")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(self.path, "w", newline="")
        for h in header:
            self.fh.write(f"# {h}\n")
        self.w = csv.writer(self.fh)
        self.w.writerow(CSV_COLUMNS)

    def write(self, f: Frame) -> None:
        # Adapter-reported bus errors (SocketCAN error frames: id = error class,
        # e.g. 0x004 controller state, 0x008 protocol error, 0x040 bus-off; data[6]/[7]
        # = TX/RX error counters) are logged with direction "Err" so they can't be
        # mistaken for vehicle traffic. Logs written before session 5 show them as "Rx".
        d = "Err" if f.error else f.direction
        self.w.writerow([f"{f.t:.6f}", d, f.id_str, int(f.ext), 0, 0, 0, int(f.rtr),
                         len(f.data), f.data.hex(" ").upper(), ""])
        self.fh.flush()

    def close(self) -> None:
        self.fh.close()


# --------------------------------------------------------------------------- live bus

def compute_timing(fclk: int, bitrate: int, sample_point: float = 0.875, cap=None):
    """Pick (brp, prop_seg, phase_seg1, phase_seg2, sjw) for any CAN clock.
    Searches prescalers giving 8..25 time quanta per bit and takes the one
    whose sample point is closest to `sample_point` (CiA recommends 87.5%)."""
    best = None
    brp_min, brp_max = (cap.brp_min, cap.brp_max) if cap else (1, 1024)
    for brp in range(brp_min, brp_max + 1):
        if fclk % (brp * bitrate):
            continue
        tq = fclk // (brp * bitrate)
        if not 8 <= tq <= 25:
            continue
        tseg2 = max(2, round(tq * (1 - sample_point)))
        tseg1 = tq - 1 - tseg2          # sync segment is 1 tq
        if cap and not (cap.tseg1_min <= tseg1 <= cap.tseg1_max and cap.tseg2_min <= tseg2 <= cap.tseg2_max):
            continue
        err = abs((1 + tseg1) / tq - sample_point)
        if best is None or err < best[0]:
            best = (err, brp, tseg1, tseg2, tq)
    if best is None:
        raise RuntimeError(f"no exact bit timing for {bitrate} bit/s at {fclk} Hz")
    _, brp, tseg1, tseg2, tq = best
    sjw = min(tseg2, 4)
    return {"brp": brp, "prop_seg": 1, "phase_seg1": tseg1 - 1, "phase_seg2": tseg2, "sjw": sjw,
            "tq": tq, "sample_point": (1 + tseg1) / tq}


def set_bitrate_any(dev, bitrate: int) -> dict:
    cap = dev.device_capability
    t = compute_timing(cap.fclk_can, bitrate, cap=cap)
    dev.set_timing(t["prop_seg"], t["phase_seg1"], t["phase_seg2"], t["sjw"], t["brp"])
    return t


class GsUsbBus:
    """Minimal gs_usb bus. `listen_only=True` never ACKs or transmits.

    Timestamps: the adapter's 32-bit microsecond hardware clock, unwrapped and
    made relative to the first frame. Direction comes from the echo id: frames
    we sent are echoed back with our echo id; received frames carry 0xFFFFFFFF.
    """

    def __init__(self, bitrate: int = 500_000, listen_only: bool = True, index: int = 0,
                 log: CsvLogWriter | None = None, tx_enabled: bool = True, one_shot: bool = False):
        """listen_only=True: controller in bus-monitoring mode (never ACKs).
        listen_only=False, tx_enabled=False: normal mode, so frames are ACKed
        like any receiver does, but send() is disabled. Use this on a segment
        where the adapter may be the only receiver: an unACKed sender
        retransmits the same frame forever (see findings.md, 18DA15F1).
        one_shot=True: our own frames are sent once; if nobody ACKs them they
        are dropped (no retransmit flood when the vehicle is asleep)."""
        from gs_usb.gs_usb import GsUsb
        from gs_usb.constants import (GS_CAN_MODE_NORMAL, GS_CAN_MODE_LISTEN_ONLY,
                                      GS_CAN_MODE_HW_TIMESTAMP, GS_CAN_MODE_ONE_SHOT)
        devs = GsUsb.scan()
        if len(devs) <= index:
            raise RuntimeError("no gs_usb adapter found (is diCAN still holding it?)")
        self.dev = devs[index]
        self.timing = set_bitrate_any(self.dev, bitrate)
        mode = GS_CAN_MODE_LISTEN_ONLY if listen_only else GS_CAN_MODE_NORMAL
        if one_shot and not listen_only:
            # an unACKed frame is dropped instead of retransmitted forever: safe
            # to probe a bus that may be asleep (ignition off)
            mode |= GS_CAN_MODE_ONE_SHOT
        if sys.platform == "darwin":
            # gs_usb calls detach_kernel_driver() after a USB reset; macOS
            # refuses that without root even though no kernel driver is bound.
            self.dev.gs_usb.is_kernel_driver_active = lambda intf: False
        self.dev.start(mode | GS_CAN_MODE_HW_TIMESTAMP)
        self.listen_only = listen_only
        self.tx_enabled = tx_enabled and not listen_only
        self.log = log
        self._hw_last = None
        self._hw_wraps = 0
        self._t0 = None
        self._host_t0 = time.monotonic()

    def _ts(self, hw_us: int) -> float:
        if self._hw_last is not None and hw_us < self._hw_last:
            self._hw_wraps += 1
        self._hw_last = hw_us
        t = (hw_us + (self._hw_wraps << 32)) / 1e6
        if self._t0 is None:
            self._t0 = t
        return t - self._t0

    def recv(self, timeout: float = 0.1) -> Frame | None:
        from gs_usb.gs_usb_frame import GsUsbFrame, GS_USB_NONE_ECHO_ID
        gf = GsUsbFrame()
        if not self.dev.read(gf, max(1, int(timeout * 1000))):
            return None
        f = Frame(t=self._ts(gf.timestamp_us), arb_id=gf.arbitration_id, ext=gf.is_extended_id,
                  data=bytes(gf.data[:gf.can_dlc]),
                  direction=("Err" if gf.is_error_frame else
                             "Rx" if gf.echo_id == GS_USB_NONE_ECHO_ID else "Tx"),
                  rtr=gf.is_remote_frame, error=gf.is_error_frame)
        if self.log:
            self.log.write(f)
        return f

    def send(self, arb_id: int, data: bytes, ext: bool = True) -> None:
        if not self.tx_enabled:
            raise RuntimeError("bus opened receive-only; refusing to transmit")
        check_tx(arb_id, ext, data)  # raises on anything that isn't a read request
        from gs_usb.gs_usb_frame import GsUsbFrame
        from gs_usb.constants import CAN_EFF_FLAG
        gf = GsUsbFrame(can_id=arb_id | (CAN_EFF_FLAG if ext else 0), data=list(data))
        if not self.dev.send(gf):
            raise RuntimeError("adapter refused frame")

    def host_elapsed(self) -> float:
        return time.monotonic() - self._host_t0

    def close(self) -> None:
        self.dev.stop()
        if self.log:
            self.log.close()


def iter_frames(bus: GsUsbBus, duration: float) -> Iterator[Frame]:
    end = time.monotonic() + duration
    while time.monotonic() < end:
        f = bus.recv(0.1)
        if f is not None:
            yield f
