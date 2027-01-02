#!/usr/bin/env python3
"""Reads the power registers of a BLUETTI EP760 over Bluetooth, to find its PV4 input.

Read only: the single Modbus command in this file is function 3 (read). Nothing is written to
the unit's registers, and only the registers listed in BLOCKS are read. The blocks that hold the
serial number, the Wi-Fi settings or the Bluetooth password are not in that list.

The report has no serial number, Bluetooth name or address: check it, then share it.

    python3 -m pip install bleak cryptography
    python3 ep760_read.py

Another model with the same registers, by the start of its Bluetooth name: --name EL30V2

Close the BLUETTI app first, or turn Bluetooth off on the phone (the app then works through the
cloud): the unit accepts one Bluetooth connection at a time.

Registers: Patrick762/bluetti-bt-lib and hassio-bluetti-bt (MIT), and the EP2000 notes by
CanberraTinkerer. Key exchange of the encrypted units: bluetti-bt-lib and nhurman/bluetti_mqtt
(MIT). The PV4 registers are confirmed on an EP2000, not yet on an EP760.
"""

import argparse
import asyncio
import datetime
import hashlib
import os
import platform
import re
import sys

NOTIFY_UUID = "0000ff01-0000-1000-8000-00805f9b34fb"
WRITE_UUID = "0000ff02-0000-1000-8000-00805f9b34fb"
NAME_PREFIXES = ("PBOX", "EP760")
REPLY_TIMEOUT_S = 5
HANDSHAKE_TIMEOUT_S = 20

# Constants of BLUETTI's key exchange, the same for every unit (from the projects named above).
LOCAL_AES_KEY = bytes.fromhex("459FC535808941F17091E0993EE3E93D")
SIGN_KEY = int("4F19A16E3E87BDD9BD24D3E5495B88041511943CBC8B969ADE9641D0F56AF337", 16)
PEER_SIGN_POINT = bytes.fromhex(
    "04A73ABF5D2232C8C1C72E68304343C272495E3A8FD6F30EA96DE2F4B3CE60B251"
    "EE21AC667CF8A71E18B46B664EAEFFE3C489F24F695B6411DB7E22CCC85A8594"
)

# (first register, quantity). Registers of unknown meaning in between are left out on purpose.
BLOCKS = [
    (102, 1),
    (142, 8), (152, 8),
    (1200, 4),
    (1209, 6), (1218, 5), (1226, 5), (1234, 5), (1242, 5),
    (1300, 7), (1312, 4),
    (1430, 3),
    (1500, 3), (1508, 1), (1510, 3),
]

# register: (name, size in registers, scale, unit)
FIELDS = {
    102: ("Battery level", 1, 1, "%"),
    142: ("Consumption, total", 2, 1, "W"),
    144: ("PV, total", 2, 1, "W"),
    146: ("Grid, total (or PV AC?)", 2, 1, "W"),
    148: ("Inverter, total", 2, 1, "W"),
    152: ("Energy: consumption", 2, 0.1, "kWh"),
    154: ("Energy: PV", 2, 0.1, "kWh"),
    156: ("Energy: from grid", 2, 0.1, "kWh"),
    158: ("Energy: to grid", 2, 0.1, "kWh"),
    1200: ("PV block: total power", 2, 1, "W"),
    1202: ("PV block: total energy", 2, 0.1, "kWh"),
    1209: ("PV inputs", 1, 1, "count"),
    1300: ("Grid frequency", 1, 0.1, "Hz"),
    1301: ("Grid block: total power", 2, 1, "W"),
    1303: ("Grid block: energy", 2, 0.1, "kWh"),
    1305: ("Grid block: feed-in energy", 2, 0.1, "kWh"),
    1312: ("Grid phases", 1, 1, ""),
    1313: ("Grid power", 1, 1, "W"),
    1314: ("Grid voltage", 1, 0.1, "V"),
    1315: ("Grid current", 1, 0.1, "A"),
    1430: ("Consumption power", 1, 1, "W"),
    1431: ("Consumption voltage", 1, 0.1, "V"),
    1432: ("Consumption current", 1, 0.1, "A"),
    1500: ("AC output frequency", 1, 0.1, "Hz"),
    1501: ("AC output energy", 2, 0.1, "kWh"),
    1508: ("Inverter phases", 1, 1, ""),
    1510: ("AC output power", 1, 1, "W"),
    1511: ("AC output voltage", 1, 0.1, "V"),
    1512: ("AC output current", 1, 0.1, "A"),
}
for _n in range(1, 6):
    _base = 1210 + 8 * (_n - 1)
    FIELDS[_base] = (f"PV{_n} status", 1, 1, "status")
    FIELDS[_base + 1] = (f"PV{_n} type", 1, 1, "type")
    FIELDS[_base + 2] = (f"PV{_n} power", 1, 1, "W")
    FIELDS[_base + 3] = (f"PV{_n} voltage", 1, 0.1, "V")
    FIELDS[_base + 4] = (f"PV{_n} current", 1, 0.1, "A")

