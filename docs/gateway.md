# The central gateway (module 0xD4) and its event log

Public summary of a read-only analysis. Every observation comes from UDS ReadDataByIdentifier (0x22) reads in the default diagnostic session.

## What the gateway is
- **Identity** (from its own records): Sumitomo 8-channel central gateway, name record `NSumi8chGW`, part 284Z1-6RA0E, Renault-Nissan alliance software `RN-RA09B-A0057-1002`. Addressed on 29-bit `18DAD4F1` / `18DAF1D4`.
- It is the wall between the OBD port and the vehicle's internal CAN buses. The OBD port only sees diagnostics: requests to the modules are routed through, broadcast traffic is not. The one exception is a two-byte wake frame (`1B83C000`, `83 C0`) at ignition-on after sleep.
- It answers 1,564 DIDs, most of them a DID directory (the `DFxx` pages are presence bitmaps listing every DID it supports; `DFDF` is the index of populated pages).

## The event log
The gateway keeps a **non-volatile log of 500 fixed slots × 93 bytes**, readable as DIDs `0x0400-0x05F3`. Its own DID directory confirms the slot count. On this car 25 slots are used and the log has never wrapped.

### Record layout (93 bytes, big-endian)
| Bytes | Meaning | Confidence |
|---|---|---|
| 0-2 | Event time: u24 **minutes**, in the same base as the vehicle-wide minute clock (BCM DID `8005`, which counts minutes from a factory-set epoch and keeps running while the car sleeps) | medium-high |
| 3-5 | Odometer at the event, whole km (same format as the gateway's own odometer DID `C001`) | high |
| 6-7 | Record status/type (two values seen: frame record, and one initialisation record) | low |
| 9-10 | The logged frame's 11-bit CAN ID | high (value), low (field boundaries) |
| 12-13 | Unknown metadata | unknown |
| 14-21 | The logged frame's 8 data bytes | high |
| 22-89 | Zero in every record (reserved) | medium |
| 90-92 | Constant marker on written records | medium |

### What is in it on this car
- **Slot 0** is an initialisation record at 0 km, written on the day the car left the factory.
- **The other 24 records are all the same frame:** `02 21 80 FF FF FF FF FF`, a KWP2000 ReadDataByLocalIdentifier 0x80. That's the classic Renault-Nissan ECU-identification read, already documented in the pyren/DDT4all community.
- **The frames were sent to two CAN IDs:** `0x7B7` (no module on this car answers it; community address tables list it as the around-view camera) and `0x74D` (the IPDM E/R, the under-hood relay box).
- **They arrived in six bursts**, at **87, 445, 476, 562-564, 630-631 and 852-854 km**. Every burst has the same shape: `0x7B7` twice, then about a minute later `0x74D` twice. Consecutive bursts are often about a day apart (26, 26 and 25.7 h), once 13.9 h.
- **The car was being driven when it happened:** within each of the later bursts the odometer advances 1-2 km between the `0x7B7` and the `0x74D` frames, about a minute apart.
- **Our own tools did not send these frames:** none of our ~4.9 million transmitted frames use KWP service 0x21 or FF padding. Our read-only traffic did not appear in the log at any point during the project.
- **The sender is unknown.** The most likely candidate is an on-board alliance module (telematics, for example) running a scheduled identification check. An external device can't be ruled out for every event.
- **It kept firing while we weren't connected:** the two newest bursts appeared between two project sessions, with no laptop attached. (An earlier version of this page said the log was unchanged; that compared reads within sessions only.)

## How to check your own car
Read `0x0400` onward on module `0xD4` (UDS 0x22, default session) and decode with the table above. A new entry dated between two of your own reads tells you when (by the minute clock) and at what mileage the gateway saw such a request.

## What we did not do
We never sent the logged KWP frame ourselves. It's a read, but it would very likely write a new entry to the gateway's non-volatile log, and the project only reads.
