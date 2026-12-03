# How the signals were found, and what turned up

Six sessions, 94 raw recordings, ~2.85 million diagnostic replies. This page explains the methods, the results, the corrections we had to make, and the dead ends.

## 1. Discovery: what exists
- **Address sweeps** (29-bit `18DAxxF1` and 11-bit `0x700-0x7E7`) found 24 modules. Each was identified from its own records (`F011` name record where present, else `F18A` supplier + `F187` part number).
- **Full DID sweeps** of every module over 0x0000-0xFFFF, read-only, several modules concurrently: **9,453 live data identifiers**.
- Many modules publish a **DID directory** (`DFxx` presence bitmaps plus a `DFDF` index). Reading it gives the module's own list of DIDs in seconds, which is a good shortcut. It isn't complete, though: one module answered 267 DIDs it doesn't list, so the full sweep stays the completeness check.
- Some modules list DIDs that **refuse a default-session read**. They'd need another diagnostic session, which this project doesn't use.

## 2. Classification: what changes
`tools/observations.py` extracts every reply from every recording (engine off/on, cold/warm, parked/driving, different days):
- **8,735 of 9,525 items (92 %)** were seen in at least two recordings. **7,574 never changed**: configuration, calibration or history. **1,161 changed**: the live signals.
- The tool also finds **lifetime counters** (values that only ever increase). That's how the ABS odometer (below) and the shift counter turned up.

## 3. Button tests: narrated actions
The owner operates something and says what they're doing into a phone voice memo. The laptop polls every candidate module concurrently and says "Sync" at t = 0. Whisper transcribes the memo with word timestamps, and `tools/action_match.py` finds the values that held one state during the narrated action and another before and after it.
- **Two-pass method:** a slow pass over full lists (hold each state ≥ one poll round, ~30 s for the body computer), then a fast pass over candidates. **Lesson:** build the fast list from complete candidate lists, not only from what changed in pass 1. A short action that pass 1 sampled too slowly never shows up there.
- **Decoded this way:** both seat belts, the driver seat-heater level, the wheel heater, temperature setpoint (0.5 °C, LO/HI), vent mode, defrost, HVAC on, door locks, turn lamps and hazards, every door, liftgate, moonroof, driver window, auto stop-start, the parking brake, and the dash warning-lamp bits (high beam, turn, parking brake).
- **Not exposed read-only:** interior/dome lamps, the door-light setting, window positions and the front-passenger window switch, the power seat, and the cruise gap/set speed. Every live value of every candidate module was polled while these were operated, and nothing moved. (The **rear window switch presses** turned out to be readable; see §6.)

## 4. A narrated drive: correlation against physics
`tools/correlate_drive.py` decodes every changing value in every plausible way (u8/s8/u16/s16/u24/u32/f32 at every byte offset). It then correlates each one against physical references the ECM exposes (speed, rpm, pedal, throttle, load, airflow, fuel rate, temperatures), against steering, and against derived signals (acceleration, a yaw proxy). Results:
- **Drive mode** (Auto/Sport/Eco/Snow/Off-road) shows up in the AWD controller. The HVAC and the steering react to it too.
- **ProPILOT, from outside:** cruise engaged (ECM), steering assist active (EPS), the radar's lead-target flag and distance (0.6-133 m; medium confidence).
- **Idle-stop:** a 73-second engine auto-stop at a red light, visible in four modules at once.
- **The AWD unit is a sensor hub:** four wheel speeds, its own steering angle (opposite sign), yaw/lateral channels, engine rpm, and a rear-torque request that rises with the pedal ([chart](../reports/plots/awd-torque-vs-pedal.png)).
- **38 values move in lockstep with vehicle speed** across 7 modules ([chart](../reports/plots/speed-copies.png)).
- **Steering angle:** the EPS, ABS and AWD agree. EPS and ABS are within 1° at full lock (+462 / −453°) ([chart](../reports/plots/steering-three-modules.png)).
- **A longitudinal accelerometer** in the transmission controller, and the cluster's live tachometer and speedometer.

## 5. Counters across days
- **The odometer is stored in 10 modules (14 locations).** One is a 10-metre-resolution copy in the ABS unit, matching a Nissan service bulletin that says T33 mileage is also kept in the ABS. All copies agree (the whole-km copies truncate, the ABS copy reads 10 m steps). That makes the car easy to check for rollback.
- **A lifetime shift counter** in the shift-by-wire unit (+1 per gear change).
- **A vehicle-wide minute clock** (body computer) keeps running while the car sleeps. Several modules hold live copies of it, and the key module runs its own 0.1-second clock.

