"""Pairing tests with a pretend phone announced on the network (needs avahi); no phone needed."""
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone_studio import adb, pairing  # noqa: E402


class PairingTest(unittest.TestCase):
    def setUp(self):
        self.calls, self.shown, self.real = [], [], (adb.pair, adb.connect)
        adb.pair = self.pair
        adb.connect = self.connect
        self.refuse = set()

    def tearDown(self):
        adb.pair, adb.connect = self.real
        for p in self.shown:
            p.terminate()
            p.wait()

    def pair(self, address, code):
        port = address.split(":")[1]
        if port in self.refuse:
            raise adb.AdbError("refused")
        self.calls.append(("pair", port, code))

    def connect(self, address):
        port = address.split(":")[1]
        if port in self.refuse:
            raise adb.AdbError("refused")
        self.calls.append(("connect", port))
        return address

    def announce(self, name, kind, port):
        self.shown.append(subprocess.Popen(["avahi-publish", "-s", name, kind, str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

    def test_scan(self):
        job, scanned = pairing.Pairing(), []
        self.announce("adbOTHER", pairing.PAIRING, 40001)  # someone else pairing at the same time
        threading.Timer(1.5, lambda: (self.announce(job.name, pairing.PAIRING, 40002), self.announce("adbME", pairing.CONNECT, 40003))).start()
        address = job.wait_for_scan(lambda: scanned.append(1), 20)
        self.assertEqual(self.calls, [("pair", "40002", job.password), ("connect", "40003")])
        self.assertTrue(address.endswith(":40003") and scanned)

    def test_six_digits_find_the_phone(self):
        self.refuse |= {"40001", "40008"}
        self.announce("adbGONE", pairing.PAIRING, 40008)  # a phone that is no longer waiting
        self.announce("adbME", pairing.PAIRING, 40004)
        self.announce("adbME", pairing.CONNECT, 40005)
        pairing.Pairing().use_code("123 456")
        self.assertEqual(self.calls, [("pair", "40004", "123456"), ("connect", "40005")])

    def test_wrong_length_code(self):
        with self.assertRaisesRegex(adb.AdbError, "6 digits"):
            pairing.Pairing().use_code("12345")

    def test_reconnect_when_the_port_changed(self):
        self.refuse.add("40006")
        self.announce("adbME", pairing.CONNECT, 40007)
        time.sleep(1)
        self.assertTrue(pairing.reconnect("192.0.2.1:40006").endswith(":40007"))

    def test_cancel_stops_quickly(self):
        job = pairing.Pairing()
        threading.Timer(.5, job.cancel).start()
        t = time.monotonic()
        with self.assertRaises(pairing.Cancelled):
            job.wait_for_scan(seconds=30)
        self.assertLess(time.monotonic() - t, 10)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
