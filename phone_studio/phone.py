"""Phone camera and mic, using the server program that ships with scrcpy."""
import math
import random
import re
import socket
import struct
import subprocess
import threading
import time
from pathlib import Path

from . import adb
from .media import AUDIO, VIDEO, Packet

VERSION = "5.2"
SERVER = str(Path(__file__).with_name("vendor") / f"scrcpy-server-v{VERSION}")
ZOOM_STEP = 1 + 1 / 16  # the phone zooms in steps of this size
TORCH, ZOOM_IN, ZOOM_OUT = 18, 19, 20
REMOTE = "/data/local/tmp/phone-studio-server.jar"
VIDEO_LAG = 90_000_000  # ns, measured while both clocks agreed
SESSION, CONFIG, KEY = 1 << 63, 1 << 62, 1 << 61


def cameras(serial):
    """The phone's cameras as (id, label), without the duplicates some phones report."""
    p = subprocess.run(["scrcpy", "-s", serial, "--list-cameras"], capture_output=True, text=True, timeout=25)
    out, seen = [], set()
    for cid, facing, w, h in re.findall(r"--camera-id=(\S+)\s+\((\w+), (\d+)x(\d+)", p.stdout + p.stderr):
        if (facing, w, h) in seen:
            continue
        first = not any(f == facing for f, _, _ in seen)
        seen.add((facing, w, h))
        mp = round(int(w) * int(h) / 1e6)
        out.append((cid, f"{facing.title()} camera" if first else f"{facing.title()} lens, {mp} MP"))
    return out


