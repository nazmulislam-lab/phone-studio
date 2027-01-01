<div align="center">

<img src="phone-studio.svg" width="104" alt="Phone Studio icon">

# Phone Studio

**Turn your Android phone into a studio camera for your Linux computer.**

Record video, your voice, or your screen with your face on it.<br>
Everything saves straight to your computer, over USB or Wi-Fi.

![Linux](https://img.shields.io/badge/Linux-Ubuntu%2026.04-0a84ff?style=flat-square)
![Android](https://img.shields.io/badge/Android-12%20or%20newer-30d158?style=flat-square)
![Watermark](https://img.shields.io/badge/watermark-none-ff9f0a?style=flat-square)
![License](https://img.shields.io/badge/license-MIT-8e8e93?style=flat-square)

[**Install**](#install) · [**Read the manual**](docs/MANUAL.md) · [**Fix a problem**](docs/MANUAL.md#fix-a-problem) · [**Contribute**](#contributing)

<img src="docs/hero.gif" width="860" alt="Scanning a QR code to connect, changing the background while recording, then appearing on top of a shared screen with no background">

</div>

There's no app to install on your phone, no account and no time limit.

## What you can do

<table>
<tr>
<td width="50%" valign="top">

### Record your screen with your face on it

Drag your face anywhere with the mouse, make it a circle, resize it or hide it, all while recording. You get the finished video **and** a clean copy of your camera.

</td>
<td width="50%"><img src="docs/screen.gif" alt="Dragging the face box around a slide while recording"></td>
</tr>
<tr>
<td width="50%"><img src="docs/tune.gif" alt="Changing size, shape, zoom and warmth while recording"></td>
<td width="50%" valign="top">

### Change the picture while you record

Zoom with the phone's own camera, switch on its light, and adjust brightness, contrast and warmth.

</td>
</tr>
<tr>
<td width="50%" valign="top">

### Pause as often as you like

Pause and resume into the same file. If your phone disconnects or the app crashes, what you recorded is kept.

</td>
<td width="50%"><img src="docs/video.gif" alt="Recording, pausing and resuming a video"></td>
</tr>
</table>

### See every page

<img src="docs/tour.gif" width="860" alt="A tour of Phone Studio: recording video, taking a photo, settings, screen recording with a movable face box, voice recording, the phone's own camera app and the library">

**Also inside**

- **Change your background** in video, photos and Screen mode: blur it, remove it, or use a built-in or your own picture
- **Voice only**, with a live waveform
- **Upright or sideways** video, for Reels and Shorts or for YouTube, up to 1440p if your phone allows it
- **Mix and match**: phone camera with laptop mic, or just the laptop webcam
- **Your phone's own camera app on your screen**, for Portrait, Night and Pro. New files copy over by themselves
- **A library** to open, rename and find everything you recorded

| Voice | Your phone's camera app | Library |
|---|---|---|
| ![Voice mode](docs/voice.png) | ![Phone App page](docs/phone.png) | ![Library page](docs/library.png) |

## Install

```bash
git clone https://github.com/nazmulislam-lab/phone-studio.git
cd phone-studio
./install.sh
```

Open **Phone Studio** from your app menu. Keep the folder where it is, because the app runs from there.

## Start in three steps

1. **Allow the phone.** Turn on **USB debugging** in the phone's Developer options, plug it in and tap **Allow**. No cable? [Scan a QR code](docs/MANUAL.md#connect-with-a-qr-code-no-cable) instead. [Show me how](docs/MANUAL.md#connect-your-phone)
2. **Choose** Video, Photo, Screen or Voice, then turn it on.
3. **Press the red button.** Your recording lands in `Videos/Phone Studio`.

| Key | What it does |
|---|---|
| <kbd>Space</kbd> | Record, then stop and save |
| <kbd>Esc</kbd> | Stop and save |
| <kbd>P</kbd> | Take a photo |
| <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>R</kbd> | Record, then stop and save, from any app |
| <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>P</kbd> | Pause and resume, from any app |

The [manual](docs/MANUAL.md) covers every page and button.

## Will it work for me?

| Phone | Camera, screen and voice | Phone App page |
|---|---|---|
| Android 12 or newer | Should work | Should work |
| Android 11 | Voice only | Should work |
| Older Android | No | Not reliable |
| iPhone | No | No |

So far it has been tested on one phone, a Redmi Note 13 Pro with Android 16. If you try another, please open an issue and say how it went.

On the computer you need Linux with GTK 4, libadwaita 1.7 or newer, and scrcpy 3 or newer. It was built and tested on Ubuntu 26.04 with GNOME.

## Good to know

- Your recordings go from your phone to your computer. The app sends nothing to the internet, and it never deletes anything from your phone.
- Screen mode records at 1080p and doesn't record the computer's own sound.
- Focus, exposure, Portrait and Night only work on the **Phone App** page.

## Contributing

Everyone is welcome to help, and you don't need to write code.

**What would help most**

- **Try it on another phone.** It has only been tested on one so far.
- **Try it on another Linux.** It has only been tested on Ubuntu 26.04 with GNOME.
- **Fix a bug or improve a page.** For a big change, open an issue first so we can agree on it.

**Report a problem**

[Open an issue](https://github.com/nazmulislam-lab/phone-studio/issues/new) and include:

- your phone model and Android version
- your Linux version
- whether you used USB or Wi-Fi
- what you did, what you expected and what happened

Issues are public, so check screenshots for anything private first.

**Send a change**

1. Fork the project, clone your fork and run `./install.sh`.
2. Make your change on a new branch, then start the app with `python3 run.py`.
3. Run the five tests that don't need a phone:

   ```bash
   python3 tests/test_recorder.py
   python3 tests/test_mixer.py
   python3 tests/test_pairing.py
   python3 tests/test_turn.py
   python3 tests/test_backdrop.py
   ```

4. Open a pull request. Say what you changed and which phone you tried it on, or that you didn't use one. Add a picture if the window looks different.

<details>
<summary><b>For developers</b></summary>

<br>

Python, GTK 4 and GStreamer. The phone side is the server from [scrcpy](https://github.com/Genymobile/scrcpy) 5.2, included unmodified in `phone_studio/vendor` (Apache 2.0). In Video mode with colours off, the phone's video is saved exactly as it arrives, without re-encoding.

| File | Job |
|---|---|
| `phone.py`, `laptop.py` | Bring in picture and sound |
| `recorder.py` | Record, pause, resume, save and rescue |
| `shortcuts.py`, `tray.py` | The keys that work from any app, and the icon in the top bar |
| `mixer.py`, `screen.py` | Screen sharing, the face box, colours |
| `backdrop.py`, `backgrounds_menu.py` | Find the person and change the background |
| `studio.py`, `preview.py` | Connect the parts and show the live picture |
| `adb.py` | Find the phone, Wi-Fi and file copying |
| `pairing.py`, `pair_dialog.py` | Connect by QR code or 6 digits |
| `app.py`, `widgets.py`, `style.css` | The window |

```bash
# No phone needed
python3 tests/test_recorder.py
python3 tests/test_mixer.py
python3 tests/test_pairing.py
python3 tests/test_turn.py
python3 tests/test_sync.py      # on its own: it measures timing
python3 tests/test_backdrop.py
python3 tests/ui_check_backdrop.py /tmp/out person.h264  # plays your own clip as the camera

# These use a real phone. The output folder must exist
python3 tests/ui_check.py /tmp/out         # the main window. Add "upright" for Reels and Shorts
python3 tests/ui_check_screen.py /tmp/out  # Screen mode, zoom and light
python3 tests/ui_check_wifi.py /tmp/out    # Wi-Fi, auto-copy and lost connection

# Make the pictures and GIFs again
python3 tools/demo_art.py /tmp/art
python3 tools/demo_tour.py /tmp/art /tmp/frames
python3 tools/demo_gifs.py /tmp/frames docs
```

The cartoon presenter is drawn by `tools/demo_art.py`. The clip at the top was filmed with a real phone.

</details>

## Thanks

Built on [scrcpy](https://github.com/Genymobile/scrcpy) by Genymobile and the [MediaPipe](https://ai.google.dev/edge/mediapipe/solutions/vision/image_segmenter) person model by Google (Apache 2.0), plus GTK, GStreamer and FFmpeg. Released under the [MIT license](LICENSE).
