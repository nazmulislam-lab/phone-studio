#!/usr/bin/env bash
# Installs what Phone Studio needs (Ubuntu/Debian) and adds it to the app menu.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
need=(adb avahi-utils python3-segno python3-numpy python3-onnxruntime gir1.2-gdkpixbuf-2.0 scrcpy ffmpeg python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0
      gstreamer1.0-gtk4 gstreamer1.0-libav gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly
      gstreamer1.0-gl gstreamer1.0-pipewire)
# The video chip encoder is in its own package on newer systems
apt-cache show gstreamer1.0-plugins-extra >/dev/null 2>&1 && need+=(gstreamer1.0-plugins-extra)
missing=()
for p in "${need[@]}"; do dpkg -s "$p" >/dev/null 2>&1 || missing+=("$p"); done
if ((${#missing[@]})); then
  echo "Installing: ${missing[*]}"
  sudo apt-get install -y "${missing[@]}"
fi
data="${XDG_DATA_HOME:-$HOME/.local/share}"
mkdir -p "$data/applications" "$data/icons/hicolor/scalable/apps"
cp "$here/phone-studio.svg" "$data/icons/hicolor/scalable/apps/io.github.phonestudio.svg"
cat > "$data/applications/io.github.phonestudio.desktop" <<D
[Desktop Entry]
Type=Application
Name=Phone Studio
Comment=Record your phone or laptop camera and voice to this computer
Exec=python3 "$here/run.py"
Icon=io.github.phonestudio
Categories=AudioVideo;Recorder;
StartupNotify=true
D
update-desktop-database "$data/applications" 2>/dev/null || true
echo "Done. Open Phone Studio from your app menu."
