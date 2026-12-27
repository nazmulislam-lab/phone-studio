"""Pairing with a phone over Wi-Fi: scan a QR code, or type the phone's six digits.

The phone announces itself on the network, so nobody has to type an address.
"""
import re
import secrets
import string
import subprocess
import time

from . import adb

PAIRING, CONNECT = "_adb-tls-pairing._tcp", "_adb-tls-connect._tcp"
LETTERS = string.ascii_letters + string.digits


class Cancelled(Exception):
    pass


def parse_services(text):
    """(name, address) for each phone in the output of avahi-browse."""
    out = []
    for line in text.splitlines():
        p = line.split(";")
        if len(p) >= 9 and p[0] == "=" and p[2] == "IPv4" and (p[3], f"{p[7]}:{p[8]}") not in out:
            out.append((p[3], f"{p[7]}:{p[8]}"))
    return out


def find(kind):
    try:
        p = subprocess.run(["avahi-browse", "-rptk", kind], capture_output=True, text=True, timeout=8, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise adb.AdbError("Finding phones needs avahi. Run: sudo apt install avahi-utils") from None
    except subprocess.TimeoutExpired as e:
        return parse_services((e.stdout or b"").decode(errors="replace"))
    return parse_services(p.stdout)


def connect_paired(ip=None, tries=12):
    """Connect to a phone we are already paired with. Its port changes, so look it up. Returns the address."""
    error = None
    for n in range(tries):
        if n:
            time.sleep(1)
        for _name, address in find(CONNECT):
            if ip in (None, address.split(":")[0]):
                try:
                    return adb.connect(address)
                except adb.AdbError as e:
                    error = e
    raise error or adb.AdbError("Could not find the phone. Is Wireless debugging on, and is it on the same Wi-Fi?")


def reconnect(address):
    """Connect again after the app or the phone was off."""
    try:
        return adb.connect(address)
    except adb.AdbError:
        if address.endswith(f":{adb.WIFI_PORT}"):
            raise
        return connect_paired(tries=2)


class Pairing:
    """One attempt. Run wait_for_scan or use_code in a worker thread; cancel from anywhere."""

    def __init__(self):
        self.name = "studio" + "".join(secrets.choice(LETTERS) for _ in range(8))
        self.password = "".join(secrets.choice(LETTERS) for _ in range(12))
        self.cancelled = False

    @property
    def qr_text(self):
        return f"WIFI:T:ADB;S:{self.name};P:{self.password};;"

    def cancel(self):
        self.cancelled = True

    def _wait(self, wanted, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.cancelled:
                raise Cancelled
            found = [address for name, address in find(PAIRING) if wanted(name)]
            if found:
                return found
            time.sleep(.7)
        return []

    def _finish(self, addresses, code):
        error = None
        for address in addresses:  # an old announcement can linger, so try each one
            if self.cancelled:
                raise Cancelled
            try:
                adb.pair(address, code)
            except adb.AdbError as e:
                error = e
            else:
                return connect_paired(address.split(":")[0])
        raise error

    def wait_for_scan(self, on_scanned=lambda: None, seconds=300):
        found = self._wait(lambda n: n == self.name, seconds)
        if not found:
            raise adb.AdbError("Nothing was scanned. Open this window again to retry.")
        on_scanned()
        return self._finish(found, self.password)

    def use_code(self, code, address=""):
        """The six digits the phone shows. The address is only needed if the phone cannot be found."""
        code = re.sub(r"\D", "", code)
        if len(code) != 6:
            raise adb.AdbError("The code has 6 digits.")
        found = [address.strip()] if address.strip() else self._wait(lambda n: not n.startswith("studio"), 12)
        if not found:
            raise adb.AdbError("Could not find the phone. Keep the code open on the phone, and check both are on the same Wi-Fi.")
        return self._finish(found, code)
