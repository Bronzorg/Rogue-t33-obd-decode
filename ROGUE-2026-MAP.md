# 2026 Nissan Rogue: diagnostic network & signal map

Status as of **session 8**. Module table (§2) is current for all 24 modules. Signal sections 3.1-3.4 and 3.6 were written in sessions 2-4 and are kept as written (with corrections marked); **§3.5 and §4 are current; §3.7-3.9 list the session 5-8 additions**. The authoritative, complete list (148 signals) is the JSON map. Cross-validation of every signal: [`reports/deep-dive.md`](reports/deep-dive.md) (plots in `reports/plots/`). Machine-readable version: [`dbc/rogue-2026-uds-map.json`](dbc/rogue-2026-uds-map.json). Methods and evidence: [`docs/deep-dives.md`](docs/deep-dives.md) (the full internal decode log is not published). How to reproduce: [`SETUP.md`](SETUP.md).

Vehicle: 2026 Nissan Rogue, VIN `(VIN withheld)······` (WMI JN8 = Nissan Japan SUV), 1.5 L VC-Turbo 3-cylinder (engine family `TNSXT01.5E3K`), CVT, odometer 618.7-626.4 km (OBD PID A6); VIN present in ECM 0x15 and gateway 0xD4 only (cluster/HVAC VIN fields blank).

All data below was obtained **read-only**: passive capture, OBD2 service 01/09/03/07/0A and UDS `0x22` ReadDataByIdentifier, enforced by `tools/readonly_guard.py`.

---

## 1. What the OBD port is

```
           OBD2 port (pins 6/14, GND 5)
                     │  500 kbit/s classic CAN
           ┌─────────┴─────────┐
           │  "stub" segment   │  only the gateway + your tester live here.
           │  no broadcast     │  An unACKed frame is retransmitted forever
           │  traffic at all   │  (use ACK-only mode, see SETUP.md)
           └─────────┬─────────┘
                ┌────┴────┐
                │ gateway │  routes diagnostic requests only
                └────┬────┘
      ┌──────────────┼───────────────────┐
  powertrain      chassis            body / comfort / ADAS
  ECM, TCM, 12,17  ABS, EPS, airbag   BCM, HVAC, meter, keyless, ...
  (29-bit)        (29-bit + 11-bit)   (11-bit)
```

- **No broadcast frames are visible** on the port in any state tested (ignition on, idling, driving). The only non-diagnostic frame is `1B83C000` `83 C0` (DLC 2), sent once when the car wakes from sleep (logs/31); it's absent on a warm restart (logs/33).
- **Two diagnostic routes both work:**
  - 29-bit ISO 15765-4 normal-fixed: functional `18DB33F1`, physical `18DAxxF1` → reply `18DAF1xx`. Six modules.
  - 11-bit OEM pairs: request `0x7xx`, reply usually request + 0x20. Eighteen modules.
  - 11-bit `7DF` functional OBD gets **no reply**, so use 29-bit for OBD2.
- Padding: ECUs pad with `AA` (some 11-bit modules `FF` or `00`); requests padded `00` are accepted.
- Unexplained: `18DA15F1 03 22 12 C1..` (DID sweep 12C1, 12C4, … stride 3, FF padding) from an unknown on-vehicle tester; seen in logs/01, 02 and again in logs/38 (released the moment our adapter started ACKing). See the internal decode log.
- The gateway keeps a **500-slot non-volatile event log** of certain diagnostic requests, timestamped with a vehicle-wide minute clock (BCM `8005`, minutes since a factory-set epoch) and the odometer. Decode: [`docs/gateway.md`](docs/gateway.md), findings §13.

## 2. Module map (24 modules)

### 29-bit (`18DAxxF1` → `18DAF1xx`)

