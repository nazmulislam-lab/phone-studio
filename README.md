# Phone Studio

Use your Android phone as a camera and microphone for your Linux computer. Record, pause and resume, and the video saves straight to your computer, over a USB cable or Wi-Fi.

There is no app to install on the phone, no account, and no watermark.

![Recording with Phone Studio](docs/recording.png)

## What it does

- **Records your phone's camera and mic** straight to your computer, up to 1440p if your phone allows it
- **Pause and resume** as often as you like, all in one file
- **Voice mode** for sound only, with a live waveform
- **Photo mode** for quick stills
- **Works with your laptop too**: mix the phone camera with the laptop mic, or use the laptop webcam
- **Upright or sideways** video, for Reels and Shorts or for YouTube
- **Opens your phone's own camera app on your screen**, so you can use Portrait, Night, Pro, zoom and flash with your mouse. New files copy over by themselves
- **Protects your recording**: if the phone disconnects or the app crashes, what you recorded is saved

| Voice mode | Library |
|---|---|
| ![Voice mode](docs/voice.png) | ![Library](docs/library.png) |

## Will it work for me?

**Computer:** Linux. Built and tested on Ubuntu 26.04. It needs GTK 4, libadwaita 1.7 or newer, and scrcpy 3.

**Phone:**

| Phone | Camera tab | Phone App tab |
|---|---|---|
| Android 12 or newer | Should work | Should work |
| Android 11 | Voice only | Should work |
| Older Android | No | Not reliable |
| iPhone | No | No |

So far it has been tested on one phone, a Redmi Note 13 Pro with Android 16. If you try another, please open an issue and say how it went.

## Install

```bash
git clone https://github.com/nazmulislam-lab/phone-studio.git
cd phone-studio
./install.sh
```

Then open **Phone Studio** from your app menu. Keep the folder where it is, because the app runs from there.

## Connect your phone

You do this once.

1. On the phone, open **Settings → About phone** and tap the build number seven times. On Xiaomi phones, tap the OS version instead. This unlocks Developer options.
2. In **Developer options**, turn on **USB debugging**.
3. Plug the phone into the computer and tap **Allow** when it asks.

### Go wireless

1. With the cable in, open the settings panel in Phone Studio and press **Set up** next to Wi-Fi.
2. When it says Wi-Fi is ready, unplug the cable and choose the Wi-Fi connection.

It reconnects each time you open the app. You need the cable again after the phone restarts, or if its Wi-Fi address changes.

## Record

1. Choose **Video**, **Photo** or **Voice**.
2. Pick a camera and a microphone in the bar at the bottom.
3. Press **Turn On**, then the red button.

| Key | What it does |
|---|---|
| Space | Record, then pause and resume |
| Esc | Stop and save |
| P | Take a photo |

Videos are saved as `.mp4` and voice as `.m4a`, in `Videos/Phone Studio` unless you choose another folder. A recording can include up to about a second from just before you pressed record or resume, so your first word isn't cut off.

## Fix common problems

| Problem | Try this |
|---|---|
| "Tap Allow on the phone" | Unlock the phone and accept the USB debugging question |
| The phone's camera sent nothing | Close other apps on the phone that use the camera |
| The laptop camera is busy | Close other apps or browser tabs that use it |
| Sound and picture don't match | With phone camera and laptop mic, change **Sound delay** in settings |
| The mouse is stuck in the phone window | Press left Alt |
| The app closed while recording | Open it again. It rescues the unfinished recording |

## Privacy and safety

- Recordings go from your phone to your computer. The app sends nothing to the internet.
- While Wi-Fi is set up, your phone accepts connections on port 5555. Only computers you have allowed on the phone can use it. Press **Turn off** when you're on Wi-Fi you don't trust.
- It never deletes anything from your phone.

## Limits

- Zoom, flash and focus only work in the **Phone App** tab.
- Phones choose what they share. Some hide extra lenses or higher quality from other apps.
- Pairing without a cable is built in but hasn't been tested yet.

## For developers

Python, GTK 4 and GStreamer. The phone side is the server from [scrcpy](https://github.com/Genymobile/scrcpy), which must be installed. Video from the phone is saved exactly as it arrives, without re-encoding.

| File | Job |
|---|---|
| `phone.py`, `laptop.py` | Bring in picture and sound |
| `recorder.py` | Record, pause, resume, save and rescue |
| `studio.py`, `preview.py` | Connect the parts and show the live picture |
| `adb.py` | Find the phone, Wi-Fi and file copying |
| `app.py`, `widgets.py`, `style.css` | The window |

```bash
python3 tests/test_recorder.py          # no phone needed
python3 tests/ui_check.py /tmp/out      # drives the window; needs a phone, and /tmp/out must exist
python3 tests/ui_check_wifi.py /tmp/out # Wi-Fi, auto-copy and lost connection
```

## Thanks

Built on [scrcpy](https://github.com/Genymobile/scrcpy) by Genymobile, plus GTK, GStreamer and FFmpeg.

## License

[MIT](LICENSE)
