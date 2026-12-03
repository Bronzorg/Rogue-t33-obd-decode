# Decode map schema (`dbc/rogue-2026-uds-map.json`)

The map is the single source of truth. `data/signals.csv`, `data/modules.csv`, `dbc/rogue.dbc` and the PID pack are all generated from it.

## Top level
| Field | Meaning |
|---|---|
| `vehicle` | vehicle description (VIN withheld) |
| `version`, `updated` | map version and the session it was last updated in |
| `bus` | port, bitrate and notes on what the OBD port carries |
| `obd_service01_support` | supported OBD service-01 PIDs per module |
| `modules[]` | one entry per diagnostic module (below) |
| `signals[]` | one entry per decoded value (below) |
| `odometer_locations` | every place the odometer is stored |
| `not_exposed_read_only` | functions that were operated while every candidate module was polled and that no value tracked |

## `modules[]`
| Field | Meaning |
|---|---|
| `key` | module address as used in `signals[].module`: a 29-bit target address (`15`, `2D`, …) or an 11-bit request ID (`745`, …) |
| `addressing` | `29bit` or `11bit` |
| `request_id`, `response_id` | CAN IDs (hex) for physical requests and replies |
| `name`, `confidence`, `notes` | identity and how sure we are |
| `ident` | part number (`F187`), software number, supplier (`F18A`), hardware number, supplier software number/version; values shared by every car with this build (per-unit values withheld) |

## `signals[]`
| Field | Meaning |
|---|---|
| `module` | module key |
| `service` | `22` (UDS ReadDataByIdentifier) or `01` (OBD PID) |
| `did` | data identifier (hex, 4 digits) or PID |
| `name` | snake_case signal name |
| `encoding` | how to read the raw bytes after the DID: `u8`, `s8`, `u16be`, `s16be`, `u24be`, `u32be`, `f32be` (IEEE-754), `u8 bits a-b`, or a described layout for arrays/bitfields/split values |
| `scale`, `offset` | physical = raw × scale + offset (strings; empty or `?` = 1 / 0) |
| `unit` | physical unit, or a description for enums/bitfields |
| `values` | optional value table `{ "hexraw": "state" }` |
| `confidence` | `high` (repeated on/off cycles or validated on a recording it wasn't derived from), `medium-high`, `medium`, `low` |
| `evidence` | which recording/action/correlation supports it |

## Reading a signal (example)
Steering angle from the power steering: `module 742`, `did 0100`, `u16be`, scale 0.1, offset −3276.8.
1. Send `03 22 01 00` on 11-bit `0x742`.
2. The reply on `0x762` is `05 62 01 00 80 53`.
3. Decode: raw = 0x8053 = 32851, so the angle is 32851 × 0.1 − 3276.8 = **+8.3°** (left positive).