| Addr | Module | Part no. (F187) | Supplier (F18A) | VIN in module | Confidence |
|---|---|---|---|---|---|
| 0x15 | **Engine control module (ECM)** | 237036RE1A | A604 | yes | high |
| 0x18 | **CVT transmission control (TCM)** | 310F6X231B | A64 | FF | high |
| 0x2D | **ABS / VDC actuator & electric unit** | 476604MU5C | B408 | zeros | medium |
| 0x12 | **e-VTC actuator controller** (electric intake cam timing, Hitachi) | 237F06RC1C | A604 | zeros | high |
| 0x17 | **VCR actuator controller** (VC-Turbo variable compression, Hitachi) | 237H06UA1B | A604 | zeros | high |
| 0xD4 | **Central gateway** (Sumitomo, 8 CAN channels; Renault-Nissan) | 284Z16RA0E | A306 | yes | high |

### 11-bit (request → response)

| Req → Resp | Module | Part no. | Supplier | Confidence |
|---|---|---|---|---|
| 745 → 765 | **Body control module (BCM)** | 284B26RA9D | Continental | medium-high |
| 744 → 764 | **HVAC / auto A/C amplifier** (dual-zone) | 277606MU6F | BHTC | high |
| 743 → 763 | **Combination meter (cluster)** | 248106RF5C | B517 | high |
| 742 → 762 | **Electric power steering** (JTEKT; `F011` NJTEKTEPS0) | 490014MT7C | A202 | high (session 5) |
| 752 → 772 | **Airbag control unit** (Veoneer; `F011` RVEONAIRB2) | 988204MX0A | 1271 | high (session 5) |
| 799 → 7B9 | **Intelligent Key / hands-free module** (`F011` RCONTIHFM0) | 285E26RR2C | Continental | high (session 5) |
| 713 → 733 | Brose actuator, most likely the power liftgate (284G0-4MT5A) | – | Brose | low-medium (session 5) |
| 723 → 735 | **Front radar** (Bosch; `F011` N1BOSCRAD0) | 988907JA4A | Bosch | high (session 5) |
| 747 → 767 | **Navigation/infotainment head unit** (Bosch; `F011` RBOSCHNAVI, AIVI) | 2591A4MT1D | Bosch | high (session 5) |
| 748 → 768 | **AWD coupling controller** (BorgWarner; `F011` N1BORG0260) | 387607LA2A | 15RF | high (session 5) |
| 74D → 76D | **IPDM E/R** (Sumitomo USM; `F011` RSUMITUSM0) | 284B76RA2A | A306 | high (session 5) |
| 70C → 700 | Panasonic "CDM" (`F011` NPANASCDM0), function unconfirmed | 285T36RA6A | A701 | medium/low (session 5) |
| 79D → 7BD | **Shift-by-wire control unit** (Denso; `F011` NDENSOCSCU) | 310386RA5C | A427 | high (session 5) |
| 7C3 → 7C9 | Hitachi unit (`F011` N1HITA0600), probably the around-view camera controller | 284E74MU0A | A604 | low-medium (session 5) |
| 7CA → 7DA | **Telematics control unit** (AIVC, NissanConnect; SIM active) | 282759JM6B | Continental | high (session 5) |
| 7DC → 7DD | ZF ADAS unit, most likely the front camera (`F011` N1ZF##02A0; not the radar, see 723) | 284624MK1D | ZF | medium (session 5) |
| 73D → 73E, 7D4 → 7D5 | **One Aptiv unit, two logical ECUs** (`F011` N1APTI0410 / 0460), function unknown | 284N04MT0B | Aptiv | high (one unit) / low (function) |

## 3. Signal map

### 3.1 ECM (0x15): standard OBD2

- **Service 01:** 56 PIDs supported. Chain: `00`, `20`, `40`, `60`, `80`, `A0`, last range `A0` = A6 only. Full list in `reports/pid-support.json`; formulas in `tools/diag.py`. Highlights: 0C rpm, 0D speed, 04/43 load, 05 coolant, 5C oil temp, 0B MAP, 33 baro, 46 ambient, 10 MAF, 11/45/47/4C throttle, 49/4A pedal, 42 module voltage, 2F fuel level, 44 commanded lambda, 6D rail pressure (≈12 MPa at idle, DI), 9D fuel rate, 9E exhaust flow, 62/63/8E torque, 68 IAT ×2, 6B EGR temp, A6 odometer.
- **Service 09:** VIN, 7 CALIDs + CVNs, IUPR, ECU name `ECM-EngineControl`, 09 13 `TNSXT01.5E3K`.
- **DTCs:** none stored, pending or permanent (session 2).
- **TCM (0x18)** also answers *functional* service 01 for 01 04 05 0C 0D 11 1F 21 41 42 45 47, but refuses physical service 01/09 (NRC 0x11) and skips some PIDs intermittently.

### 3.2 ABS / VDC (0x2D): UDS `22 DID`

194 DIDs answer (scan in `reports/didscan-2D.json`).

| DID | Signal | Decode | Confidence |
|---|---|---|---|
| `4B00` | wheel speed **FL** | u16 BE × 0.01 km/h | high |
| `4B01` | wheel speed **FR** | u16 BE × 0.01 km/h | high |
| `4B02` | wheel speed **RL** | u16 BE × 0.01 km/h | high |
| `4B03` | wheel speed **RR** | u16 BE × 0.01 km/h | high |
| `4B04` | vehicle speed (ABS) | u16 BE × 0.01 km/h | high |
| `120C`/`120D`/`120E`/`120F` | wheel speeds FR/FL/RR/RL, second unit | u16 BE ÷ 175.7 km/h (= ×0.005692), R² ≥ 0.9999 vs 4B0x in 3 drives | high |
| `0100` | **steering wheel angle** | (u16 BE − 0x8000) × 0.1 °, **left positive**; lock +462° / −452°; `FFFF` = invalid (engine off). Kinematic steering ratio 15.0-15.3 in 3 drives confirms the scale | high |
| `4B11` | brake pedal switch | 0 released, 1 pressed | high |
| `4B0E` | brake pressure | u8; deceleration ≈ 0.082 m/s² per count in 3 drives, consistent with **1 bar/count** (unconfirmed) | medium |
| `4B59` | VDC off | 0x00 on, 0xFF off | medium-high |
| `4B35` | VDC status bitfield (8 B) | B0.2, B1.6, B6.4 clear while VDC off | medium |
| `4B0C` | **yaw rate** | (u16 BE − 1000) × ≈0.1 °/s, left positive; R² 0.93-0.95 vs yaw from rear wheel speeds | medium |
| `4B4E`, `012F` | brake-related dip / steering-motion flag | see the internal decode log | low |

### 3.3 TCM (0x18): UDS `22 DID`

1,321 DIDs answer, but 1,024 of those are history-like 32-byte pages `DF`/`EC`/`ED`/`EE`, which leaves 297 core DIDs. `21xx`/`22xx` values are **IEEE-754 float32 big-endian in physical units**. Many come in near-identical pairs (raw/filtered or commanded/actual).

| DID | Signal | Decode | Confidence |
|---|---|---|---|
| `1119` | **selector position** | 1 P, 2 R, 3 N, 4 D, 20-25 = manual M1-M6 | high |
| `1380` | inhibitor switch raw | bits 7-4: P 1111, R 0110, N 1100, D 0000 | medium-high |
| `1302` | brake switch (bit 7), accelerator-released (bit 6) | bitfield | medium-high |
| `2204` (`220F`) | engine speed | f32 rpm | high |
| `2201` (`220C`) | turbine / primary pulley speed | f32 rpm | medium-high |
| `220E` (`2203`) | secondary (output) pulley speed | f32 rpm, **41.56 rpm per km/h** (R² 0.9999, 3 drives) | high |
| `2210` | **CVT actual ratio** | f32, 0.403 (97 km/h) … 2.92 moving, 3.25 at standstill; = `2201`/`220E` (R² 0.9995) | high |
| `2218` | CVT target ratio | f32 | medium |
| `2180` | torque-converter slip | f32 rpm | high |
| `2216` | torque-converter torque ratio | f32, 1.00 coupled … 2.34 stall | medium-high |
| `2102` | vehicle speed | f32 km/h, k 1.002-1.008 vs OBD | high |
| `2101`, `2103`, `2104` | speed variants, 0.92-0.97 × OBD speed (different sources/filters) | f32 km/h | medium |
| `2128` | ~~CVT fluid temperature~~ **engine coolant as relayed to the TCM** (corrected, session 7) | f32 °C | high |

Manual-mode virtual gear ratios (from `2210`): M1 ≈ 2.0-2.6, M2 ≈ 1.6-1.7, M3 ≈ 1.27-1.38, M4 ≈ 0.95-1.17, M5 ≈ 0.82-0.87, M6 ≈ 0.77.

### 3.4 BCM (11-bit 0x745 → 0x765): UDS `22 DID`

2,789 DIDs answer (`reports/didscan-745.json`). Only one DID per request (multi-DID reads get NRC 0x13), ~95 DID/s. 2,460 short DIDs polled during body actions; 60 changed. Fast-poll list: `tools/requests/bcm-745-changed.txt`.

| DID | Signal | Values | Confidence |
|---|---|---|---|
| `6163` (= `6164`, `6165`) | **any door open** | 00 closed, 80 open; `61CC` inverse (0a/00) | high |
| `60B7` (+ `61B3`, `60FD` 01/02) | **rear right door open** | 00/80 | high |
| `60B5` (+ `61B2`, `60FC` 01/02) | **rear left door open** | 00/80 | high |
| `6162` | door/courtesy status | 04 closed, 05 a door open, 02 seen at ignition off | medium |
| `4191` (+ `4027`, `402A`, `402C`, `402F`, `4032`, `4034`) | **doors locked** | 00 unlocked, 80 locked; `60A9` inverse | medium |
| `4036`, `4037` | event-history shift buffers (one entry per lock/unlock or power event) | 10 bytes | medium |
| `6290` | **turn-lamp output** | 00 off, 01 left lit, 02 right lit (blinks at ~1.3 s) | high |
| `60A1` | **turn stalk** | base 0x20; 0x30 left, 0x28 right | high |
| `600E` (= `6286`) | turn stalk, left | 00/80 | high |
| `6012` | **front wiper mode** | 00 off, 01 low, 02 medium, 03 high, 04 mist/single | high |
| `605E` | wipe pulse (park switch) | 01 during each wipe | medium-high |
| `627F` / `627E` / `6284` / `605B` / `605F` / `60A4` / `625A` | wiper low / high / active / … | see the internal decode log §11 | medium |
| `6015` | **headlight switch** | 03 AUTO, 02 low beam, 01 intermediate | medium |
| `60A0`, `60A2` | lighting/wiper status bytes | see the internal decode log §11 | low-medium |
| `8000` | **battery voltage** | u16 × 0.01 V (≈ OBD 0142 × 0.94 + 0.87 V); `60B0` = same × 10/32768 V | medium-high |
| `6224`, `8005` | minute counters | u8 / u32, +1 per minute | medium |
| `60C7`, `6353`, `8003`, `6034`, `606C`, `6188` | power-state change at ignition off/on | | medium |

### 3.6 ECM manufacturer DIDs, engine satellites, cluster, HVAC, gateway (session 4)

Scanned engine-off/on and value-matched to known references (odometer, OBD PIDs, temperatures, voltage); every claim adversarially verified (findings §12.2).

**Shared odometer:** DID value `000272` = 626 km appears identically in ECM `F0D0`, HVAC `744 F0D0`, cluster `743 0E01` and gateway `D4 C001` -- one broadcast odometer, agreeing with OBD PID A6 (626.4 km).

| Module | DID | Signal | Decode | Conf. |
|---|---|---|---|---|
| ECM 15 | `120C` | fuel rail pressure, actual (DI) | u16 × 0.305 kPa; = OBD 016D, r=1.000 | high |
| ECM 15 | `142A:142B` | fuel rail pressure, commanded | u16 × 10 kPa | high |
| ECM 15 | `142C:142D` | control-module voltage | u16 × 0.001 V | high |
| ECM 15 | `140B:140C` / `1219` | engine speed | PID-0C ÷4 / u16 rpm | high / medium |
| ECM 15 | `111A` | rear O2 (B1S2) voltage | u8 × 0.005 V | high |
| ECM 15 | `1103` | battery voltage | u8 × 0.08 V | medium |
| ECM 15 | `120D`/`120F` | accel-pedal / throttle sensor volts | u16 × ~5 mV | medium |
| ECM 15 | `1101`/`111F` | coolant / oil temp (CONSULT) | u8 − 50 °C | medium |
| ECM 15 | `F4pp` | **UDS mirror of every OBD service-01 PID** (answer key for encodings) | per J1979 | high |
| ECM 15 | `F808`,`3401-3441`,`F6A2-A4` | IUPR counters, per-cylinder misfire monitors | counters | high/med |
| ECM 15 | `F816`-`F819` | ignition-cycle, distance, run-time, fuel-consumed trackers (since-clear, lifetime) | u16/u32 pairs | medium |
| cluster 743 | `0E04` | coolant gauge | u8 − 40 °C | high |
| cluster 743 | `0E08` | range to empty | u16 km (scale TBC) | medium |
| cluster 743 | `0E09` | outside air temp | u8 × 0.5 − 40 °C | medium |
| HVAC 744 | `4009` | cabin temperature | u16 × 0.1 − 40 °C | high |
| HVAC 744 | `400A` | ambient temperature | u16 × 0.1 − 40 °C | medium |
| 0x12 e-VTC | `2003` | coolant temp (from ECM) | u8 − 40 °C | high |

**Engine satellites (ECM-managed):** `0x12` is the **e-VTC** (electric intake valve-timing) controller (`F011` = `NHITAEVTC0`), `0x17` is the **VCR** variable-compression-ratio actuator controller (`NHITACVCR0`) -- the signature actuator of the VC-Turbo engine. The ECM even stores their part-number suffixes (`1705`='6RC1C', `1706`='6UA1B'). Their DIDs hold supply voltages, received coolant/rpm, and (0x17) raw angle-sensor sin/cos pairs.

**Gateway:** `0xD4` is the **Sumitomo 8-channel central gateway** (`NSumi8chGW`) -- the module between the OBD port and the internal buses. Its `04xx`/`05xx` ranges are a ~500-entry × 93-byte frame/event ring buffer; `C001` is the odometer.

### 3.5 Not yet decoded (current)

- **Not exposed read-only** (all candidate modules polled while operating them): interior/dome lamps, the door-light setting, window positions and the front-passenger window switch, the power seat, the cruise gap and set speed.
- **Not found yet:** the CVT's own fluid temperature (TCM `2128` is coolant; AWD `0156` is a drivetrain fluid temperature), the VC-Turbo compression ratio, the physical scale of the AWD torque request.
- **Behind the gateway:** broadcast CAN needs a physical tap on an internal bus.

## 4. Next steps

1. Start every session with `obd_scan.py ready` (see SETUP.md §0), and diff the gateway log (`D4 06FE`, `0400`+) against the previous read.
2. VCR-only fast capture (module `0x17` alone, ~50 Hz per value) during 2-3 hard accelerations: compression ratio.
3. Closing gateway bracket with the ignition ON after every drive.
4. 2-3 hard accelerations polling VCR `0x17` + ECM `12A6`/`1169`: compression ratio vs the high-load switch.
5. Parked EPS test (slow turn, push against lock, quick flick): torque vs rate channels.
6. Note the pump litres at the next fill-up (fuel-level scale).

### 3.7 Sessions 5-6 additions (map v0.6.0)

Full detail with encodings, value tables and evidence: `dbc/rogue-2026-uds-map.json` (and `dbc/rogue.dbc`, generated by `tools/gen_dbc.py`).

| Area | Signals (module DID) |
|---|---|
| Drive / chassis | drive mode `748 0152`; cruise engaged `15 205D`; ProPILOT steer assist `742 01E4`; engine auto-stopped `15 2012`; shift-by-wire `79D 1101`; ECM gear `15 29A9`; EPS steering angle `742 0100`; AWD steering `748 0132`, wheel speeds `748 0103-0106`, rear-torque request `748 0101`, rpm `748 0155`; TCM longitudinal accel `18 2211`; EPB `2D 4D1F` |
| ADAS | radar target status `723 6330`, lead distance `723 6332`; camera speed `7DC 2402`, yaw `7DC 2405` |
| Body | driver belt `745 60B8`; passenger belt `752 A002` byte 12; locks `745 4191`; turn-signal flashing `745 625C/625D` (either side; side in `6290`); doors `745 6026`, `799 612A`; liftgate `745 609B`; moonroof `745 61AB`; driver window `745 618D`; auto stop-start off `745 60D1` |
| Climate | driver seat heater `744 444E`; wheel heater `744 433B`; setpoint `744 4004`; vent mode `744 4338`; front defrost `744 4134`; HVAC on `744 424A`; ECO `744 4266` |
| Dash | tachometer `743 0E02`; speedometer `743 0E00`; odometer `743 0E01`; lamp field `743 0E07` |
| Power / time | supply voltages `748 0100`, `742 012F`, `7DC 2065`, `74D 1158/1159`; minute clock `745 8005` (+ copies); keyless 0.1 s clock `799 6134` |
| Not exposed read-only | see §3.5 |

### 3.8 Session 7 additions (map v0.7.0; every item independently re-verified before merging)

| Area | Signals (module DID) |
|---|---|
| Drive mode / gear | CVT shift program `18 1124` (0 normal, 1 Eco, 2 Sport); ECM reverse `2B23`, P or N `2B06`; TCM manual mode `111B`; cluster not-in-P `743 0E0F` b3 |
| Engine | intake air temp `15 1106` (raw − 50 °C); EGR temp `15 1143` (raw − 50 °C); module voltage `15 29FE` (0.01 V); status word `15 2B0D` (brake, cruise, not-P bits) |
| Powertrain | **net engine torque** `18 2212` (f32 Nm); accelerator opening `18 2106` (f32 %); coolant as relayed: TCM `2128` (corrected), AWD `0154` |
| Chassis | yaw rate AWD `748 0136` and camera `7DC 2405` (0.1 °/s); EPS second steering angle `742 0103` |
| Climate | **blower fan 0-7** `744 4337`; **passenger seat heater** `744 4450`; mode-door position `4231`; HVAC-on / vent-mode copies `425D`, `4005` |
| Body | rear window switch presses `745 61A1` (left) / `61A2` (right): 01 up, 02 down; key-module lock state `799 411E`; shifter supply voltage `79D 2102` (0.082 V) |
| Documented, not single signals | tyre pressures BCM `6304-6307` (see §3.9) + `6215`; AWD `DA70` usage record with a 10 s running-time counter; ECM 24-trip event history `1715-172C` (odometer-stamped); ECM high-load switch `12A6`/`1169` |

### 3.9 Session 8 additions (map v0.8.0, 148 signals; cold-start commute, all 24 modules)

| Signal | Module DID | Encoding | Evidence |
|---|---|---|---|
| Drivetrain fluid temperature | `748 0156` | u8 °C | equal to coolant at cranking (soak), then lags it by 13-26 min |
| Tyre pressure FL / FR / RL / RR | `745 6304` / `6305` / `6306` / `6307` | u16 × 0.735 kPa (gauge); 0x03FF = no data | 8 dash readings, max error 0.6 psi |
| Tyre temperature (probable) | `745 6215` | 4 × u8, ≈ raw − 27 °C (offset unconfirmed) | rises and saturates with warming |
| Correction | `745 625C/625D` | turn signal flashing (either side) | lit for single left and right signals |
| Removed | `723 0110` b7 | was "Eco/Sport flag" | inverted on fresh data |

