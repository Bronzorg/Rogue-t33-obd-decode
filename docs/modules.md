# The 24 modules reachable from the OBD port

Every module that answers through the gateway, identified from its own records:
- the **name record `F011`** where the module has one;
- otherwise supplier `F18A` + part number `F187`/`F191`.

"Live DIDs" = data identifiers that answered a read and aren't identification or directory pages (full counts: `reports/coverage-session5.md`). Signals: `dbc/rogue-2026-uds-map.json`.

| Address (request → reply) | Module | Supplier / name record | Live DIDs | What it exposes (highlights) |
|---|---|---|---|---|
| 29-bit `0x15` | Engine control module (1.5 VC-Turbo) | Nissan / Hitachi Astemo | 899 | all OBD PIDs mirrored as UDS `F4pp`; rail pressure; intake-air `1106` and EGR `1143` temperatures; cruise engaged `205D`; idle-stop `2012`; gear `29A9`; status word `2B0D` (brake, cruise, not-P bits); a 24-trip event history stamped with the odometer; many speed/rpm copies |
| 29-bit `0x18` | CVT transmission | Nissan (Jatco) | 284 | CVT actual/target ratio, pulley speeds, torque-converter slip (32-bit floats); **net engine torque** in Nm `2212`; shift program normal/Eco/Sport `1124`; selector P/R/N/D/M; longitudinal accelerometer `2211` (g); coolant as relayed from the ECM `2128` |
| 29-bit `0x2D` | ABS / VDC | Nissan 47660 family | 156 | 4 wheel speeds, vehicle speed, steering angle, yaw rate, brake pressure, electronic parking brake, **odometer at 10 m resolution** |
| 29-bit `0x12` | e-VTC intake-cam actuator | Hitachi Astemo, `NHITAEVTC0` | 29 | supply voltage, coolant, run state |
| 29-bit `0x17` | VC-Turbo variable-compression actuator | Hitachi Astemo, `NHITACVCR0` | 31 | supply voltage, angle-sensor sin/cos, engine speed |
| 29-bit `0xD4` | **Central gateway** (8 CAN channels) | Sumitomo, `NSumi8chGW` | 527 | odometer, a 500-slot event log ([gateway.md](gateway.md)) |
| `745 → 765` | Body control module | Continental | 2,518 | doors, locks, belts (driver), turn-signal state, wipers, headlights, moonroof, driver window, rear window switch presses, stop-start switch, **tyre pressures** (4 wheels, ~0.735 kPa/count, plus sensor status and a probable tyre-temperature channel (low confidence)), battery voltage, minute clock |
| `744 → 764` | Climate control (dual-zone) | BHTC | 582 | driver and passenger seat-heater levels, **blower fan speed 0-7**, wheel heater, setpoint, vent mode, mode-door position, defrost, cabin/ambient temperature |
| `743 → 763` | Instrument cluster | Nissan | 85 | tachometer, speedometer, odometer, range, coolant gauge, outside temp, warning-lamp bits |
| `742 → 762` | Electric power steering | JTEKT, `NJTEKTEPS0` | 110 | steering angle (0.1°), ProPILOT steer-assist state, supply voltage |
| `752 → 772` | Airbag control unit | Veoneer, `RVEONAIRB2` | 80 | passenger belt, loop self-test values, crash-record slots (empty on this car) |
| `723 → 735` | Front radar | Bosch, `N1BOSCRAD0` ("Radar5 RN SUV") | 60 | lead-target flag and distance |
| `7DC → 7DD` | Front camera (ADAS) | ZF, `N1ZF##02A0` | 121 | vehicle speed, yaw rate (0.1 °/s), supply voltage |
| `748 → 768` | AWD coupling controller | BorgWarner, `N1BORG0260` | 92 | **drive mode**, **drivetrain fluid temperature** (°C), 4 wheel speeds, steering angle, yaw rate (0.1 °/s), rear-torque request, coolant copy, a running-time counter (10 s/count) inside a larger usage record, supply voltage |
| `79D → 7BD` | Shift-by-wire | Denso, `NDENSOCSCU` | 64 | selector position P/R/N/D, lifetime shift counter, sensor channels |
| `799 → 7B9` | Intelligent Key | Continental, `RCONTIHFM0` | 964 | door/handle states, lock state, a 0.1 s clock, event counters |
| `74D → 76D` | IPDM E/R (under-hood relay box) | Sumitomo, `RSUMITUSM0` | 1,648 | supply voltages (mV), A/C relay state, odometer |
| `747 → 767` | Navigation / infotainment head unit | Bosch, `RBOSCHNAVI` (AIVI) | 99 | network-configuration and version strings (mostly static) |
| `7CA → 7DA` | Telematics modem (NissanConnect) | Continental, "AIVC" | 382 | modem identity and last-connection timestamps (private) |
| `70C → 700` | Panasonic "CDM" (function unconfirmed) | Panasonic, `NPANASCDM0` | 124 | small signed values (sensor-like) |
| `7C3 → 7C9` | Around-view camera controller (probable) | Hitachi, `N1HITA0600` | 347 | odometer copy |
| `73D → 73E` / `7D4 → 7D5` | One Aptiv unit, two logical ECUs (function unknown) | Aptiv, `N1APTI0410` / `N1APTI0460` | 59 | mostly configuration |
| `713 → 733` | Brose actuator controller (liftgate, probable) | Brose | 133 | state flags |

## Private data the modules hold (described, never published)
- The **VIN**: in the ECM and the gateway.
- **ECU serial numbers**: in several modules.
- **Key-fob IDs and usage history**: the Intelligent Key keeps the last 32 key/ignition events with timestamps and a 16-entry odometer history; the body computer keeps a timestamped power-mode history; the IPDM keeps event timestamps.
- **Modem identifiers**: IMEI/ICCID-style values and the carrier name, in the telematics unit.
- **The paired phone's name**: in the head unit.
- **Traceability strings**: in the airbag unit.

`tools/release_check.py` blocks all of these from any file before publication.

## Readable, but only with another diagnostic session
Several modules list DIDs in their own directories that refuse a default-session read, for example the radar, the camera, the cluster, the HVAC and the ABS. Reading them would need a different diagnostic session. This project stays in the default session, so they're documented as "listed but refused" (counts in `reports/coverage-session5.md`).
