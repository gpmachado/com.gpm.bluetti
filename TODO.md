# TODO

## Waiting for data

### EP760 (Home Battery): more readings

- Checked on 2027-01-01: the unit's last report (`getDeviceLastAlive`) has the total solar power only, no
  power per input and no grid energy.
- Wanted by the owner: power per solar input (input 4 is a separate string behind an inverter) and daily
  grid energy. Grid voltage and frequency are not needed.
- Next: the owner runs `tools/ep760_read.py` (read only, tested on an Elite 30 V2) while input 4 produces
  and while selling to the grid. Then add a Bluetooth reading to the driver, infrequent: night battery
  drain was reported with frequent polling.
- Solar inputs, one every 8 registers: type (100 DC, 101 AC), power, voltage, current from 1211, 1219, 1227
  and 1235 (input 4: confirmed on an EP2000, not on an EP760). Totals, 32-bit, low word first: 142 load,
  144 solar, 146 grid, energy 152 load, 154 solar, 156 from grid, 158 to grid.
- An EP760 was reported without Bluetooth encryption: our reader always waits for the handshake. Its
  Bluetooth name can start with PBOX or EP760.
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

- Energy sensors for the Elite 30 V2: 152 (consumption) and 156 (from grid) hold plausible totals. Compare
  them with the BLUETTI app first.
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
