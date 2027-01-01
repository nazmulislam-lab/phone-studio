"""Writes packets to disk with record, pause, resume and stop.

Nothing is re-encoded, so quality is exactly what the camera sent. While recording,
the file is a hidden .mkv, which stays readable after a crash. On stop it is
rewrapped as .mp4 (or .m4a for voice only).
"""
import re
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

from .media import AUDIO, H264_CAPS, VIDEO, Gst, aac_caps, buffer

IDLE, ARMED, RECORDING, PAUSED = "idle", "armed", "recording", "paused"
FRAME = {VIDEO: Gst.SECOND // 30, AUDIO: Gst.SECOND * 1024 // 48000}
PART = ".part.mkv"
PREROLL = 1300 * Gst.MSECOND  # the oldest buffered key frame a take may start from


def free_path(path):
    """path, or 'path 2', 'path 3'... so an existing file is never overwritten."""
    n, out = 2, path
    while out.exists():
        out = path.with_name(f"{path.stem} {n}{path.suffix}")
        n += 1
    return out


def finalize(part, target):
    """Rewrap a finished .mkv. The .mkv is removed only once the new file is good.

    A turned picture is marked in the file, the way phones do it, so nothing is re-encoded.
    """
    target = free_path(target)
    turn = turn_of(part)
    mark = ["-display_rotation:v", str(-turn if turn < 270 else 90)] if turn else []  # ffmpeg counts the other way round
    p = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-n", *mark, "-i", str(part), "-map", "0", "-c", "copy",
                        "-movflags", "+faststart", str(target)], capture_output=True, text=True)
    if p.returncode or not target.exists() or target.stat().st_size == 0:
        target.unlink(missing_ok=True)
        keep = free_path(target.with_suffix(".mkv"))
        part.rename(keep)
        return keep
    part.unlink()
    return target


def turn_of(part):
    """How far to turn the picture. It is part of the hidden file's name, so it survives a crash."""
    m = re.search(r"\.turn(90|180|270)" + re.escape(PART) + "$", part.name)
    return int(m.group(1)) if m else 0


def has_video(path):
    p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=index",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return bool(p.stdout.strip())


def recover(folder):
    """Rescue recordings left behind by a crash or power cut."""
    saved = []
    for part in Path(folder).glob(f".*{PART}"):
        name = re.sub(r"\.turn\d+$", "", part.name[1:-len(PART)])
        if part.stat().st_size < 1024:
            part.unlink()
            continue
        saved.append(finalize(part, part.with_name(f"{name} (recovered){'.mp4' if has_video(part) else '.m4a'}")))
    return saved