PV_TYPES = {100: "DC", 101: "AC"}
APP_VALUES = ["PV1", "PV2", "PV3", "PV4", "Grid (+ buying, - selling)", "House consumption", "Battery (+ charging, - discharging)"]


class MissingLibrary(Exception):
    """This unit is encrypted and the cryptography package is not installed."""


class ModbusError(Exception):
    """The unit refused a register."""


def mask(text):
    """Hides addresses and long numbers, e.g. in an error message from the Bluetooth library."""
    text = re.sub(r"\b[0-9A-Fa-f]{2}(?:[:_-][0-9A-Fa-f]{2}){5}\b", "<address>", str(text))
    text = re.sub(r"\b[0-9A-Fa-f]{8}-(?:[0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12}\b", "<id>", text)
    text = re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", "<ip>", text)
    return re.sub(r"(?:PBOX|EP760)?-?\d{8,}", "<serial>", text)


def crc16(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def read_command(unit, register, quantity):
    body = bytes([unit, 3]) + register.to_bytes(2, "big") + quantity.to_bytes(2, "big")
    return body + crc16(body).to_bytes(2, "little")


class Session:
    """Key exchange and AES of the encrypted units. Same steps as lib/ble/BluettiCrypto.js."""

    def __init__(self, peer_sign_point=PEER_SIGN_POINT):
        try:
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.asymmetric import ec, utils
            from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        except ImportError:
            raise MissingLibrary() from None
        self.ec, self.utils, self.hashes = ec, utils, hashes
        self.aes = lambda key, iv: Cipher(algorithms.AES(key), modes.CBC(iv))
        self.peer_sign_point = peer_sign_point
        self.first_key = self.first_iv = self.key = None
        self.own = ec.generate_private_key(ec.SECP256R1())
        self.peer = None

    @staticmethod
    def frame(body):
        return b"**" + body + sum(body).to_bytes(2, "big")

    def point(self, data):
        return self.ec.EllipticCurvePublicKey.from_encoded_point(self.ec.SECP256R1(), data)

    def encrypt(self, data):
        header, iv = len(data).to_bytes(2, "big"), self.first_iv
        if self.key:
            seed = os.urandom(4)
            header, iv = header + seed, hashlib.md5(seed).digest()
        enc = self.aes(self.key or self.first_key, iv).encryptor()
        return header + enc.update(data + bytes(-len(data) % 16)) + enc.finalize()

    def length(self, buffer):
        """Size of the encrypted frame at the start of buffer."""
        size = int.from_bytes(buffer[:2], "big")
        return (6 if self.key else 2) + size + -size % 16

    def decrypt(self, frame):
        size, start, iv = int.from_bytes(frame[:2], "big"), 2, self.first_iv
        if self.key:
            start, iv = 6, hashlib.md5(frame[2:6]).digest()
        dec = self.aes(self.key or self.first_key, iv).decryptor()
        return (dec.update(frame[start:]) + dec.finalize())[:size]

    def handshake(self, message):
        """Handles one key exchange message. Returns the reply, or None."""
        body = message[2:-2]
        if sum(body).to_bytes(2, "big") != message[-2:]:
            raise ValueError("handshake checksum mismatch")
        kind, data = body[0], body[2:]
        if kind == 1 and len(data) == 4:  # challenge
            self.first_iv = hashlib.md5(data[::-1]).digest()
            self.first_key = bytes(x ^ y for x, y in zip(self.first_iv, LOCAL_AES_KEY))
            return self.frame(b"\x02\x04" + self.first_iv[8:12])
        if kind == 3:  # challenge accepted
            return None
        if kind == 4 and len(data) == 128 and self.first_iv:  # the unit's public key, signed
            ecdsa = self.ec.ECDSA(self.hashes.SHA256())
            sig = self.utils.encode_dss_signature(int.from_bytes(data[64:96], "big"), int.from_bytes(data[96:], "big"))
            self.point(self.peer_sign_point).verify(sig, data[:64] + self.first_iv, ecdsa)
            self.peer = self.point(b"\x04" + data[:64])
            numbers = self.own.public_key().public_numbers()
            mine = numbers.x.to_bytes(32, "big") + numbers.y.to_bytes(32, "big")
            signer = self.ec.derive_private_key(SIGN_KEY, self.ec.SECP256R1())
            r, s = self.utils.decode_dss_signature(signer.sign(mine + self.first_iv, ecdsa))
            return self.encrypt(self.frame(b"\x05\x80" + mine + r.to_bytes(32, "big") + s.to_bytes(32, "big")))
        if kind == 6 and data == b"\x00" and self.peer:  # our key was accepted
            self.key = self.own.exchange(self.ec.ECDH(), self.peer)
            return None
        raise ValueError(f"unexpected handshake message {kind}")


class Reader:
    def __init__(self, client, session_factory=Session):
        self.client = client
        self.session_factory = session_factory
        self.session = None  # stays None on a unit without encryption
        self.incoming = bytearray()
        self.buffer = bytearray()
        self.news = asyncio.Event()
        self.error = None
        self.queue = asyncio.Queue()
        self.pump = None

    def on_notify(self, _sender, data):
        self.queue.put_nowait(bytes(data))

    async def _pump(self):
        while True:
            chunk = await self.queue.get()
            try:
                await self._consume(chunk)
            except Exception as err:  # handed to whoever waits for an answer
                self.error = err
            self.news.set()

    async def _consume(self, chunk):
        if not self.incoming and not self.buffer and chunk[:2] == b"**":
            if self.session is None:
                self.session = self.session_factory()
            await self._reply(self.session.handshake(chunk))
            return
        if self.session is None:
            self.buffer += chunk
            return
        self.incoming += chunk
        while len(self.incoming) >= 2 and len(self.incoming) >= self.session.length(self.incoming):
            size = self.session.length(self.incoming)
            plain = self.session.decrypt(bytes(self.incoming[:size]))
            del self.incoming[:size]
            if plain[:2] == b"**":
                await self._reply(self.session.handshake(plain))
            else:
                self.buffer += plain

    async def _reply(self, data):
        if data:
            await self.client.write_gatt_char(WRITE_UUID, data)

    async def _wait(self, done, seconds, message):
        deadline = asyncio.get_running_loop().time() + seconds
        while True:
            if self.error:
                raise self.error
            if done():
                return
            self.news.clear()
            try:
                await asyncio.wait_for(self.news.wait(), max(0, deadline - asyncio.get_running_loop().time()))
            except asyncio.TimeoutError:
                raise TimeoutError(message) from None

    async def start(self):
        self.pump = asyncio.create_task(self._pump())
        await self.client.start_notify(NOTIFY_UUID, self.on_notify)
        await asyncio.sleep(2)  # an encrypted unit starts its handshake by itself
        if self.error:
            raise self.error
        if self.session:
            await self._wait(lambda: self.session.key, HANDSHAKE_TIMEOUT_S, "the key exchange did not finish")
            await asyncio.sleep(1)  # the unit can still be sending

    def stop(self):
        if self.pump:
            self.pump.cancel()

    def _frame(self):
        """The complete reply in the buffer, or None while pieces are missing."""
        if len(self.buffer) < 3:
            return None
        length = 5 if self.buffer[1] & 0x80 else self.buffer[2] + 5
        return bytes(self.buffer[:length]) if len(self.buffer) >= length else None

    async def read(self, unit, register, quantity):
        self.buffer.clear()
        command = read_command(unit, register, quantity)
        await self.client.write_gatt_char(WRITE_UUID, self.session.encrypt(command) if self.session else command)
        await self._wait(self._frame, REPLY_TIMEOUT_S, "no answer")
        frame = self._frame()
        if crc16(frame[:-2]) != int.from_bytes(frame[-2:], "little"):
            raise ValueError("damaged answer (CRC)")
        if frame[1] == 0x83:
            raise ModbusError(f"refused (code {frame[2]})")
        if frame[1] != 3 or frame[2] != 2 * quantity:
            raise ValueError("unexpected answer")
        data = frame[3:-2]
        return [int.from_bytes(data[i:i + 2], "big") for i in range(0, len(data), 2)]


async def read_all(reader, unit):
    """One pass over BLOCKS. Returns ({register: word}, [problems])."""
    words, problems = {}, []
    for register, quantity in BLOCKS:
        try:
            for i, word in enumerate(await reader.read(unit, register, quantity)):
                words[register + i] = word
        except (ModbusError, TimeoutError, ValueError) as err:
            problems.append(f"{register}-{register + quantity - 1}: {err}")
            if isinstance(err, TimeoutError) and not words and len(problems) == 2:
                break  # this unit address does not answer at all
    return words, problems


async def find_unit_address(reader):
    """Some units answer on address 1, others on 0 (address 1 then gives only zeros)."""
    first = None
    for unit in (1, 0):
        words, problems = await read_all(reader, unit)
        if first is None:
            first = (unit, words, problems)
        if any(words.values()):
            return unit, words, problems
    return first


def signed(value, bits):
    return value - (1 << bits) if value >> (bits - 1) else value


def number(value, scale, unit):
    return f"{value * scale:.1f} {unit}" if scale != 1 else f"{value} {unit}".strip()


def describe(register, words):
    name, size, scale, unit = FIELDS[register]
    raw = " ".join(f"{words[register + i]:04x}" for i in range(size))
    if size == 2:
        a, b = words[register], words[register + 1]
        # The word order differs between blocks. The wrong one gives a huge number: leave it out.
        both = [signed(b << 16 | a, 32), signed(a << 16 | b, 32)]
        limit = 100_000 if unit == "W" else 10_000_000  # 100 kW, 1 GWh
        likely = [number(v, scale, unit) for v in dict.fromkeys(both) if abs(v) < limit]
        value = "  or  ".join(likely) or "?"
    else:
        word = words[register]
        if unit == "type":
            value = f"{word} ({PV_TYPES.get(word, '?')})"
        elif unit == "count":
            value = f"{word & 15} DC, {word >> 4 & 15} AC"
        elif unit == "status":
            value = str(word & 255)
        else:
            value = number(signed(word, 16), scale, unit)
    return f"{register:>5}  {name:<28}{raw:<11}{value}"


def report_lines(passes, unit, encrypted, notes, now):
    lines = [
        "BLUETTI Bluetooth reading (read only)",
        f"{now:%Y-%m-%d %H:%M}, {platform.system()}, Modbus address {unit}, {'encrypted' if encrypted else 'not encrypted'}",
    ]
    if notes:
        lines += ["", "Shown by the BLUETTI app:"] + [mask(f"  {name}: {value}") for name, value in notes]
    for when, words, problems in passes:
        lines += ["", f"--- {when:%H:%M:%S}"]
        lines += [
            describe(r, words) for r in sorted(FIELDS)
            if all(r + i in words for i in range(FIELDS[r][1]))
        ]
        lines += [mask(f"  not read: {p}") for p in problems]
        if words and not any(words.values()):
            lines.append("  every register reads 0")
    return lines


def ask_app_values():
    print("\nWhat does the BLUETTI app show right now? In watts; Enter to skip one.")
    notes = []
    for name in APP_VALUES:
        try:
            value = input(f"  {name}: ").strip()
        except EOFError:
            break
        if value:
            notes.append((name, value))
    return notes


async def find_units(scanner, seconds, prefixes):
    found = await scanner.discover(timeout=seconds, return_adv=True)
    units = []
    for device, adv in found.values():
        name = (adv.local_name or device.name or "").strip()
        if name.upper().startswith(prefixes):
            units.append((adv.rssi, name, device))
    return sorted(units, key=lambda u: u[0], reverse=True)


async def take_readings(client, samples, pause, session_factory=Session):
    reader = Reader(client, session_factory)
    try:
        await reader.start()
        unit, words, problems = await find_unit_address(reader)
        passes = [(datetime.datetime.now(), words, problems)]
        print(f"  reading 1 of {samples}: {len(words)} registers")
        while len(passes) < samples and any(words.values()):
            await asyncio.sleep(pause)
            words, problems = await read_all(reader, unit)
            passes.append((datetime.datetime.now(), words, problems))
            print(f"  reading {len(passes)} of {samples}: {len(words)} registers")
        return unit, bool(reader.session), passes
    finally:
        reader.stop()


async def run(args):
    try:
        from bleak import BleakClient, BleakScanner
    except ImportError:
        sys.exit("The Bluetooth library is missing. Install it with: python3 -m pip install bleak cryptography")

    print(f"Scanning for {args.scan} s...")
    prefixes = (args.name.upper(),) if args.name else NAME_PREFIXES
    units = await find_units(BleakScanner, args.scan, prefixes)
    if not units:
        sys.exit(f"No unit found with a name starting with {' or '.join(prefixes)}. Close the BLUETTI app, move closer and try again.")
    for i, (rssi, name, _) in enumerate(units, 1):
        print(f"  {i}. {next(p for p in prefixes if name.upper().startswith(p))}... ({rssi} dBm)")
    if not 1 <= args.pick <= len(units):
        sys.exit(f"--pick must be between 1 and {len(units)}")

    print(f"Connecting to number {args.pick}...")
    async with BleakClient(units[args.pick - 1][2]) as client:
        unit, encrypted, passes = await take_readings(client, args.samples, args.pause)

    notes = [] if args.no_questions else ask_app_values()
    now = datetime.datetime.now()
    lines = report_lines(passes, unit, encrypted, notes, now)
    path = f"bluetti_report_{now:%Y%m%d_%H%M%S}.txt"
    with open(path, "w", encoding="utf-8") as file:
        file.write("\n".join(lines) + "\n")
    print("\n" + "\n".join(lines))
    print(f"\nSaved as {path}")


def main():
    parser = argparse.ArgumentParser(description="Read only: shows the power registers of a BLUETTI EP760.")
    parser.add_argument("--name", help="start of the Bluetooth name (default: PBOX or EP760)")
    parser.add_argument("--samples", type=int, default=3, choices=range(1, 11), metavar="1-10", help="readings to take (default 3)")
    parser.add_argument("--pause", type=int, default=10, help="seconds between readings (default 10)")
    parser.add_argument("--scan", type=int, default=15, help="seconds to scan (default 15)")
    parser.add_argument("--pick", type=int, default=1, help="which unit, if several are found (default: strongest signal)")
    parser.add_argument("--no-questions", action="store_true", help="do not ask for the values shown by the BLUETTI app")
    args = parser.parse_args()
    try:
        asyncio.run(run(args))
    except MissingLibrary:
        sys.exit("This unit uses encryption. Install the library for it: python3 -m pip install cryptography")
    except KeyboardInterrupt:
        sys.exit("Stopped.")
    except Exception as err:  # library errors can contain the unit's address
        sys.exit(f"Failed: {type(err).__name__}: {mask(err)}")


if __name__ == "__main__":
    main()
