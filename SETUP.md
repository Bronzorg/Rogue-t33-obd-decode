# Setup & capture guide: decoding a 2026 Nissan Rogue (or any car) over OBD2

This is how the data in [`ROGUE-2026-MAP.md`](ROGUE-2026-MAP.md) was collected. Follow it to reproduce on your own vehicle. Everything here is **read-only**: no writes, no code clearing, no resets, no security access, no session changes.

---

## 0. Quick start (every session after the first): under a minute

Discovery (module sweeps, DID scans) is a **one-time** job per vehicle: its results live in `reports/` and are reused. A normal session only needs:

```sh
# plug in (pin 5 GND!), close diCAN, ignition ON, then:
.venv/bin/python tools/obd_scan.py ready --out auto:ready
```

`ready` takes ~5-10 s and, without skipping anything a report depends on:
1. listens **3 s ACK-only** before transmitting (catches the `1B83C000` wake frame or a foreign tester if present);
2. reads **part number (F187) and software version (F195) of all 24 known modules** and compares them with `reports/module-dids.json`, so a reflashed or swapped ECU is flagged instead of silently invalidating old decodes;
3. reads OBD `01 01` (MIL + stored-DTC count) from ECM and TCM via the 29-bit functional ID;
4. uses the adapter's **one-shot mode** (now the default for every transmitting command; `--no-one-shot` disables it), so if the car is asleep nothing gets retransmitted into a dead bus (the cause of the frozen-adapter episodes);
5. prints the next free log number, writes `reports/ready-latest.json`, and **says the verdict out loud** ("Rogue ready. All 24 modules verified.").

| `ready` says | Meaning | Do |
|---|---|---|
| Rogue ready. All N modules verified | link, ignition and map all good | pick a job below |
| ready with warnings: modules X changed | an ECU was reflashed/replaced | `dids` (and `didscan` if decodes look off) for X before trusting old decodes |
| ready with warnings: modules X silent | module asleep (engine off?) or gone | start the engine and rerun; if still silent, rerun `sweep`/`sweep11` |
| Not ready. No module answered | ignition off, or adapter frozen | switch on and rerun; if still nothing, unplug/replug USB |

Then start the job, using `--out auto:NAME` so logs get the next number automatically:

```sh
P=".venv/bin/python tools/obd_scan.py"
PAIRS="--pairs reports/module-sweep-11bit.json"
# drive (ECM + ABS + TCM + BCM body signals, ~0.8 s per round, stops itself at ignition off)
$P reqpoll 3600 $PAIRS --requests tools/requests/drive.txt --cues tools/cues/drive-sync.txt --out auto:drive
# body buttons, fast (60 known BCM DIDs, ~0.6 s per round), owner narrates freely
$P reqpoll 1800 $PAIRS --requests tools/requests/bcm-745-changed.txt --cues tools/cues/sync-only.txt --out auto:bcm-fast
# body, slow full pass (2,460 BCM DIDs, ~26 s per round: hold each state 30 s)
$P reqpoll 1800 $PAIRS --requests tools/requests/bcm-745-all-status.txt --cues tools/cues/sync-only.txt --out auto:bcm-full
```

DID discovery for new modules needs only the **ignition ON (engine off)**, not idling. Scan several modules **concurrently**. The modules' response latencies overlap, so two modules take the time of one (~11 min for 65,536 DIDs each, measured on 743 + 744):

```sh
$P didscan $PAIRS --modules 743,744 --timeout 0.1 --out auto:didscan-743-744
```

If the car powers down mid-scan, a module that leaves 40 requests in a row unanswered is dropped. The tool prints `Resume with: --modules XX --range NNNN-FFFF` for it; progress is saved every 256 DIDs and on any exit.

Rules learned the hard way:
- After stopping a capture, wait ~3 s before starting the next; check the new `.values.csv` is growing within ~5 s.
- Start the phone voice memo **before** the capture so it hears the spoken "Sync".
- `reqpoll` stops itself after 40 unanswered requests (`--stop-after-silent`), e.g. when the engine is switched off.

## 1. Hardware