class Recorder:
    def __init__(self):
        self.lock = threading.RLock()
        self.state = IDLE
        self.pipe = None
        self.clock = time.monotonic_ns  # packets carry times from this clock
        self.flush()

    def flush(self):
        """Forget buffered packets. Call when the camera or mic changes."""
        with self.lock:
            self.gop = []                    # picture since the last key frame
            self.sound = deque(maxlen=200)   # the last few seconds of sound

    def start(self, folder, name, video, audio_config, audio_shift_ms=0, turn=0):
        """video: record video? audio_config: AAC config bytes, or None for no sound. turn: degrees clockwise."""
        if not video and not audio_config:
            raise ValueError("Choose a camera or a microphone first.")
        with self.lock:
            if self.state != IDLE:
                raise RuntimeError("Already recording.")
            folder = Path(folder)
            folder.mkdir(parents=True, exist_ok=True)
            self.target = folder / f"{name}{'.mp4' if video else '.m4a'}"
            self.part = folder / f".{name}{f'.turn{turn}' if video and turn else ''}{PART}"
            n = 2
            while self.part.exists():
                self.part, n = folder / f".{name} {n}{f'.turn{turn}' if video and turn else ''}{PART}", n + 1
            self.lead = VIDEO if video else AUDIO  # the stream that decides where a take begins
            self.shift = int(audio_shift_ms * Gst.MSECOND)
            desc = "matroskamux name=mux ! filesink name=out sync=false"
            if video:
                desc += f" appsrc name=video format=time max-bytes=0 caps={H264_CAPS} ! h264parse ! queue max-size-bytes=0 max-size-buffers=0 max-size-time=0 ! mux.video_%u"
            if audio_config:
                desc += " appsrc name=audio format=time max-bytes=0 ! queue max-size-bytes=0 max-size-buffers=0 max-size-time=0 ! mux.audio_%u"
            self.pipe = Gst.parse_launch(desc)
            self.pipe.get_by_name("out").set_property("location", str(self.part))
            self.src = {k: self.pipe.get_by_name(k) for k in (VIDEO, AUDIO)}
            if audio_config:
                self.src[AUDIO].set_property("caps", Gst.Caps.from_string(aac_caps(audio_config)))
            self.end = 0            # where the file ends so far
            self.last = {VIDEO: -1, AUDIO: -1}
            self.done = {VIDEO: -1, AUDIO: -1}  # source time of the last packet written
            self.tail = False
            self.pipe.set_state(Gst.State.PLAYING)
            self._begin()

    def _begin(self):
        """Start a take from the buffered key frame, so the first word is never clipped."""
        self.state, self.tail, self.pressed = ARMED, False, self.clock()
        if self.lead == AUDIO or not self.gop or self.gop[0].pts < self.pressed - PREROLL:
            return  # wait for the next key frame
        fresh = [p for p in self.gop if p.pts > self.done[VIDEO]]
        if fresh:
            self._open(fresh[0].pts)
            for p in fresh:
                self._write(p, p.pts)

    def _open(self, pts):
        self.base, self.first, self.state = pts - self.end, pts, RECORDING
        if self.lead == VIDEO:
            for p in list(self.sound):
                self._write(p, p.pts + self.shift)

    def pause(self):
        with self.lock:
            if self.state in (RECORDING, ARMED):
                # Pictures filmed before this moment may still be on their way; feed() lets them in.
                # After a very short take even the first one may be: then "unopened" says to begin with it.
                self.tail, self.unopened, self.cut = True, self.state == ARMED, self.clock()
                self.state = PAUSED

    def resume(self):
        with self.lock:
            if self.state == PAUSED:
                self._begin()

    @property
    def seconds(self):
        return self.end / Gst.SECOND if self.state != IDLE else 0

    def feed(self, pkt):
        """Called by the sources, from their own threads."""
        with self.lock:
            if pkt.kind == AUDIO:
                self.sound.append(pkt)
            elif pkt.key:
                self.gop = [pkt]
            elif self.gop:
                self.gop.append(pkt)
            if self.state == IDLE or self.src.get(pkt.kind) is None:
                return
            if self.state == PAUSED:
                if self.tail and self.unopened and pkt.pts <= self.cut and self._may_open(pkt):
                    self._open(pkt.pts + (self.shift if pkt.kind == AUDIO else 0))
                    self.state, self.unopened = PAUSED, False
                if self.tail and not self.unopened and pkt.pts <= self.cut:
                    self._write(pkt, pkt.pts + (self.shift if pkt.kind == AUDIO else 0))
                return
            if self.state == ARMED:
                if not self._may_open(pkt):
                    return
                self._open(pkt.pts + (self.shift if pkt.kind == AUDIO else 0))
                if pkt.kind == AUDIO:
                    return self._write(pkt, self.first)
            self._write(pkt, pkt.pts + (self.shift if pkt.kind == AUDIO else 0))

    def _may_open(self, pkt):
        return pkt.kind == self.lead and pkt.key and pkt.pts >= self.pressed - PREROLL // 2

    def _write(self, pkt, pts):
        if pts < self.first or pkt.pts <= self.done[pkt.kind]:
            return
        t = max(pts - self.base, self.last[pkt.kind] + 1)
        self.last[pkt.kind] = t
        self.done[pkt.kind] = pkt.pts
        self.end = max(self.end, t + FRAME[pkt.kind])
        self.src[pkt.kind].push_buffer(buffer(pkt.data, t))

    def _wait_for_tail(self):
        """Give pictures filmed before stop a moment to arrive. Ends early if nothing is coming."""
        seen, quiet = None, time.monotonic()
        while self.state == PAUSED and self.tail and time.monotonic() - quiet < (1.5 if self.unopened else 0.5):
            now = self.done[self.lead]
            if now >= self.cut - 70 * Gst.MSECOND:
                return
            if now != seen:
                seen, quiet = now, time.monotonic()
            time.sleep(0.02)

    def stop(self):
        """Finish the file. Blocks briefly, so call it from a worker thread. Returns the path or None."""
        self.pause()
        self._wait_for_tail()
        with self.lock:
            if self.state == IDLE:
                return None
            wrote, self.state = self.end > 0, IDLE
            pipe, self.pipe = self.pipe, None
            if wrote:
                for s in self.src.values():
                    if s:
                        s.end_of_stream()
        error = None
        if wrote:
            msg = pipe.get_bus().timed_pop_filtered(20 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
            if msg and msg.type == Gst.MessageType.ERROR:
                error = msg.parse_error()[0].message
        pipe.set_state(Gst.State.NULL)
        if not wrote:
            self.part.unlink(missing_ok=True)
            return None
        if error and self.part.stat().st_size < 1024:
            raise RuntimeError(f"Could not save the recording: {error}")
        return finalize(self.part, self.target)
