"""Read-only transmit guard.

Every frame any tool in this repo puts on a vehicle bus goes through
`check_tx()`. It enforces the project's one rule: *observe and ask, never
change*. Only diagnostic *read* requests and the ISO-TP flow-control frames
needed to receive multi-frame answers are allowed. Anything else raises
`ReadOnlyViolation` before it reaches the adapter.

Allowed services (single-frame requests only):

    OBD2  0x01  current data (PIDs)
          0x02  freeze-frame data
          0x03  stored DTCs
          0x06  on-board monitoring results
          0x07  pending DTCs
          0x09  vehicle information (VIN, CALID, CVN, ECU name)
          0x0A  permanent DTCs
    UDS   0x19  ReadDTCInformation (report sub-functions only)
          0x22  ReadDataByIdentifier

Explicitly *not* allowed (non-exhaustive): 0x04 clear DTCs, 0x10 session
control, 0x11 ECU reset, 0x14 clear DTC info, 0x27 security access,
0x28 communication control, 0x2E write DID, 0x2F I/O control, 0x31 routines,
0x34-0x37 transfers, 0x3D write memory, 0x3E tester present, 0x85 DTC setting.

Allowed arbitration IDs are diagnostic request IDs only:
    29-bit  0x18DB33F1 (functional), 0x18DAxxF1 (physical, tester 0xF1)
    11-bit  0x7DF (functional), 0x700-0x7E7 (physical; OEM + ISO 15765-4)
"""

ALLOWED_SERVICES = {0x01, 0x02, 0x03, 0x06, 0x07, 0x09, 0x0A, 0x19, 0x22}

# UDS 0x19 sub-functions that only report. 0x19 has no writing sub-functions
# in ISO 14229-1, but we still list them explicitly instead of trusting that.
ALLOWED_19_SUBFUNCTIONS = set(range(0x01, 0x1A)) | {0x42, 0x55, 0x56}


class ReadOnlyViolation(Exception):
    pass


def _check_id(arb_id: int, extended: bool) -> None:
    if extended:
        if arb_id == 0x18DB33F1:
            return
        if (arb_id & 0x1FFF00FF) == 0x18DA00F1:
            return
    else:
        # 0x700-0x7E7: 11-bit diagnostic request range (ISO 15765-4 uses
        # 7DF/7E0-7E7; many OEMs, Nissan included, use 0x7xx physical pairs
        # such as 0x743 -> 0x763 for body modules). 0x7E8-0x7EF are OBD
        # response IDs and are never transmitted.
        if 0x700 <= arb_id <= 0x7E7 or arb_id == 0x7DF:
            return
    raise ReadOnlyViolation(f"ID {arb_id:X} (ext={extended}) is not a diagnostic request ID")


def check_tx(arb_id: int, extended: bool, data: bytes) -> None:
    """Raise ReadOnlyViolation unless the frame is a permitted read request."""
    _check_id(arb_id, extended)
    if not data:
        raise ReadOnlyViolation("empty frame")
    pci = data[0] >> 4
    if pci == 0x3:  # ISO-TP flow control: transport only, carries no service
        if data[0] & 0x0F not in (0, 1, 2):
            raise ReadOnlyViolation(f"bad flow-control flag {data[0]:02X}")
        return
    if pci != 0x0:
        raise ReadOnlyViolation("only single-frame requests are allowed (no multi-frame writes)")
    length = data[0] & 0x0F
    if length == 0 or length > len(data) - 1:
        raise ReadOnlyViolation(f"bad single-frame length {length}")
    service = data[1]
    if service not in ALLOWED_SERVICES:
        raise ReadOnlyViolation(f"service 0x{service:02X} is not on the read-only allowlist")
    if service == 0x19:
        if length < 2 or (data[2] & 0x7F) not in ALLOWED_19_SUBFUNCTIONS:
            raise ReadOnlyViolation("0x19 sub-function not allowed")


if __name__ == "__main__":
    # Self-test: run `python tools/readonly_guard.py`
    ok = [
        (0x18DB33F1, True, bytes.fromhex("0201000000000000")),
        (0x18DA15F1, True, bytes.fromhex("0322F19000000000")),
        (0x18DA15F1, True, bytes.fromhex("3000000000000000")),
        (0x7DF, False, bytes.fromhex("0209020000000000")),
        (0x743, False, bytes.fromhex("0322F19000000000")),
    ]
    bad = [
        (0x18DB33F1, True, bytes.fromhex("0104000000000000")),  # clear DTCs
        (0x18DA15F1, True, bytes.fromhex("0210030000000000")),  # session control
        (0x18DA15F1, True, bytes.fromhex("0211010000000000")),  # ECU reset
        (0x18DA15F1, True, bytes.fromhex("0227010000000000")),  # security access
        (0x18DA15F1, True, bytes.fromhex("042E123400000000")),  # write DID
        (0x18DA15F1, True, bytes.fromhex("1008220000000000")),  # multi-frame
        (0x123, False, bytes.fromhex("0201000000000000")),      # non-diag ID
        (0x7E8, False, bytes.fromhex("0201000000000000")),      # OBD response ID
        (0x6FF, False, bytes.fromhex("0322F19000000000")),      # below diag range
        (0x743, False, bytes.fromhex("0210C00000000000")),      # session control on 11-bit
        (0x18DA15F2, True, bytes.fromhex("0201000000000000")),  # wrong tester
    ]
    for f in ok:
        check_tx(*f)
    for f in bad:
        try:
            check_tx(*f)
        except ReadOnlyViolation:
            continue
        raise SystemExit(f"guard FAILED to block {f}")
    print("readonly_guard self-test passed")