## 6. Validation of the outputs
- **DBC:** `tools/validate_dbc.py` decodes 427,543 real reply frames from 13 recordings with cantools and compares each against an independent decode from the map: **0 mismatches, all 138 DBC signals exercised.** This check caught two map entries where a 16-bit value is split across two 1-byte DIDs. A separate guard in `tools/gen_dbc.py` now rejects value tables with keys that can't fit the signal: it caught two legacy tables written in decimal instead of hex (the VDC off state, and the manual gears M1-M6).
- **Fresh-data validation:** locks, turn lamps, gear selector, steering and supply voltages were each confirmed on a recording the decode wasn't derived from.

## 6b. A second analyst, then independent verification
A separate AI session mined all 2.85 M replies at the desk (no car time) and proposed 22 signals and several corrections. Every claim was then re-derived with independent code against the raw-log reply table, using strict time pairing and other logs where possible, before anything was merged:
- **15 verified, 4 verified with caveats, 3 only partly** (adjusted before merging: a Park/Neutral flag downgraded to medium; one status bit's meaning left open; a shifter-voltage scale corrected from 0.08 to 0.082 V).
- **New and verified:**
  - the CVT's own shift program (normal/Eco/Sport) following the drive mode (760/760 samples);
  - **net engine torque in Nm** from the transmission controller (1.00 × the ECM's actual−friction torque, r 0.98);
  - **blower fan speed 0-7** and the **passenger seat heater** level;
  - intake-air and EGR temperatures;
  - the AWD yaw rate at 0.1 °/s, which also fixed the camera's yaw scale (1:1, r 0.99);
  - **rear window switch presses** (matched to the narration within half a second);
  - **tyre-pressure readings** for all four wheels (scale pinned in §6c).
- **Proposed but already known:** one signal was already in the map and one "unit correction" was already applied. Lesson: compare against the current map, not an old backup.

## 6c. A cold-start commute, every module at once
A 39-minute drive from a cold start, polling all 24 modules concurrently (~550 requests/s under per-module rate caps; 915,000 values):
- **Fluid vs coolant:** two values that track coolant exactly were confirmed as coolant copies. An AWD value read 15 at cranking against coolant's 14 (the same overnight soak), stayed flat while coolant climbed, and reached 50/60/70 °C 13-26 minutes after the coolant: **a drivetrain fluid temperature in °C** (`748 0156`, most likely the AWD coupling oil).
- **Tyre pressures:** the owner read the dash twice (30/30/27/27 and 31/31/28/28 psi). The BCM values fit **0.735 kPa per count** (max error 0.6 psi) and rose as the tyres warmed. A second channel that climbs and levels off with warming looks like **tyre temperature** (offset unconfirmed).
- **Fresh-data re-check of the second analyst's signals:** 15 confirmed (incl. the CVT shift program across all five drive modes and the net torque). **One failed:** a radar value proposed as an Eco/Sport flag came out inverted on the new drive, so it was removed.

## 7. Corrections we made (kept honest)
- **"CVT fluid temperature" was engine coolant.** An early, medium-confidence decode rested on one log where the value rose 87 → 94 °C. With the ECM's coolant polled alongside, it matches coolant to 0.16 °C on average over a full warm-up; a fluid temperature would lag by tens of degrees. The real CVT fluid temperature is not found yet.
- **The gateway log did grow.** It had been reported unchanged because reads were compared only within sessions; diffing the end of one session against the start of the next showed two new bursts.
- **"Left/right turn lamp" bits** were both lit for any single turn signal on the commute. They had been named from a hazard test, where both sides flash; they now mean "turn signal flashing", and a different value gives the side.
- **A radar "Eco/Sport flag"** proposed from one drive failed on the next and was removed.
- **A 16-entry odometer history** in the key module had been reported as "five copies of the odometer" from a truncated read.
- **A "last engine start" timestamp that wasn't.** Two modules held a value that matched the time of a restart. Comparing many reads showed it always equals the *current* minute: it's a clock copy. Our "prediction confirmed" had been circular, because any clock copy would have passed it. Lesson: before calling a value an event timestamp, check whether it simply equals "now".
- **Adapter error frames that looked like traffic.** CAN IDs 0x004/0x008/0x020/0x040 in early logs are SocketCAN error frames reported by the adapter (controller state, protocol error, no-ACK, bus-off), not vehicle messages. The tools now label them `Err`.
- **The radar "object list"** guessed from a parked scan turned out to be static.
- **The odometer count** was first understated (8 modules), then recounted from the data (10 modules / 14 locations).

## 8. Dead ends (so nobody repeats them)
- **VC-Turbo compression ratio:** no value in the ECM tracks load like an 8:1-14:1 ratio during gentle driving. The next try should poll the VCR actuator (`0x17`) during a few hard accelerations.
- **CVT fluid temperature:** the CVT's own is still not found among the TCM values polled (the earlier candidate was coolant). A drivetrain fluid temperature *was* found in the AWD unit (§6c).
- **Cruise gap and set speed:** not found in the engine, transmission, steering, AWD, cluster or shifter modules. The camera and radar are the remaining candidates.
- **Throttle mapping by drive mode:** confounded by speed and conditions in a single drive. No claim made.
