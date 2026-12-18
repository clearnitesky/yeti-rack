# Yeti Rack

I have a Blue Yeti, and I struggled to control it well. Its gain is hard to set (see
[below](#why-the-yeti-is-hard-to-set)), and Linux gives you little beyond one volume slider.
Yeti Rack is the app I built to fix that. It gives you total control over the mic's sound,
from gain to gate, EQ, compression and limiting, so you can get the most out of this
popular condenser mic.

## What it does

Fine control of a Blue Yeti USB microphone on Linux (PipeWire). Adds a virtual
microphone, **"Yeti (Processed)"**, that any app can record from: Zoom, browsers,
OBS, ffmpeg. A small window controls it live.

```
Yeti (L+R) → downmix → high-pass → low-pass → pre-amp → gate → expander
          → EQ (low shelf, 2 × peak, high shelf) → compressor → limiter → output gain
```

## Why the Yeti is hard to set

The Yeti has a digital gain stage *inside the mic*, 0–34 dB, exposed to Linux as the
mic's input volume. At 100% it adds +34 dB **before** the signal reaches the computer, so
it clips in the device and nothing downstream can undo it. The system volume slider also
moves it in coarse 1 dB steps squeezed into a small part of its travel.

Yeti Rack keeps that boost low ("Yeti hardware boost", default 10 dB) and does the real
level setting in the software pre-amp, which works in 0.1 dB steps in floating point.

## Setting levels

1. Speak normally. Adjust the **physical gain knob** on the Yeti (and if needed the
   hardware boost) so the **MIC (raw)** meter peaks around **-12 dBFS**. If it warns about
   clipping, turn the knob down.
2. Use **Pre-amp** to bring the level up. Watch **OUTPUT**: aim for peaks of -6 to -3.
3. Click **Measure room noise…** and stay silent for 4 seconds. It measures the noise as
   the gate hears it (after the high-pass and pre-amp) and offers thresholds: gate 8 dB
   above the noise, expander 12 dB above. It warns if the room wasn't quiet enough to measure.
   With **Thresholds follow pre-amp** on (the default), later pre-amp changes move both
   thresholds by the same amount, so they stay correct.
4. The **limiter** keeps the output from ever going above its ceiling.

**🎧 Monitor** plays the processed mic to the output you choose, at its own volume (separate
from the system volume). Use headphones: you get a warning if the output is speakers. On the
Yeti's own headphone jack, the Yeti's built-in direct monitor is muted while you monitor (and
restored afterwards), so you don't hear raw and processed sound together. Monitoring adds a
little delay (tens of ms), which is fine for setting the sound but distracting to talk over for long.

Use **Bypass (A/B)** to compare with and without processing. Double-click any label to
reset it. Scroll on a number for fine steps; hold Ctrl for steps 10× bigger.

## Latency

Every processor runs inside PipeWire's normal audio cycle, so there is no extra
buffering. The only added delay is the limiter's look-ahead: 0.1 ms in the **Call** preset,
5 ms in the recording presets (cleaner peaks). Gate, expander and compressor add none.

## Install

```sh
sudo apt install lsp-plugins-lv2   # gate, expander, compressor, limiter
./install.sh                        # menu entry + ~/.local/bin/yeti-rack
```

Click **Start processing** once. This installs and enables a systemd user service
(`yeti-rack.service`), so the processed mic comes back after reboot even if the window
is closed. **Make default mic** sets it as the system default input.

## Tips for calls

* Turn off automatic gain control in the call app (Chrome/Zoom/Teams "automatically
  adjust microphone volume"). Otherwise it will fight your settings.
* Turn off the app's own noise suppression too, or set it to low. The gate already does that job.

## Files

| Path | What |
|---|---|
| `~/.config/yeti-rack/settings.json` | current settings and your presets |
| `~/.config/yeti-rack/yeti-rack.conf` | generated PipeWire config (rewritten on save) |
| `~/.config/systemd/user/yeti-rack.service` | the service running that config |

Service log: `journalctl --user -u yeti-rack`. To remove: click **Stop processing**
(stops and disables the service), then delete the files above.

## Notes

* The output is mono. In cardioid mode, the Yeti's usual setting for voice, both channels are the same anyway.
* Settings change live using `pw-cli set-param`. The service only restarts when the chain's
  layout changes, e.g. after installing the LSP plugins.
* A companion ffmpeg recorder is planned as a separate app, recording from
  `Yeti (Processed)` (`ffmpeg -f pulse -i yeti_rack ...`).
