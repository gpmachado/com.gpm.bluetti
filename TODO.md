# TODO

## Waiting for data

### EP760 (Home Battery): more readings

- Checked on 2027-01-01: the unit's last report (`getDeviceLastAlive`) has the total solar power only, no
  power per input and no grid energy.
- Wanted by the owner: power per solar input (input 4 is a separate string behind an inverter) and daily
  grid energy. Grid voltage and frequency are not needed.
- Next: a test version reading over Bluetooth, read-only and infrequent (night battery drain was reported
  with frequent polling). The owner agreed to test. Registers: bluetti-bt-lib PR 120 (still open): solar
  inputs 1-3 at 1212, 1220, 1228; grid energy totals at 156 (import) and 158 (export). Input 4 is not mapped.
- `powerFeedBack` repeats the grid input, so "Grid feed-in" shows a copy of it. Needs a report taken while
  the unit really exports: then fix or remove that reading, and check the battery power during export.

### Other portable models

- Only the Elite 30 V2 is tested. Collect 0.5.8+ reports: powers, battery health, firmware.
- Register maps in bluetti-bt-lib: Elite 100 V2, Premium 100 V2; Elite 200 V2 in PR 116 (open).

## Only if someone reports it

- **"Unexpected handshake message" over Bluetooth:** the unit restarts the key exchange inside the
  encrypted channel; the read fails and is retried later. Fix: bluetti-bt-lib PR 99.
- **Power station not found over Bluetooth:** Homey repeats cached advertisements and seems to scan afresh
  only every 30-40 s, so our retry after 5 s may see the same list. Also log units that advertise without
  a name (BLUETTI manufacturer ID, hassio-bluetti-bt PR 264).
- **Bluetooth stops answering after days of reads every 30 s:** reported elsewhere for V2 units. Add a
  warning to the setting, or drop the 30 s option.

## Ideas

- Charging mode (2020), power lifting (2021), ECO limits (2015-2019): commands that change how the unit
  behaves, so only on request.
- Local Modbus TCP for models that have it (Apex 300, AC200L, AC300, AC500...), if owners show up.
  Reference: bluetti-community/hassio-bluetti-modbus.

## Decisions (don't redo)

- **No Modbus TCP on the Elite 30 V2:** it refuses port 502 and has no web page (tested 2026-12-02).
- **No local cloud replacement (ha-bluetti-lan):** needs a DNS or routing change on the user's network,
  and the readings stop when that server stops.
- **No MQTT with the BLUETTI app's identity.**
- **Never read or log the Wi-Fi settings block (registers from 12000):** it seems to hold the password.
- **Grid voltage only while Bluetooth is the power source:** read less often, an old value would hide a
  power cut. 0 V in a power cut confirmed on 2026-12-25.
- **Pushes give powers and the AC switch only:** battery level, DC and times still come from the cloud
  reading, at most one a minute.
