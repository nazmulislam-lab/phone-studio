"""Real-device check: python3 tests/hardware_check.py phone|voice|laptop|mixed OUTDIR [serial] [camera] [size] [orientation]
Records 4 s, pauses 3 s, records 4 s, then reports length, sync and size."""
import json, subprocess, sys, time  # noqa: E401
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone_studio import adb, laptop, phone, recorder  # noqa: E402

mode, out = sys.argv[1], sys.argv[2]
arg = lambda i, d: sys.argv[i] if len(sys.argv) > i else d  # noqa: E731
rec, count, errors = recorder.Recorder(), {}, []


def feed(p):
    count[p.kind] = count.get(p.kind, 0) + 1
    rec.feed(p)


src = []
if mode in ("phone", "voice", "mixed"):
    serial = arg(3, "") or next(d.serial for d in adb.devices() if d.state == "device")
    src.append(phone.PhoneSource(serial, feed, errors.append, camera=None if mode == "voice" else arg(4, "0"),
                                 size=arg(5, "1920x1080"), orientation=int(arg(6, "0")), mic=mode != "mixed"))
if mode in ("laptop", "mixed"):
    src.append(laptop.LaptopSource(feed, errors.append, camera=mode == "laptop", mic=True))
t = time.time()
try:
    for s in src:
        s.start()
    print(f"{mode}: started in {time.time() - t:.1f}s")
    time.sleep(2.5)
    cfg = next((s.audio_config for s in src if s.audio_config), None)
    print("packets", count, "sound" if cfg else "NO SOUND", "anchors", {k: v // 10**6 for k, v in getattr(src[0], "anchor", {}).items()})
    rec.start(out, f"check-{mode}", mode != "voice", cfg)
    time.sleep(4); rec.pause(); a = rec.seconds; time.sleep(3); b = rec.seconds; rec.resume(); time.sleep(4)  # noqa: E702
    f = rec.stop()
finally:
    for s in src:
        s.stop()
if f is None:
    sys.exit(f"{mode}: nothing recorded; {errors}")
p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,start_time,duration,avg_frame_rate:stream_side_data=rotation",
                    "-of", "json", str(f)], capture_output=True, text=True)
bad = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-f", "null", "-"], capture_output=True, text=True).stderr
for s in json.loads(p.stdout)["streams"]:
    print("  ", s)
print(f"   paused clock {a:.2f} -> {b:.2f}; {f.name} {f.stat().st_size / 1e6:.1f} MB; decode errors: {bad.strip()[:300] or 'none'}; source errors: {errors or 'none'}")
