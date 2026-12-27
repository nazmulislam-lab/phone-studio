"""Shared pieces: GStreamer start-up and the packet every source produces."""
from dataclasses import dataclass

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstApp", "1.0")
from gi.repository import Gst, GstApp  # noqa: E402,F401

Gst.init(None)

VIDEO, AUDIO = "video", "audio"
H264_CAPS = "video/x-h264,stream-format=byte-stream,alignment=au"
AAC_RATES = [96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000]


@dataclass
class Packet:
    kind: str         # VIDEO or AUDIO
    data: bytes       # one H.264 access unit, or one raw AAC frame
    pts: int          # nanoseconds on this computer's monotonic clock
    key: bool = True  # can playback start here?


def aac_caps(config):
    """GStreamer caps for raw AAC, from its AudioSpecificConfig bytes."""
    bits = int.from_bytes(config[:2], "big")
    rate, channels = AAC_RATES[(bits >> 7) & 15], (bits >> 3) & 15
    return (f"audio/mpeg,mpegversion=4,stream-format=raw,rate={rate},channels={channels},"
            f"codec_data=(buffer){config.hex()}")


def buffer(data, pts=None):
    b = Gst.Buffer.new_wrapped(data)
    if pts is not None:
        b.pts = b.dts = pts
    return b