class PhoneSource:
    """Calls on_packet(Packet) for each frame, and on_error(text) once if the stream dies."""

    def __init__(self, serial, on_packet, on_error, camera="0", size="1920x1080", fps=30,
                 mic=True, mbps=20, zoom=1.0, torch=False):
        self.serial, self.on_packet, self.on_error = serial, on_packet, on_error
        self.camera, self.size, self.fps = camera, size, fps
        self.mic, self.mbps, self.torch = mic, mbps, torch
        self.step = self._steps(zoom)   # zoom we asked for
        self.real_zoom = None           # zoom the phone says it uses
        self.control = None
        self.audio_config = None
        self.closing = False
        self.socks, self.proc, self.port = [], None, None
        self.log = []
        self.anchor = {}
        self.first_seen = {}
        self.lock = threading.Lock()

    def start(self):
        """Blocks for a second or two while the phone starts. Raises AdbError."""
        try:
            self._start()
        except Exception:
            self.stop()
            raise

    def _start(self):
        if self.camera is not None:
            adb.leave_camera_app(self.serial)
        adb.run("push", SERVER, REMOTE, serial=self.serial, timeout=30)
        scid = f"{random.getrandbits(31):08x}"
        self.port = int(adb.run("forward", "tcp:0", f"localabstract:scrcpy_{scid}", serial=self.serial))
        opts = [f"scid={scid}", "log_level=info", "tunnel_forward=true", f"control={str(self.camera is not None).lower()}",
                "clipboard_autosync=false", "power_on=false",
                f"video={str(self.camera is not None).lower()}", f"audio={str(self.mic).lower()}"]
        if self.camera is not None:
            opts += ["video_source=camera", f"camera_id={self.camera}", f"camera_size={self.size}",
                     f"camera_fps={self.fps}", "video_codec=h264", f"video_bit_rate={self.mbps * 1_000_000}",
                     "video_codec_options=i-frame-interval:float=0.5",
                     # never ask the phone to turn the picture: it comes out much darker (see turn in studio.py)
                     f"camera_zoom={ZOOM_STEP ** self.step:.4f}", f"camera_torch={str(self.torch).lower()}"]
        if self.mic:
            opts += ["audio_source=mic", "audio_codec=aac", "audio_bit_rate=192000"]
        self.proc = subprocess.Popen(
            ["adb", "-s", self.serial, "shell", f"CLASSPATH={REMOTE}", "app_process", "/",
             "com.genymobile.scrcpy.Server", VERSION, *opts],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        threading.Thread(target=self._read_log, daemon=True).start()
        kinds = ([VIDEO] if self.camera is not None else []) + ([AUDIO] if self.mic else [])
        for i, _ in enumerate(kinds):
            self.socks.append(self._connect(first=i == 0))
        if self.camera is not None:
            self.control = self._connect(first=False)
            self.socks.append(self.control)
        self._exact(self.socks[0], 64)  # device name
        for kind, sock in zip(kinds, self.socks):
            threading.Thread(target=self._read, args=(kind, sock), daemon=True).start()
        deadline = time.monotonic() + 7
        while len(self.first_seen) < len(kinds) and not self.closing:
            if time.monotonic() > deadline:
                missing = "camera" if self.camera is not None and VIDEO not in self.first_seen else "microphone"
                raise adb.AdbError(f"The phone's {missing} sent nothing. Close other apps on the phone that use it.")
            time.sleep(0.05)

    def _connect(self, first):
        for _ in range(80):
            if self.proc.poll() is not None:
                break
            s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
            if not first:
                s.settimeout(None)
                return s
            try:  # adb accepts at once; the dummy byte proves the server is really there
                if s.recv(1):
                    s.settimeout(None)
                    return s
            except OSError:
                pass
            s.close()
            time.sleep(0.1)
        raise adb.AdbError(self._reason())

    def _reason(self):
        time.sleep(0.2)
        bad = [x for x in self.log if "ERROR" in x or "Exception" in x]
        text = re.sub(r"^.*?ERROR:\s*", "", bad[0]) if bad else "The phone camera did not start."
        if "IllegalArgumentException" in text or "CameraAccessException" in text:
            text = "This phone does not offer that quality. Choose a lower one in Settings."
        return text.strip()

    def _read_log(self):
        for line in self.proc.stdout:
            self.log = (self.log + [line.rstrip()])[-60:]
            m = re.search(r"Set camera zoom: ([\d.]+)", line)
            if m:
                self.real_zoom = float(m.group(1))

    @staticmethod
    def _steps(zoom):
        return round(math.log(max(1.0, zoom)) / math.log(ZOOM_STEP))

    def set_zoom(self, zoom):
        """Change the phone's own zoom, also while recording."""
        want = self._steps(zoom)
        n, self.step = want - self.step, want
        self._send(bytes([ZOOM_IN if n > 0 else ZOOM_OUT]) * abs(n))

    def zoom_limit(self):
        """If the phone stopped short of what we asked, the zoom it reached. Otherwise None."""
        if self.real_zoom and self.step and self.real_zoom < ZOOM_STEP ** (self.step - 1):
            self.step = self._steps(self.real_zoom)
            return self.real_zoom
        return None

    def set_torch(self, on):
        self.torch = on
        self._send(bytes([TORCH, 1 if on else 0]))

    def _send(self, data):
        if self.control and data and not self.closing:
            try:
                self.control.sendall(data)
            except OSError:
                pass  # the reader threads report a lost phone

    @staticmethod
    def _exact(sock, n):
        out = bytearray()
        while len(out) < n:
            chunk = sock.recv(min(n - len(out), 1 << 20))
            if not chunk:
                raise EOFError
            out += chunk
        return bytes(out)

    def _host_time(self, kind, pts_us):
        """Phone timestamp to this computer's clock. Settles during the first second, then stays fixed."""
        now, pts = time.monotonic_ns(), pts_us * 1000
        with self.lock:
            seen = self.first_seen.setdefault(kind, now)
            delta = now - pts
            if kind not in self.anchor or (now - seen < 1_000_000_000 and delta < self.anchor[kind]):
                self.anchor[kind] = delta
            offset = self.anchor[kind]
            other = self.anchor.get(AUDIO if kind == VIDEO else VIDEO)
            # Both streams share the phone's clock, so use one offset to keep lips in sync.
            if other is not None and abs(other - offset) < 1_000_000_000:
                offset = min(other, offset)
            elif other is not None and kind == VIDEO:
                # After the phone has slept, its camera and mic use different clocks. Each is then
                # timed by arrival, and pictures take longer to arrive than sound.
                offset -= VIDEO_LAG
        return pts + offset

    def _read(self, kind, sock):
        try:
            head = self._exact(sock, 4)
            if kind == AUDIO and struct.unpack(">I", head)[0] in (0, 1):
                raise adb.AdbError("The phone would not share its microphone.")
            config = b""
            while True:
                flags, size = struct.unpack(">QI", self._exact(sock, 12))
                if flags & SESSION:  # a new picture size, with nothing after it
                    continue
                data = self._exact(sock, size)
                if flags & CONFIG:
                    if kind == AUDIO:
                        self.audio_config = data
                    else:
                        config = data
                    continue
                key = bool(flags & KEY)
                if kind == VIDEO and key:
                    data = config + data  # every key frame can start a file
                pts = self._host_time(kind, flags & (KEY - 1))
                self.on_packet(Packet(kind, data, pts, key or kind == AUDIO))
        except (EOFError, OSError, struct.error, adb.AdbError) as e:
            self._fail(str(e) if isinstance(e, adb.AdbError) else "")

    def _fail(self, text):
        with self.lock:
            if self.closing:
                return
            self.closing = True
        reason = text or self._reason()
        if reason == "The phone camera did not start.":
            reason = "The phone disconnected."
        self.stop()
        self.on_error(reason)

    def stop(self):
        self.closing = True
        for s in self.socks:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.wait(1.5)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
        if self.port:
            try:
                adb.run("forward", "--remove", f"tcp:{self.port}", serial=self.serial, timeout=4)
            except adb.AdbError:
                pass
            self.port = None
