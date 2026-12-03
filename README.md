# Decoding a 2026 Nissan Rogue through its OBD port, read-only

An owner, a $30-class USB-CAN adapter and an AI agent mapped every electronic module reachable from the
OBD2 port of a 2026 Nissan Rogue (T33, 1.5 L VC-Turbo, CVT, AWD). They then decoded what those
modules report, by reading only: **nothing was ever written, cleared, reset or unlocked.**

This repository holds the results (a decode map, a DBC, a custom-PID pack), the tools (written to work
on any car) and the method, so you can repeat it on your own vehicle.

![One narrated drive, decoded](reports/plots/drive94-overview.png)

## Results at a glance

| | |
|---|---|
| Modules found and identified | **24 / 24** (from each module's own name record where it has one, otherwise supplier + part-number records) |
| Data identifiers swept | every module, full 0x0000-0xFFFF range |
| Live data identifiers | **9,453** UDS data IDs (excluding identity and directory pages); with the 71 standard OBD PIDs, **9,525 items** |
| Classified across recordings | **92 %** of items seen in 2+ recordings: **7,574 never changed** (configuration/calibration), **1,161 changed** |
| Signals decoded with units / states | **149** (`dbc/rogue-2026-uds-map.json`) |
| DBC | **138 signals** in 18 module reply messages; validated by decoding **427,543 real reply frames: 0 mismatches, every signal exercised** (`tools/validate_dbc.py`) |
| Custom-PID pack | 81 PIDs for Torque Pro / Car Scanner (`pidpack/`) |
| Broadcast CAN traffic on the OBD port | **none**: the port sits behind a central gateway and only carries diagnostics |

### What you can read from the OBD port of this car
- **Driving:** vehicle and four wheel speeds; steering angle (3 independent modules; EPS and ABS agree within 1° at full lock, AWD tracks at r = 0.98); yaw rate and brake pressure (scales medium confidence); brake switch; gear/selector (P/R/N/D/M, shift-by-wire); CVT actual vs target ratio, pulley speeds and torque-converter slip; **net engine torque** (Nm, from the transmission controller); **drive mode** (Auto/Sport/Eco/Snow/Off-road, in the AWD unit, with the CVT shift program following it); **a drivetrain fluid temperature** (AWD unit, °C, confirmed on a cold start); **cruise engaged**; **ProPILOT steering assist active**; **engine auto-stopped** (idle stop); AWD rear-torque request; electronic parking brake; intake-air and EGR temperatures.
- **Body:** each door, liftgate, locks, both seat belts, turn signals/hazards, wipers, headlight switch, moonroof, driver window state, rear window switch presses, auto stop-start switch, **tyre pressures for all four wheels** (~0.735 kPa per count, calibrated against the dash) and a probable tyre-temperature channel (low confidence).
- **Climate:** driver and passenger seat-heater levels, **blower fan speed (0-7)**, steering-wheel heater, temperature setpoint (0.5 °C steps, LO/HI), vent mode, defrost, HVAC on, cabin and ambient temperatures.
- **Dash:** tachometer, speedometer, odometer, range, coolant gauge, outside temperature, warning-lamp bits (high beam, turn, parking brake).
- **Car-health / used-car checks:** fault codes and MIL, battery and module supply voltages; **the odometer is stored in 10 different modules (14 locations, including a 10-metre-resolution copy in the ABS unit)**, so a mismatch would reveal tampering; **the airbag module's crash-record slots** (empty on this car).
- **Radar:** lead-target flag and distance to the vehicle ahead (medium confidence).

### What this car does *not* expose to read-only diagnostics
Interior/dome lamps, the door-light setting, window positions (only the rear window *switch presses* are readable) and the front-passenger window switch, the power seat (slide, recline, lumbar), and the cruise gap/set speed. Every live value of every candidate module was polled while these were operated, and nothing moved. The CVT's own fluid temperature hasn't been found: a value first decoded as such turned out to be engine coolant as relayed to the transmission. (A drivetrain fluid temperature *is* readable, from the AWD unit.)

### Nuggets
- **38 different values move in lockstep with vehicle speed**, spread over 7 modules. The car repeats itself a lot. ![](reports/plots/speed-copies.png)
- **The AWD unit is a little chassis-sensor hub:** four wheel speeds, its own steering angle (opposite sign), yaw/lateral channels, engine rpm, and a rear-torque request that rises with the pedal. ![](reports/plots/awd-torque-vs-pedal.png)
- **Drive mode shows up in the AWD controller** (`748 0152`), and the CVT switches its shift program with it (normal / Eco / Sport); the radar, HVAC and power steering react to it too.
- **A cold start separates the temperatures:** at cranking, coolant and an AWD fluid reading both sat at the overnight soak temperature (14-15 °C); coolant was at 73 °C within two minutes, while the fluid took 13-26 minutes longer to reach 50-70 °C.
- **The AWD unit keeps its own running-time counter** (10 s per count), part of a larger usage record.
- **The gateway logged an unknown device's identification request again, between our sessions, while the car was being driven:** six bursts in total so far, roughly a day apart. See [docs/gateway.md](docs/gateway.md).
- **The car keeps a vehicle-wide minute clock that runs while parked**, and the key module keeps its own 0.1-second clock.
- **Steering angle from three modules agrees**: EPS +462.0° / −453.6° at full lock, ABS +462 / −452. ![](reports/plots/steering-three-modules.png)
- The OBD port is a **gateway-isolated stub**: the only non-diagnostic frame ever seen is a two-byte wake frame at ignition-on.

## The one rule: read-only
Passive listening is always fine. Transmitting is limited to requests that **read**: OBD2 service 01/09 PIDs, stored-code reads, UDS ReadDataByIdentifier (0x22). Nothing that writes, clears codes, resets, unlocks security access, runs routines or controls outputs. This rule is **enforced in code**: every frame the tools send passes `tools/readonly_guard.py`, which raises on anything that isn't a read request. Some data the modules list in their own directories refuses a plain read and would need a different diagnostic session; we deliberately left those alone.

## Hardware
| | |
|---|---|
| Adapter | DSD TECH SH-C31G (isolated CANable 2.0 Pro design, candleLight firmware, gs_usb) |
| Wiring | OBD pin 6 → CAN-H, pin 14 → CAN-L, **pin 5 (signal ground) → adapter GND (required for an isolated adapter)**, no termination |
| Bus | 500 kbit/s classic CAN; OBD on 29-bit (`18DB33F1` functional); OEM modules on 11-bit pairs |
| Host | any machine with Python 3.12 + `python-can`/`gs_usb` (macOS used here) |

## Reproduce it on your car
Full guide with every command: **[SETUP.md](SETUP.md)**. In short:
1. `python tools/obd_scan.py sweep` and `sweep11`: find every module that answers (29-bit and 11-bit).
2. `python tools/obd_scan.py didscan --modules A,B,C,D`: read every data identifier (concurrent, ~11 min for 4 modules). `--from-directory` uses each module's own DID directory; `--rescan-silent` fills gaps.
3. `python tools/build_polllist.py` → `python tools/obd_scan.py reqpoll --concurrent`: poll everything live while you operate the car and **narrate into a voice memo**. The laptop speaks "Sync" at t = 0.
4. `python tools/transcribe.py memo.m4a` (Whisper, word timestamps) → `python tools/action_match.py values.csv actions.txt --offset S`: match each narrated action to the values that changed.
5. `python tools/correlate_drive.py values.csv`: on a drive, correlate every changing value against speed, rpm, pedal, steering and acceleration to find scales automatically.
6. `python tools/observations.py`: cross-compare every reply in every recording (constant vs changing).
7. `python tools/gen_dbc.py`: generate the DBC from the map. Then `python tools/release_check.py <files>` **before you publish anything**.

`ready` (`python tools/obd_scan.py ready`) verifies every known module's identity and the MIL in ~4 s at the start of each session. The tools have a `--sim` mode for dry runs without a car.

## Outputs
| File | What it is |
|---|---|
| [`dbc/rogue-2026-uds-map.json`](dbc/rogue-2026-uds-map.json) | **Source of truth:** 24 modules (identity, addressing) + 149 signals with encoding, scale, unit, value tables, confidence and evidence. Schema: [`docs/map-schema.md`](docs/map-schema.md) |
| [`data/signals.csv`](data/signals.csv), [`data/modules.csv`](data/modules.csv) | The same map as flat tables, including request/response IDs and the exact request bytes |
| [`dbc/rogue.dbc`](dbc/rogue.dbc) | Generated DBC: one message per module reply ID, multiplexed on `0x62 DID`; decodes single-frame UDS replies in any CAN tool |
| [`pidpack/rogue-2026-torque-pids.csv`](pidpack/rogue-2026-torque-pids.csv) | 81 custom PIDs (Torque Pro CSV, importable by Car Scanner). Headers are request IDs; the 29-bit ones (`18DAxxF1`) need an app that supports 29-bit headers. **Not yet tested in-app.** The CVT ratio/pulley values and the net torque are 32-bit floats, which Torque formulas can't express; read them with `tools/signals.py`. |
| [`data/drive-sample-decoded.csv`](data/drive-sample-decoded.csv) | A de-identified, decoded 21-minute drive at 1 Hz: speed, rpm, pedal, steering, CVT ratio, coolant (as relayed to the TCM), drive mode, cruise, ProPILOT, idle-stop, radar distance |
| [`docs/`](docs/) | [modules](docs/modules.md) (all 24 and what each exposes), [deep dives](docs/deep-dives.md) (methods, nuggets, corrections, dead ends), [gateway](docs/gateway.md) (the gateway and its event log) |
| [`reports/`](reports/) | Charts, the session-3 drive cross-validation (`deep-dive.md`), the per-module coverage table, the drive correlation table |

## Using this with AI tools
Start with [`llms.txt`](llms.txt): a short index of the project and the facts an assistant needs (addressing, request format, decoding rule, the read-only rule). Then point the tool at `dbc/rogue-2026-uds-map.json` or `data/signals.csv`. Everything is plain JSON/CSV/Markdown with stable field names ([schema](docs/map-schema.md)). The project itself was done with an AI agent driving the tools in `tools/`, which have a `--sim` mode for trying them without a car.

## Prior art and credits
- The Nissan 11-bit diagnostic address scheme and the KWP `21 80` identification read are documented by the **pyren / DDT4all** community and the **Nissan Leaf** community's address tables.
- The ECM's `F4/F6/F8` blocks are the standard ISO 14229 / ISO 27145 mirrors of OBD data.
- **comma.ai opendbc** covers the previous-generation Rogue (T32, 2018-20) broadcast CAN, not the T33.
- Checking the odometer across several modules is a known technique (e.g. OBDeleven). Nissan bulletin NTB21-063B describes the ABS mileage copy that this project located.

## Confidence and evidence
Every signal carries a confidence level and the evidence behind it: which recording, which action, which correlation. "High" means it was matched on repeated on/off cycles or on a recording it wasn't derived from. Negative results are written down too (e.g. no compression-ratio signal was found in gentle driving), so nobody has to repeat them.

## Privacy
Raw logs, voice memos and transcripts are **not** published: they contain the VIN, module serial numbers, key-fob IDs, the telematics modem's identifiers, the owner's phone name, and a usage log the key module keeps. `tools/release_check.py` loads those identifiers from your local scan results and blocks any file that contains them before release.

## Limits
- This is the **diagnostic view** through the gateway, not the internal CAN buses. Decoding the live broadcast traffic would need a tap behind the gateway.
- One vehicle, one trim, one software level. Module part numbers and software versions are in the map; a different version may differ.
- Several signals are medium confidence (marked as such); the radar distance and the AWD torque units in particular deserve a dedicated test.

## Status
Discovery complete; decoding ongoing. Next tests: hard accelerations for the VC-Turbo compression ratio, a cruise gap/set-speed hunt on the camera and radar, in-app testing of the PID pack.