| Item | Used here | Notes |
|---|---|---|
| Adapter | DSD TECH SH-C31G (isolated CANable 2.0 Pro design, STM32G431, candleLight-FD firmware, gs_usb, USB `1d50:606f`) | any gs_usb / candleLight adapter works |
| Cable | OBD2 pigtail | |
| Host | MacBook Pro M1, macOS 14 | Linux works too |

**Wiring** (OBD2 connector):

| OBD pin | Signal | Adapter |
|---|---|---|
| 6 | CAN-H | CAN_H |
| 14 | CAN-L | CAN_L |
| 5 | signal ground | **GND (required)** |

- **Pin 5 → GND is mandatory** for an isolated adapter. Without it you see nothing, then error frames.
- 120 Ω termination **off**; adapter 5 V terminal unused.
- Bit rate **500 kbit/s** classic CAN (250k is silent on the Rogue).

## 2. Software

```sh
cd rogue
python3 -m venv .venv
.venv/bin/pip install -r tools/requirements.txt     # python-can, pyusb, gs-usb, cantools
brew install libusb                                  # Linux: apt install libusb-1.0-0

# optional, for voice-memo transcription
python3 -m venv .venv-audio
.venv-audio/bin/pip install -r tools/requirements-audio.txt   # faster-whisper
```

Close diCAN / SavvyCAN / cangaroo first: only one program can hold the adapter.

**Adapter quirks handled in `tools/canio.py`** (worth knowing if you write your own):
- The SH-C31G CAN clock is **170 MHz**. The `gs_usb` package only has bit-timing tables for 48/80 MHz and fails with "bitrate not supported", so `compute_timing()` derives timing for any clock (500k at 170 MHz: BRP 20, 17 tq, sample point 88.2%).
- On macOS the `gs_usb` package calls `detach_kernel_driver()` after a USB reset, which needs root. The tool skips it on macOS.
- python-can's own gs_usb wrapper always opens in normal mode; `canio.GsUsbBus` can open true listen-only.

## 3. Safety: the read-only guard

`tools/readonly_guard.py` checks **every** transmitted frame. Run `python tools/readonly_guard.py` for its self-test.

- **Allowed:** single-frame OBD2 services 01, 02, 03, 06, 07, 09, 0A; UDS 0x19 (report sub-functions) and 0x22; ISO-TP flow control.
- **Allowed IDs:** 29-bit `18DB33F1`, `18DAxxF1`; 11-bit `7DF` and `0x700-0x7E7`.
- **Blocked**, among others: 04 clear codes, 10 session, 11 reset, 14, 27 security, 28, 2E write, 2F I/O, 31 routines, 34-37, 3D, 3E, 85, and multi-frame requests.

## 4. Capture modes: important on this car

The Rogue's OBD port is an **isolated stub**: no other node on it ACKs frames.

| Mode | Command | Use |
|---|---|---|
| **ACK-only** (normal mode, transmit disabled) | `listen N --ack` | **passive capture on the OBD port** |
| listen-only | `listen N` | busy internal buses where other nodes ACK |

In listen-only on the stub, a sender that gets no ACK retransmits one frame back-to-back (we saw 25,977 copies in 8 s). That burst **wedged the adapter firmware**: afterwards every capture was empty and even internal loopback returned nothing. Software USB reset doesn't fix it. **Unplug and replug the adapter's USB cable.** Symptom check: if captures suddenly read 0 frames and transmits get no echo, replug.

## 5. Workflow (commands in the order used)

All commands log every frame to a CSV in `logs/` (diCAN column layout, never overwritten). Add `--sim` to any of them for a hardware-free dry run.

