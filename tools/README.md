# tools/

Generic CAN reverse-engineering tools. They work with any vehicle and any gs_usb / candleLight adapter (CANable, SH-C31G, ...).

## Setup (macOS / Linux)

```sh
python3 -m venv .venv
.venv/bin/pip install -r tools/requirements.txt
brew install libusb          # macOS; Linux: apt install libusb-1.0-0
```

Only one program can hold the adapter at a time, so close diCAN / cangaroo / SavvyCAN first.

## Safety

Every transmit goes through `readonly_guard.check_tx()`. It allows only single-frame diagnostic **read** requests (OBD2 services 01/02/03/06/07/09/0A, UDS 0x19 and 0x22) and ISO-TP flow control, on diagnostic request IDs. Anything that writes, clears, resets, unlocks, or controls is rejected before it reaches the bus. Run `python tools/readonly_guard.py` for the self-test.

## Passive capture modes

| Mode | Command | Use when |
|---|---|---|
| listen-only | `obd_scan.py listen 60` | tapping a busy bus where other nodes ACK |
| ACK-only | `obd_scan.py listen 60 --ack` | the adapter may be the only receiver (e.g. a gateway-isolated OBD port). An unACKed sender retransmits one frame forever. |

## Scripts

| Script | What it does |
|---|---|
| `obd_scan.py` | `ready` (start-of-session check, ~5-10 s: 3 s ACK-only listen, part number + software version of every known module vs `reports/module-dids.json`, MIL/DTC count, one-shot mode, spoken verdict; see SETUP.md §0), `listen [--ack]`, `pids`, `info`, `dtc`, `sweep` (29-bit), `sweep11` (11-bit 0x700-0x7E7), `dids` (identification DIDs), `didscan` (all 65,536 DIDs; several `--modules` are scanned concurrently, each into its own JSON; a module that stops answering is dropped with a printed resume range; progress saved every 256 DIDs and on exit), `didpoll` (poll found DIDs, optional spoken `--cues`), `reqpoll` (poll a request list across modules, for drives), `poll` (all supported PIDs). `--pairs reports/module-sweep-11bit.json` addresses 11-bit modules by request ID; with it, one request list can mix 29-bit modules (≤ 0xFF) and 11-bit request IDs. `--out auto:NAME` picks the next log number. `--stop-after-silent N` (default 40) stops `reqpoll`/`didscan` when the vehicle stops answering. Every transmitting command runs the adapter in one-shot mode (an unACKed frame is dropped, not retransmitted); `--no-one-shot` disables that. Late replies (after the timeout) are drained and positive replies must echo the requested DID, so they can't be attributed to the wrong request. Logs every frame; `--sim` for a hardware-free dry run (simulates 29-bit and 11-bit pairs) |
| `signals.py VALUES.csv SPEC [--changes]` | library + CLI: decode any signal from a values CSV by spec (`2D:224B00:u16be:0.01`, `15:010D`, `745:226290:bit:0`); resample, fit, transitions |
| `rogue_deep_dive.py` | vehicle-specific: cross-validates every Rogue decode across all drives (pairwise fits, CVT ratio identity, odometer vs integrated speed, steering ratio from kinematics, yaw, brake pressure vs deceleration) → `reports/deep-dive.md` + `reports/plots/` |
| `did_diff.py VALUES.csv` | which polled DIDs changed in which cue window |
| `correlate.py VALUES.csv --ref 15:010D` | fit every response, under every encoding, to a reference signal (scale, offset, R²) |
| `transcribe.py AUDIO` (`.venv-audio`) | Whisper transcription with word timestamps |
| `align.py` | voice memo ↔ capture timeline with decoded signals |
| `cues/`, `requests/` | spoken cue scripts and request lists used in the Rogue sessions |
| `diag.py LOG...` | annotate diagnostic traffic in any log (ISO-TP, OBD2, UDS) |
| `inventory.py LOG... [--markdown]` | per-ID rate/DLC/period and per-byte classification |
| `canio.py` | library: log readers/writers, gs_usb bus, bit timing for any CAN clock |
| `readonly_guard.py` | library: transmit allowlist |
| `build_polllist.py --modules A,B --out list.txt` | build a `reqpoll` list from didscan results (skips identity, DID-directory and gateway-log DIDs) |
| `action_match.py VALUES.csv ACTIONS.txt --offset S [--loose]` | match narrated on/off actions (from a transcribed memo) to the polled values that changed with them; `--loose` handles blinking/pulsing signals in fast polls |
| `correlate_drive.py VALUES.csv` | decode every changing value as u8/s8/u16/s16/u24/u32/f32 at every offset and correlate it with speed, rpm, pedal, throttle, load, MAF, fuel rate, steering, acceleration and yaw/lateral proxies; prints the linear fit |
| `observations.py` | extract every positive reply from every raw log into one (private) table and classify each DID as constant/changing across recordings |
| `coverage.py [--json]` | per-module scan coverage: DID space swept, answered, live, unanswered, directory-listed, listed-but-refused |
| `gen_dbc.py` | generate `dbc/rogue.dbc` from the JSON map (module reply messages multiplexed on `0x62 DID`) |
| `validate_dbc.py LOG...` | decode real reply frames with the DBC and with the map independently; must report 0 mismatches |
| `gen_pidpack.py` | generate the Torque Pro / Car Scanner custom-PID CSV from the map |
| `release_check.py PATH...` | block a release that contains this vehicle's VIN, serials, IMEI/ICCID, fob IDs or owner strings (loaded from local scans, never printed) |
| `plots_session6.py` | charts for the write-up from a drive capture |

`obd_scan.py` additions (session 5-6): `reqpoll --concurrent` (one pipeline per module; drains in-flight requests before closing; `--max-parallel 8`; touch `<log>.stop` to end a capture cleanly), `didscan --rescan-silent` and `--from-directory`. Raw logs mark adapter error frames as `Err`.

Log format: the diCAN CSV column layout (`time_s,dir,id,ext,fd,brs,esi,rtr,len,data,raw`), with `#` header lines recording the tool, mode and bitrate. Writers refuse to overwrite an existing file.

## Troubleshooting

If captures suddenly return 0 frames and transmits get no echo, the adapter firmware may be wedged (seen on the SH-C31G after an ~8 s, 3,200 frames/s flood). Software USB reset does not clear it. Unplug and replug the adapter's USB cable. To check without touching the vehicle bus, open the adapter in loopback + listen-only (internal loopback): a sent frame must come back twice, once as the Tx echo and once as an Rx frame.
