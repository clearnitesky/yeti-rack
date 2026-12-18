"""Room-noise measurement: record a few quiet seconds and suggest gate/expander thresholds.

The gate and expander sit after the high-pass filter and pre-amp, so the analysis applies
the same high-pass (RBJ biquad, Q 0.707, as PipeWire's bq_highpass) and gain before
measuring. The result is the noise level the gate actually sees.
"""
from __future__ import annotations

import array
import math
from dataclasses import dataclass

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

RATE = 48000
BLOCK = RATE // 50          # 20 ms blocks, close to the plugins' RMS detector window
SKIP = RATE // 4            # ignore the first 250 ms (stream start-up, button click)

GATE_MARGIN = 8.0           # dB above the noise for the gate's open threshold
EXP_MARGIN = 12.0           # dB above the noise for the expander's threshold


@dataclass
class NoiseResult:
    noise_raw: float        # dBFS RMS of the raw mic (95th percentile of 20 ms blocks)
    noise_at_gate: float    # same, after high-pass and pre-amp
    spread: float           # 95th - 50th percentile; large means it wasn't quiet
    gate_thr: float
    exp_thr: float

    @property
    def unsteady(self) -> bool:
        return self.spread > 12.0


def _db(x: float) -> float:
    return 20.0 * math.log10(x) if x > 1e-10 else -200.0


def highpass(a: array.array, freq: float) -> array.array:
    w0 = 2 * math.pi * freq / RATE
    alpha = math.sin(w0) / (2 * 0.707)
    cw = math.cos(w0)
    a0 = 1 + alpha
    b0 = b2 = (1 + cw) / 2 / a0
    b1 = -(1 + cw) / a0
    a1 = -2 * cw / a0
    a2 = (1 - alpha) / a0
    out = array.array("f", bytes(4 * len(a)))
    x1 = x2 = y1 = y2 = 0.0
    for i, x in enumerate(a):
        y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        out[i] = y
        x2, x1, y2, y1 = x1, x, y1, y
    return out


def _percentile_db(a: array.array, q: float) -> float:
    blocks = sorted(math.sumprod(a[i:i + BLOCK], a[i:i + BLOCK]) / BLOCK
                    for i in range(0, len(a) - BLOCK + 1, BLOCK))
    if not blocks:
        return -200.0
    return _db(math.sqrt(blocks[min(len(blocks) - 1, int(len(blocks) * q))]))


def analyse(raw: bytes, settings: dict) -> NoiseResult | None:
    a = array.array("f")
    a.frombytes(raw[: len(raw) // 4 * 4])
    a = a[SKIP:]
    if len(a) < RATE:
        return None
    noise_raw = _percentile_db(a, 0.95)
    filt = highpass(a, settings["hpf_freq"]) if settings["hpf_on"] >= 0.5 else a
    n95 = _percentile_db(filt, 0.95) + settings["preamp"]
    n50 = _percentile_db(filt, 0.50) + settings["preamp"]
    gate = n95 + max(GATE_MARGIN, settings["gate_hyst"] + 4.0)
    return NoiseResult(
        noise_raw=noise_raw, noise_at_gate=n95, spread=n95 - n50,
        gate_thr=round(min(0.0, max(-80.0, gate)) * 2) / 2,
        exp_thr=round(min(0.0, max(-80.0, n95 + EXP_MARGIN)) * 2) / 2,
    )


class NoiseMeasurer(QObject):
    """Records `seconds` from a source, then emits the raw bytes (or an error)."""

    progress = Signal(int)          # seconds remaining
    done = Signal(bytes)
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._proc: QProcess | None = None
        self._buf = bytearray()
        self._left = 0
        self._tick = QTimer(self, interval=1000)
        self._tick.timeout.connect(self._on_tick)

    @property
    def running(self) -> bool:
        return self._proc is not None

    def start(self, source: str, seconds: int = 4) -> None:
        if self._proc:
            return
        self._buf.clear()
        self._left = seconds
        p = QProcess(self)
        p.readyReadStandardOutput.connect(lambda: self._buf.extend(bytes(p.readAllStandardOutput())))
        p.errorOccurred.connect(lambda _e: self._finish(error="Could not run parec."))
        p.start("parec", ["-d", source, "--raw", "--format=float32le", "--channels=1",
                          f"--rate={RATE}", "--latency-msec=20",
                          "--client-name=Yeti Rack", "--stream-name=noise measurement"])
        self._proc = p
        self.progress.emit(self._left)
        self._tick.start()

    def cancel(self) -> None:
        """Stop without emitting anything."""
        self._tick.stop()
        p, self._proc = self._proc, None
        if p:
            p.readyReadStandardOutput.disconnect()
            p.errorOccurred.disconnect()
            p.kill()
            p.waitForFinished(500)

    def _on_tick(self) -> None:
        self._left -= 1
        if self._left > 0:
            self.progress.emit(self._left)
        else:
            self._finish()

    def _finish(self, error: str | None = None) -> None:
        self._tick.stop()
        p, self._proc = self._proc, None
        if p:
            p.readyReadStandardOutput.disconnect()
            p.errorOccurred.disconnect()
            self._buf.extend(bytes(p.readAllStandardOutput()))
            p.kill()
            p.waitForFinished(500)
        if error:
            self.failed.emit(error)
        elif len(self._buf) < RATE * 4:
            self.failed.emit("No audio was received from the microphone.")
        else:
            self.done.emit(bytes(self._buf))
