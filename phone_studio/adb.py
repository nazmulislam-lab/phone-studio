"""Talking to the phone through adb: finding it, Wi-Fi, and copying files."""
import re
import subprocess
from dataclasses import dataclass

WIFI_PORT = 5555
CAMERA_DIR = "/sdcard/DCIM/Camera"


class AdbError(Exception):
    pass


@dataclass(frozen=True)
class Device:
    serial: str
    state: str
    model: str

    @property
    def wifi(self):
        return ":" in self.serial or "._adb-tls" in self.serial

    @property
    def label(self):
        name = self.model.replace("_", " ") or self.serial
        return f"{'Wi-Fi' if self.wifi else 'USB'}: {name}"


def run(*args, serial=None, timeout=15):
    cmd = ["adb"] + (["-s", serial] if serial else []) + list(args)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise AdbError("adb is not installed. Run: sudo apt install adb") from None
    except subprocess.TimeoutExpired:
        raise AdbError("The phone did not answer in time.") from None
    if p.returncode:
        raise AdbError((p.stderr or p.stdout).strip() or "adb failed")
    return p.stdout


def parse_devices(text):
    out = []
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2 or line.startswith("*"):
            continue
        m = re.search(r"model:(\S+)", line)
        out.append(Device(parts[0], parts[1], m.group(1) if m else ""))
    return out


def devices():
    return parse_devices(run("devices", "-l"))


_names = {}


def devices_named():
    """devices(), with the name the phone was sold under instead of its model number."""
    out = []
    for d in devices():
        if d.state == "device" and d.serial not in _names:
            try:
                _names[d.serial] = run("shell", "getprop ro.product.marketname", serial=d.serial).strip()
            except AdbError:
                pass
        out.append(Device(d.serial, d.state, _names.get(d.serial) or d.model))
    return out


def phone_ip(serial):
    m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", run("shell", "ip -f inet addr show wlan0", serial=serial))
    if not m:
        raise AdbError("The phone is not on Wi-Fi. Turn on Wi-Fi on the phone first.")
    return m.group(1)


def connect(address):
    if ":" not in address:
        address = f"{address}:{WIFI_PORT}"
    out = run("connect", address, timeout=10)
    if "connected to" not in out:  # adb exits 0 even when this fails
        raise AdbError(f"Could not reach the phone at {address}. Is it on the same Wi-Fi?")
    return address


def enable_wifi(serial):
    """Switch a USB phone to accept Wi-Fi connections, then connect. Returns its address."""
    import time
    ip = phone_ip(serial)
    run("tcpip", str(WIFI_PORT), serial=serial)
    error = None
    for _ in range(6):  # adbd restarts on the phone, which takes a moment
        time.sleep(1)
        try:
            return connect(ip)
        except AdbError as e:
            error = e
    raise error


def disable_wifi(serial):
    """Close the Wi-Fi port on the phone again. A QR paired phone closes it itself, in Wireless debugging."""
    if serial.endswith(f":{WIFI_PORT}"):
        run("usb", serial=serial)
    else:
        run("disconnect", serial)


def pair(address, code):
    out = run("pair", address, code, timeout=20)
    if "Successfully paired" not in out:
        raise AdbError(out.strip() or "Pairing failed. Check the address and the code.")


def camera_files(serial, limit=60):
    """Newest photos and videos taken with the phone's own camera app: (path, size, mtime)."""
    out = run("shell", f"cd {CAMERA_DIR} && ls -t | head -{int(limit)} | tr '\\n' '\\0' | xargs -0 stat -c '%Y|%s|{CAMERA_DIR}/%n' 2>/dev/null; true",
              serial=serial, timeout=30)
    rows = []
    for line in out.splitlines():
        p = line.split("|", 2)
        if len(p) == 3 and not p[2].rsplit("/", 1)[-1].startswith("."):
            rows.append((p[2], int(p[1]), int(p[0])))
    return sorted(rows, key=lambda r: -r[2])[:limit]


def camera_names(serial):
    """Every file in the camera folder, names only (fast even with thousands)."""
    return {f"{CAMERA_DIR}/{n}" for n in run("shell", f"ls {CAMERA_DIR}", serial=serial, timeout=30).splitlines()}


def leave_camera_app(serial):
    """The phone's own camera app blocks everyone else, so go to the home screen if it is in front."""
    if "com.android.camera/" in run("shell", "dumpsys window | grep mCurrentFocus", serial=serial):
        run("shell", "am start -a android.intent.action.MAIN -c android.intent.category.HOME", serial=serial)
        import time
        time.sleep(1.2)


def pull(serial, remote, local):
    run("pull", "-a", remote, str(local), serial=serial, timeout=3600)