```sh
P=".venv/bin/python tools/obd_scan.py"

# 0. passive look (ignition on)
$P listen 60 --ack --out logs/NN-passive.csv

# 1. OBD2 basics (engine idling)
$P pids  --out logs/NN-pid-chain.csv        # walks 01 00/20/40/... per module -> reports/pid-support.json
$P info  --out logs/NN-service09.csv        # VIN, CALID, CVN, ECU name
$P dtc   --out logs/NN-dtc-read.csv         # 03 / 07 / 0A (read only)
$P poll 180 --out logs/NN-pid-poll.csv      # every supported PID, functional requests

# 2. find modules
$P sweep   --out logs/NN-sweep-29bit.csv    # 18DAxxF1, xx=00..FF   -> reports/module-sweep.json
$P sweep11 --out logs/NN-sweep-11bit.csv    # 0x700-0x7E7           -> reports/module-sweep-11bit.json

# 3. identify them (F187 part no, F18A supplier, F195 SW, F197 name, F190 VIN ...)
$P dids --modules 12,15,17,18,2D,D4 --out logs/NN-ident-29.csv
$P dids --pairs reports/module-sweep-11bit.json --modules 743,744,745 --out logs/NN-ident-11.csv

# 4. discover a module's data IDs (all 65,536; ~6 min at ~195/s for ABS, ~11 min for TCM)
$P didscan --modules 2D --timeout 0.1 --out logs/NN-didscan-2D.csv          # -> reports/didscan-2D.json
$P didscan --pairs reports/module-sweep-11bit.json --modules 745 --timeout 0.1 --out logs/NN-didscan-745.csv

# 5. guided action capture: the laptop SPEAKS each step (macOS `say`) and logs it as a CUE row
$P didpoll 135 --modules 2D --cues tools/cues/abs-parked.txt --out logs/NN-abs-actions.csv

# 6. drive capture across modules (request list file), spoken sync marks for the voice memo
$P reqpoll 900 --requests tools/requests/drive-ecm-abs-tcm.txt --cues tools/cues/drive-sync.txt \
   --out logs/NN-drive.csv
```

Cue files (`tools/cues/*.txt`) are `SECONDS text` lines. Long holds (8-12 s) are needed when many DIDs are polled, because each DID is only sampled every ~1-2 s.

## 6. Voice-memo driving method

1. Start an iPhone Voice Memo **first**, phone near the laptop speaker.
2. Start the capture. The laptop says **"Sync. Sync. Sync."** at log t = 0 (logged as a CUE row), then short time marks every 2 min.
3. Drive normally and narrate briefly when safe: "turning left", "steady 50", "braking", "manual mode, third gear".
4. Copy the memo into `audio/`, then:

```sh
.venv-audio/bin/python tools/transcribe.py "audio/memo.m4a"        # -> reports/memo.txt + .words.csv
.venv/bin/python tools/align.py reports/memo.txt reports/memo.words.csv logs/NN-drive.values.csv \
   --sig "15:010D:u8:1:kmh" --sig "18:221119:u8:1:gear" --sig "2D:220100:s16o8000:0.1:steer" \
   > reports/memo.aligned.txt
```

Whisper may transcribe "sync" as "sink" or "think"; `align.py` accepts those spellings. `transcribe.py` decodes audio with macOS `afconvert` (or ffmpeg), because faster-whisper's PyAV path breaks with newer `av` versions.

## 7. Analysis tools

| Tool | Use |
|---|---|
| `tools/diag.py LOG` | annotate diagnostic traffic (ISO-TP, OBD2, UDS, NRCs) |
| `tools/inventory.py LOG` | per-ID rate/DLC/period + per-byte const/counter/live classes |
| `tools/did_diff.py VALUES.csv [--did X]` | which DIDs changed in which cue window |
| `tools/correlate.py VALUES.csv --ref 15:010D` | fit every response (u8/s8/u16/s16/f32 at every offset) to a reference; prints scale, offset, R² |
| `tools/align.py` | voice memo ↔ log timeline |

Typical decode loop: `didscan` → guided `didpoll` with cues → `did_diff` → hypothesis → validate on a drive with `correlate` / `align`.

## 8. Privacy before publishing

`logs/` and `reports/` contain the **VIN** (service 09 02, DID F190) and ECU serial numbers (F18C). Mask them before publishing anything.

## 9. Rogue-specific cheat sheet

- OBD2 only over **29-bit** (`18DB33F1`); `7DF` is ignored.
- TCM (0x18) answers service 01 only to functional requests.
- ABS 0x2D: wheel speeds `4B00`-`4B03` (FL, FR, RL, RR, ×0.01 km/h), steering `0100`.
- TCM 0x18: gear `1119`, CVT ratio `2210`, float32 everywhere in `21xx`/`22xx`.
- Body modules are 11-bit: BCM `745→765`, HVAC `744→764`, meter `743→763`.
- Full map: [`ROGUE-2026-MAP.md`](ROGUE-2026-MAP.md).
