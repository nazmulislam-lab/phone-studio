"""This computer's own webcam and microphone, producing the same packets as the phone."""
from .media import AUDIO, H264_CAPS, VIDEO, Gst, Packet


class LaptopSource:
    def __init__(self, on_packet, on_error, camera=True, mic=False, device="/dev/video0"):
        self.on_packet, self.on_error = on_packet, on_error
        self.camera, self.mic, self.device = camera, mic, device
        self.audio_config = None
        self.pipe = None

    def start(self):
        parts = []
        if self.camera:
            parts.append(f"v4l2src device={self.device} ! image/jpeg,width=1280,height=720,framerate=30/1 ! jpegdec "
                         "! queue max-size-buffers=4 leaky=downstream ! videoconvert ! video/x-raw,format=I420 "
                         "! x264enc speed-preset=superfast tune=zerolatency bitrate=5000 key-int-max=10 "
                         f"! {H264_CAPS},profile=high ! appsink name=video emit-signals=true sync=false")
        if self.mic:
            parts.append("pulsesrc ! audioconvert ! audioresample ! audio/x-raw,rate=48000,channels=2 ! queue "
                         "! avenc_aac bitrate=192000 ! audio/mpeg,stream-format=raw "
                         "! appsink name=audio emit-signals=true sync=false")
        self.pipe = Gst.parse_launch(" ".join(parts))
        self.pipe.use_clock(Gst.SystemClock.obtain())  # monotonic, same clock as the phone packets
        for kind in (VIDEO, AUDIO):
            sink = self.pipe.get_by_name(kind)
            if sink:
                sink.connect("new-sample", self._sample, kind)
        self.pipe.get_bus().set_sync_handler(self._message)
        if self.pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            self.stop()
            raise RuntimeError("The laptop camera is busy. Close other apps that use it." if self.camera
                               else "The laptop microphone did not start.")

    def _sample(self, sink, kind):
        s = sink.emit("pull-sample")
        buf, pipe = s.get_buffer(), self.pipe
        if pipe is None:
            return Gst.FlowReturn.OK
        if kind == AUDIO and self.audio_config is None:
            cd = s.get_caps().get_structure(0).get_value("codec_data")
            self.audio_config = cd.extract_dup(0, cd.get_size())
        running = s.get_segment().to_running_time(Gst.Format.TIME, buf.pts)
        key = kind == AUDIO or not buf.has_flags(Gst.BufferFlags.DELTA_UNIT)
        self.on_packet(Packet(kind, buf.extract_dup(0, buf.get_size()), running + pipe.get_base_time(), key))
        return Gst.FlowReturn.OK

    def _message(self, _bus, msg):
        if msg.type == Gst.MessageType.ERROR and self.pipe is not None:
            text = msg.parse_error()[0].message
            if "busy" in text.lower():
                text = "The laptop camera is busy. Close other apps that use it."
            self.on_error(text)
        return Gst.BusSyncReply.DROP

    def stop(self):
        pipe, self.pipe = self.pipe, None
        if pipe:
            pipe.set_state(Gst.State.NULL)
