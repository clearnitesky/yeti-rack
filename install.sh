#!/bin/sh
# Adds Yeti Rack to your application menu and ~/.local/bin. No root needed.
# The PipeWire service itself is installed by the app on first "Start processing".
set -e
HERE="$(dirname "$(readlink -f "$0")")"
mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications"
ln -sf "$HERE/yeti-rack" "$HOME/.local/bin/yeti-rack"
cat > "$HOME/.local/share/applications/yeti-rack.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Yeti Rack
Comment=Gain, gate, EQ, compressor and limiter for the Blue Yeti
Exec=$HERE/yeti-rack
Icon=audio-input-microphone
Categories=AudioVideo;Audio;
Terminal=false
DESK
echo "Installed. Launch 'Yeti Rack' from your menu or run: yeti-rack"
if [ ! -e /usr/lib/lv2/lsp-plugins.lv2/gate_mono.ttl ]; then
  echo "Note: for gate/expander/compressor/limiter run: sudo apt install lsp-plugins-lv2"
fi
