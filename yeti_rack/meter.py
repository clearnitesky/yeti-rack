"""Level metering: reads a PipeWire source with parec and reports peak/RMS in dBFS."""
from __future__ import annotations

import array
import math

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

RATE = 48000
FLOOR_DB = -90.0


def to_db(x: float) -> float:
    return 20.0 * math.log10(x) if x > 1e-9 else FLOOR_DB


class LevelReader(QObject):
    """Emits (peak_db, rms_db) about 30 times a second for a given source."""

    levels = Signal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source: str | None = None
        self._buf = bytearray()
        self._proc: QProcess | None = None
        self._retry = QTimer(self, singleShot=True, interval=2000)
        self._retry.timeout.connect(self._spawn)
        self._block = RATE // 30 * 4      # bytes per update (float32 mono)

    def set_source(self, source: str | None) -> None:
        if source == self._source:
            return
        self._source = source
        self.stop()
        if source:
            self._spawn()

    def stop(self) -> None:
        self._retry.stop()
        if self._proc:
            self._proc.finished.disconnect()
            self._proc.kill()
            self._proc.waitForFinished(500)
            self._proc = None
        self._buf.clear()

    def _spawn(self) -> None:
        if not self._source:
            return
        p = QProcess(self)
        p.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        p.readyReadStandardOutput.connect(self._read)
        p.finished.connect(self._died)
        p.start("parec", ["-d", self._source, "--raw", "--format=float32le", "--channels=1",
                          f"--rate={RATE}", "--latency-msec=20",
                          "--client-name=Yeti Rack meter", "--stream-name=meter"])
        self._proc = p

    def _died(self, *_):
        self._proc = None
        self.levels.emit(FLOOR_DB, FLOOR_DB)
        self._retry.start()

    def _read(self) -> None:
        if not self._proc:
            return
        self._buf += bytes(self._proc.readAllStandardOutput())
        while len(self._buf) >= self._block:
            chunk = self._buf[:self._block]
            del self._buf[:self._block]
            a = array.array("f")
            a.frombytes(chunk)
            peak = max(max(a), -min(a))
            rms = math.sqrt(math.sumprod(a, a) / len(a))
            self.levels.emit(to_db(peak), to_db(rms))
