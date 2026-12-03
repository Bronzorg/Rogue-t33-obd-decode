# Contributing

Decodes from other T33-platform vehicles (Rogue, X-Trail, Qashqai siblings), other model years or other software levels are very welcome.

## Ground rules
1. **Read-only.** Only send read requests: OBD services 01/09, UDS 0x19 and 0x22, default diagnostic session. Never write, clear codes, reset, unlock security access, run routines or control I/O. `tools/readonly_guard.py` enforces this for every frame the tools send. Don't weaken it.
2. **Evidence or it didn't happen.** Every signal needs a confidence level and the evidence behind it: which recording, which action, what correlation. Repeated on/off cycles or validation on a recording the decode wasn't derived from earns "high".
3. **Privacy.** Never commit raw logs, audio, transcripts or raw DID dumps. They contain your VIN, ECU serials, key-fob IDs, modem identifiers and when you use your car. Run `python tools/release_check.py <files>` on everything you add; it must report 0 problems.

## Adding or correcting a signal
1. Edit `dbc/rogue-2026-uds-map.json` (schema: `docs/map-schema.md`).
2. Regenerate: `python tools/gen_dbc.py`.
3. Validate on your own raw logs: `python tools/validate_dbc.py logs/*.csv` (must report 0 mismatches).
4. Note the module part number and software version: a different version may encode differently.

## Reporting a different vehicle
Run `python tools/obd_scan.py ready` and `dids`, then include the module part numbers and software versions (`F187`/`F195`) in your issue, with serials and the VIN removed.
