"""Yeti Rack: fine control of a Blue Yeti through a PipeWire processing chain."""
from __future__ import annotations

import math
import sys
import time

from PySide6.QtCore import QProcess, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPalette
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QGroupBox,
    QHBoxLayout, QInputDialog, QLabel, QMainWindow, QMessageBox, QPushButton, QScrollArea,
    QSizePolicy, QSlider, QVBoxLayout, QWidget,
)

from . import graph, pw
from .meter import FLOOR_DB, LevelReader
from .noise import NoiseMeasurer, analyse
from .params import BUILTIN_PRESETS, DEFAULTS, PARAMS, SECTIONS, Param, Section, clamp_settings

SLIDER_STEPS = 1000
HARDWARE_KEYS = {"hw_boost"}    # not part of presets; reflects the device


# ===================================================================== meter widget

class Meter(QWidget):
    """Vertical bar: RMS filled, peak as a line, held peak, latching clip LED."""

    MIN_DB, MAX_DB = -60.0, 0.0

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.title = title
        self.peak = self.rms = FLOOR_DB
        self.hold = FLOOR_DB
        self.hold_t = 0.0
        self.clipped = False
        self.setMinimumSize(70, 300)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.setToolTip("Bar = RMS (loudness), line = peak, tick = held peak.\n"
                        "Red light = a peak reached 0 dBFS (clipping). Click to reset.")

    def update_levels(self, peak: float, rms: float) -> None:
        # fast attack, smooth fall
        self.peak = peak if peak > self.peak else max(peak, self.peak - 1.5)
        self.rms = rms if rms > self.rms else max(rms, self.rms - 1.0)
        now = time.monotonic()
        if peak >= self.hold or now - self.hold_t > 2.0:
            self.hold, self.hold_t = peak, now
        if peak >= -0.1:
            self.clipped = True
        self.update()

    def mousePressEvent(self, _):
        self.clipped = False
        self.hold = FLOOR_DB
        self.update()

    def _y(self, db: float, top: int, h: int) -> int:
        db = min(self.MAX_DB, max(self.MIN_DB, db))
        return top + int((self.MAX_DB - db) / (self.MAX_DB - self.MIN_DB) * h)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        w, h = self.width(), self.height()
        top, bottom = 34, h - 28
        bh = bottom - top
        bx, bw = 30, w - 38

        p.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        f = p.font(); f.setPointSizeF(8.5); p.setFont(f)
        p.drawText(0, 0, w, 16, Qt.AlignmentFlag.AlignHCenter, self.title)

        # clip LED
        p.setBrush(QColor("#e53935") if self.clipped else QColor("#3a2222"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(bx + bw // 2 - 6, 18, 12, 12)

        # background with zones
        p.fillRect(bx, top, bw, bh, QColor("#16181c"))
        # scale
        p.setPen(QColor("#8a8f98"))
        for db in (0, -6, -12, -18, -24, -36, -48, -60):
            y = self._y(db, top, bh)
            p.drawLine(bx - 4, y, bx - 1, y)
            p.drawText(0, y - 6, bx - 6, 12, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(db))

        def colour(db):
            if db > -3:
                return QColor("#e53935")
            if db > -12:
                return QColor("#fbc02d")
            return QColor("#43a047")

        # RMS bar
        y = self._y(self.rms, top, bh)
        if self.rms > self.MIN_DB:
            p.fillRect(bx + 2, y, bw - 4, bottom - y, colour(self.rms))
        # peak line
        if self.peak > self.MIN_DB:
            y = self._y(self.peak, top, bh)
            p.fillRect(bx + 2, y - 1, bw - 4, 3, colour(self.peak).lighter(130))
        # held peak
        if self.hold > self.MIN_DB:
            y = self._y(self.hold, top, bh)
            p.fillRect(bx, y, bw, 2, QColor("#ffffff"))

        p.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        txt = "-inf" if self.hold <= FLOOR_DB + 0.1 else f"{self.hold:.1f}"
        p.drawText(0, bottom + 4, w, 20, Qt.AlignmentFlag.AlignHCenter, f"pk {txt}")
        p.end()


# ===================================================================== parameter rows

class ParamRow(QWidget):
    changed = Signal(str, float)

    def __init__(self, p: Param, value: float, parent=None):
        super().__init__(parent)
        self.p = p
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.label = QLabel(p.label)
        self.label.setMinimumWidth(130)
        self.label.setToolTip((p.tip + "\n\n" if p.tip else "") + "Double-click to reset to default.")
        self.label.mouseDoubleClickEvent = lambda _e: self.set_value(p.default, emit=True)
        lay.addWidget(self.label)

        if p.kind == "bool":
            self.check = QCheckBox()
            self.check.setChecked(value >= 0.5)
            self.check.toggled.connect(lambda on: self.changed.emit(p.key, 1.0 if on else 0.0))
            lay.addWidget(self.check)
            lay.addStretch(1)
            return

        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, SLIDER_STEPS)
        self.slider.setMinimumWidth(160)
        self.slider.setToolTip(p.tip)
        self.spin = QDoubleSpinBox()
        self.spin.setRange(p.min, p.max)
        self.spin.setDecimals(p.decimals)
        self.spin.setSingleStep(p.step)
        self.spin.setSuffix(f" {p.unit}" if p.unit else "")
        self.spin.setKeyboardTracking(False)
        self.spin.setMinimumWidth(100)
        self.spin.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.spin.setToolTip("Scroll for fine steps; hold Ctrl while scrolling for 10x.")
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.spin)

        self.set_value(value)
        self.slider.valueChanged.connect(self._from_slider)
        self.spin.valueChanged.connect(self._from_spin)

    # mapping between slider position and value
    def _to_pos(self, v: float) -> int:
        p = self.p
        if p.log:
            t = math.log(v / p.min) / math.log(p.max / p.min)
        else:
            t = (v - p.min) / (p.max - p.min)
        return round(max(0.0, min(1.0, t)) * SLIDER_STEPS)

    def _from_pos(self, pos: int) -> float:
        p = self.p
        t = pos / SLIDER_STEPS
        v = p.min * (p.max / p.min) ** t if p.log else p.min + t * (p.max - p.min)
        return round(round(v / p.step) * p.step, p.decimals)

    def _from_slider(self, pos: int) -> None:
        v = self._from_pos(pos)
        with QSignalBlocker(self.spin):
            self.spin.setValue(v)
        self.changed.emit(self.p.key, v)

    def _from_spin(self, v: float) -> None:
        with QSignalBlocker(self.slider):
            self.slider.setValue(self._to_pos(v))
        self.changed.emit(self.p.key, v)

    def set_value(self, v: float, emit: bool = False) -> None:
        if self.p.kind == "bool":
            with QSignalBlocker(self.check):
                self.check.setChecked(v >= 0.5)
        else:
            with QSignalBlocker(self.spin), QSignalBlocker(self.slider):
                self.spin.setValue(v)
                self.slider.setValue(self._to_pos(v))
        if emit:
            self.changed.emit(self.p.key, float(v))


class SectionBox(QGroupBox):
    changed = Signal(str, float)

    def __init__(self, sec: Section, values: dict, lsp: bool, parent=None):
        super().__init__(sec.title, parent)
        self.sec = sec
        self.rows: dict[str, ParamRow] = {}
        lay = QVBoxLayout(self)
        lay.setSpacing(4)
        if sec.blurb:
            b = QLabel(sec.blurb)
            b.setWordWrap(True)
            b.setStyleSheet("color: palette(placeholder-text); font-size: 9pt;")
            lay.addWidget(b)
        if sec.needs_lsp and not lsp:
            warn = QLabel("Needs LSP plugins:\n  sudo apt install lsp-plugins-lv2\nthen restart Yeti Rack.")
            warn.setStyleSheet("color: #fbc02d;")
            lay.addWidget(warn)
        for p in sec.params:
            if p.key == sec.toggle:
                self.setCheckable(True)
                self.setChecked(values[p.key] >= 0.5)
                self.toggled.connect(lambda on, k=p.key: self.changed.emit(k, 1.0 if on else 0.0))
                continue
            row = ParamRow(p, values[p.key])
            row.changed.connect(self.changed)
            self.rows[p.key] = row
            lay.addWidget(row)
        lay.addStretch(1)
        if sec.needs_lsp and not lsp:
            self.setEnabled(False)

    def set_values(self, values: dict) -> None:
        if self.sec.toggle:
            with QSignalBlocker(self):
                self.setChecked(values[self.sec.toggle] >= 0.5)
        for k, row in self.rows.items():
            row.set_value(values[k])


# ===================================================================== main window

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Yeti Rack")
        self.lsp = graph.have_lsp()
        self.raw_source = pw.find_yeti_source()

        data = pw.load_settings()
        self.settings = clamp_settings(data.get("current", DEFAULTS))
        self.user_presets: dict[str, dict] = {k: clamp_settings(v) for k, v in data.get("presets", {}).items()}
        self.preset_name: str = data.get("preset", "Call")
        self.graph_sig_saved = data.get("graph_sig")
        self.follow_preamp: bool = bool(data.get("follow_preamp", True))
        self.noise_info: dict | None = data.get("noise")
        self.monitor_sink: str = data.get("monitor_sink", "")
        self.monitor_db: float = float(data.get("monitor_db", -6.0))
        self.monitor_proc: QProcess | None = None
        self.direct_monitor_was: bool | None = None
        self.bypass = False
        self.last_sent: dict[str, float] = {}

        hw = pw.get_hw_boost()
        if hw is not None:
            self.settings["hw_boost"] = hw

        self._build_ui()

        self.push_timer = QTimer(self, singleShot=True, interval=25)
        self.push_timer.timeout.connect(self.push_controls)
        self.save_timer = QTimer(self, singleShot=True, interval=800)
        self.save_timer.timeout.connect(self.save)
        self.poll_timer = QTimer(self, interval=2000)
        self.poll_timer.timeout.connect(self.poll)
        self.poll_timer.start()

        self.meter_in = LevelReader(self)
        self.meter_in.levels.connect(self._in_levels)
        self.meter_out = LevelReader(self)
        self.meter_out.levels.connect(self.m_out.update_levels)

        self._ensure_service_files()
        self.poll()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)

        # top bar
        bar = QHBoxLayout()
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.RichText)
        bar.addWidget(self.status, 1)
        self.btn_power = QPushButton()
        self.btn_power.clicked.connect(self.toggle_service)
        bar.addWidget(self.btn_power)
        self.btn_default = QPushButton("Make default mic")
        self.btn_default.setToolTip("Set 'Yeti (Processed)' as the system default input, so calls and recordings use it.")
        self.btn_default.clicked.connect(self.make_default)
        bar.addWidget(self.btn_default)
        self.btn_bypass = QPushButton("Bypass (A/B)")
        self.btn_bypass.setCheckable(True)
        self.btn_bypass.setToolTip("Hear the mic with only the gain stages active, to compare with the processing.")
        self.btn_bypass.toggled.connect(self.set_bypass)
        bar.addWidget(self.btn_bypass)
        root.addLayout(bar)

        # preset bar
        pbar = QHBoxLayout()
        pbar.addWidget(QLabel("Preset:"))
        self.preset_box = QComboBox()
        self.preset_box.setMinimumWidth(220)
        self.preset_box.activated.connect(self._preset_chosen)
        pbar.addWidget(self.preset_box)
        b = QPushButton("Save as…"); b.clicked.connect(self.save_preset); pbar.addWidget(b)
        self.btn_del = QPushButton("Delete"); self.btn_del.clicked.connect(self.delete_preset); pbar.addWidget(self.btn_del)
        pbar.addSpacing(24)
        self.btn_monitor = QPushButton("🎧 Monitor")
        self.btn_monitor.setCheckable(True)
        self.btn_monitor.setToolTip("Listen to the processed microphone. Use headphones: speakers will feed back.\n"
                                    "Use Bypass (A/B) to switch what you hear between processed and raw.")
        self.btn_monitor.toggled.connect(self.set_monitor)
        pbar.addWidget(self.btn_monitor)
        self.monitor_box = QComboBox()
        self.monitor_box.setMinimumWidth(200)
        self.monitor_box.setToolTip("Where to hear the monitor")
        self.monitor_box.activated.connect(self._monitor_sink_chosen)
        pbar.addWidget(self.monitor_box)
        self.monitor_vol = QDoubleSpinBox()
        self.monitor_vol.setRange(-40, 12)
        self.monitor_vol.setSingleStep(1)
        self.monitor_vol.setDecimals(0)
        self.monitor_vol.setSuffix(" dB")
        self.monitor_vol.setValue(self.monitor_db)
        self.monitor_vol.setToolTip("Monitor volume (separate from your system volume)")
        self.monitor_vol.valueChanged.connect(self._monitor_volume)
        pbar.addWidget(self.monitor_vol)
        self._refresh_sinks()
        pbar.addStretch(1)
        self.hint = QLabel()
        self.hint.setTextFormat(Qt.TextFormat.RichText)
        pbar.addWidget(self.hint)
        root.addLayout(pbar)
        self._refresh_presets()

        body = QHBoxLayout()
        # meters
        mcol = QVBoxLayout()
        mrow = QHBoxLayout()
        self.m_in = Meter("MIC (raw)")
        self.m_out = Meter("OUTPUT")
        mrow.addWidget(self.m_in)
        mrow.addWidget(self.m_out)
        mcol.addLayout(mrow, 1)
        lbl = QLabel("Aim for speech peaks\naround -12 on MIC\nand -6 to -3 on OUTPUT.")
        lbl.setStyleSheet("color: palette(placeholder-text); font-size: 9pt;")
        mcol.addWidget(lbl)
        body.addLayout(mcol)

        line = QFrame(); line.setFrameShape(QFrame.Shape.VLine); body.addWidget(line)

        # sections
        grid_w = QWidget()
        grid = QGridLayout(grid_w)
        grid.setHorizontalSpacing(12)
        self.boxes: list[SectionBox] = []
        place = {"input": (0, 0), "gate": (1, 0), "exp": (2, 0),
                 "eq": (0, 1, 2), "comp": (2, 1), "lim": (3, 0), "output": (3, 1)}
        for sec in SECTIONS:
            box = SectionBox(sec, self.settings, self.lsp)
            box.changed.connect(self.on_change)
            self.boxes.append(box)
            pos = place[sec.key]
            grid.addWidget(box, pos[0], pos[1], pos[2] if len(pos) > 2 else 1, 1)
        self._add_noise_controls()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(grid_w)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body.addWidget(scroll, 1)
        root.addLayout(body, 1)

        self.setCentralWidget(central)
        self.resize(1180, 860)

    # ------------------------------------------------------------------ monitor
    def _refresh_sinks(self) -> None:
        sinks = pw.list_sinks()
        names = [s["name"] for s in sinks]
        if [self.monitor_box.itemData(i) for i in range(self.monitor_box.count())] == names:
            return
        with QSignalBlocker(self.monitor_box):
            self.monitor_box.clear()
            for s in sinks:
                label = "Yeti headphone jack" if "yeti" in s["name"].lower() else s["description"]
                self.monitor_box.addItem(label, s["name"])
            pick = self.monitor_sink if self.monitor_sink in names else pw.default_sink()
            self.monitor_box.setCurrentIndex(max(0, self.monitor_box.findData(pick)))

    def _sink_info(self, name: str) -> dict:
        return next((s for s in pw.list_sinks() if s["name"] == name), {"name": name, "port": ""})

    def _monitor_sink_chosen(self, idx: int) -> None:
        self.monitor_sink = self.monitor_box.itemData(idx)
        self.save_timer.start()
        if self.monitor_proc:                      # switch output: restart the loopback
            self._stop_monitor()
            self._start_monitor()

    def _monitor_volume(self, db: float) -> None:
        self.monitor_db = db
        if self.monitor_proc:
            pw.set_monitor_volume(db)
        self.save_timer.start()

    def set_monitor(self, on: bool) -> None:
        if on:
            sink = self.monitor_box.currentData()
            if not sink:
                self.btn_monitor.setChecked(False)
                return
            info = self._sink_info(sink)
            if "yeti" not in sink.lower() and "speaker" in info["port"].lower():
                r = QMessageBox.warning(
                    self, "Monitor",
                    f"“{self.monitor_box.currentText()}” is playing through its speakers, not headphones.\n\n"
                    "The mic will pick up the monitor and it will feed back (howl). "
                    "Plug in headphones, or choose the Yeti headphone jack.\n\nMonitor anyway?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No)
                if r != QMessageBox.StandardButton.Yes:
                    with QSignalBlocker(self.btn_monitor):
                        self.btn_monitor.setChecked(False)
                    return
            self.monitor_sink = sink
            self._start_monitor()
        else:
            self._stop_monitor()

    def _start_monitor(self) -> None:
        sink = self.monitor_sink
        if "yeti" in sink.lower():
            # the Yeti's jack also carries its own raw direct feed: mute it, or raw and
            # processed mix with a small delay between them (hollow, phasey sound)
            self.direct_monitor_was = pw.get_direct_monitor()
            if self.direct_monitor_was:
                pw.set_direct_monitor(False)
        p = QProcess(self)
        p.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        p.finished.connect(self._monitor_died)
        p.start("pw-loopback", pw.monitor_args(sink))
        self.monitor_proc = p
        # the stream takes a moment to appear before its volume can be set
        for delay in (300, 800, 1500):
            QTimer.singleShot(delay, lambda: self.monitor_proc and pw.set_monitor_volume(self.monitor_db))
        self.btn_monitor.setStyleSheet("QPushButton { background: #2e6b34; font-weight: bold; }")
        self.btn_monitor.setText("🎧 Monitoring")

    def _stop_monitor(self) -> None:
        p, self.monitor_proc = self.monitor_proc, None
        if p:
            p.finished.disconnect()
            p.terminate()
            if not p.waitForFinished(1000):
                p.kill()
        if self.direct_monitor_was:
            pw.set_direct_monitor(True)
        self.direct_monitor_was = None
        self.btn_monitor.setStyleSheet("")
        self.btn_monitor.setText("🎧 Monitor")
        with QSignalBlocker(self.btn_monitor):
            self.btn_monitor.setChecked(False)

    def _monitor_died(self, *_):
        out = bytes(self.monitor_proc.readAll()).decode(errors="replace") if self.monitor_proc else ""
        self.monitor_proc = None
        self._stop_monitor()
        QMessageBox.warning(self, "Monitor", f"The monitor stopped unexpectedly.\n{out.strip()[-400:]}")

    def _box(self, key: str) -> SectionBox:
        return next(b for b in self.boxes if b.sec.key == key)

    def _add_noise_controls(self) -> None:
        lay = self._box("input").layout()
        at = lay.count() - 1                      # before the trailing stretch
        self.follow_check = QCheckBox("Gate/expander thresholds follow pre-amp")
        self.follow_check.setChecked(self.follow_preamp)
        self.follow_check.setToolTip("The gate and expander come after the pre-amp, so raising the pre-amp "
                                     "raises the noise they hear. With this on, their thresholds move by the same amount.")
        self.follow_check.toggled.connect(self._set_follow)
        lay.insertWidget(at, self.follow_check)

        row = QHBoxLayout()
        self.btn_noise = QPushButton("Measure room noise…")
        self.btn_noise.setToolTip("Listens for 4 seconds of silence and sets the gate and expander thresholds.")
        self.btn_noise.clicked.connect(self.measure_noise)
        row.addWidget(self.btn_noise)
        self.noise_label = QLabel()
        self.noise_label.setStyleSheet("color: palette(placeholder-text); font-size: 9pt;")
        row.addWidget(self.noise_label, 1)
        lay.insertLayout(at + 1, row)
        self._update_noise_label()

        self.measurer = NoiseMeasurer(self)
        self.measurer.progress.connect(
            lambda s: self.btn_noise.setText(f"Listening… {s} s - stay quiet"))
        self.measurer.done.connect(self._noise_done)
        self.measurer.failed.connect(self._noise_failed)

    def _set_follow(self, on: bool) -> None:
        self.follow_preamp = on
        self.save_timer.start()

    def _update_noise_label(self) -> None:
        n = self.noise_info
        self.noise_label.setText(
            f"Room noise: {n['raw']:.1f} dBFS at the mic (measured {n['when']})" if n else "Room noise: not measured")

    def measure_noise(self) -> None:
        if self.measurer.running:
            return
        if not self.raw_source:
            QMessageBox.warning(self, "Measure room noise", "No Yeti microphone found.")
            return
        r = QMessageBox.information(
            self, "Measure room noise",
            "After you click OK, stay silent for 4 seconds.\n\n"
            "Leave the room as it normally is (computer fans, heating and so on), "
            "so the gate learns the noise it has to keep out.",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        if r != QMessageBox.StandardButton.Ok:
            return
        self.btn_noise.setEnabled(False)
        self.measurer.start(self.raw_source, 4)

    def _noise_failed(self, msg: str) -> None:
        self.btn_noise.setEnabled(True)
        self.btn_noise.setText("Measure room noise…")
        QMessageBox.warning(self, "Measure room noise", msg)

    def _noise_done(self, raw: bytes) -> None:
        self.btn_noise.setEnabled(True)
        self.btn_noise.setText("Measure room noise…")
        res = analyse(raw, self.settings)
        if res is None:
            self._noise_failed("The recording was too short.")
            return
        s = self.settings
        text = (f"Room noise at the mic: {res.noise_raw:.1f} dBFS\n"
                f"Noise reaching the gate (after high-pass and {s['preamp']:+.1f} dB pre-amp): "
                f"{res.noise_at_gate:.1f} dBFS\n\n"
                f"Suggested thresholds:\n"
                f"   Gate:      {s['gate_thr']:.1f}  →  {res.gate_thr:.1f} dB\n"
                f"   Expander:  {s['exp_thr']:.1f}  →  {res.exp_thr:.1f} dB\n")
        if res.unsteady:
            text += ("\n⚠ The level varied a lot during the measurement, as if there was talking or a "
                     "noise burst. Consider measuring again.\n")
        if res.noise_at_gate > -40:
            text += ("\n⚠ The room is loud compared with the mic's level. Gain alone can't fix that, as it raises "
                     "noise and voice equally. Moving closer to the mic (and turning its knob down to match), "
                     "or quietening the noise source, helps most.\n")
        text += "\nApply these thresholds?"
        box = QMessageBox(QMessageBox.Icon.Question, "Measure room noise", text,
                          QMessageBox.StandardButton.Apply | QMessageBox.StandardButton.Cancel, self)
        if box.exec() != QMessageBox.StandardButton.Apply:
            return
        self.noise_info = {"raw": round(res.noise_raw, 1), "when": time.strftime("%Y-%m-%d %H:%M")}
        self._update_noise_label()
        self.settings["gate_thr"] = res.gate_thr
        self.settings["exp_thr"] = res.exp_thr
        self._box("gate").set_values(self.settings)
        self._box("exp").set_values(self.settings)
        self._mark_modified()
        self.push_timer.start()
        self.save_timer.start()

    # ------------------------------------------------------------------ presets
    def _all_presets(self) -> dict[str, dict]:
        return {**BUILTIN_PRESETS, **self.user_presets}

    def _refresh_presets(self) -> None:
        with QSignalBlocker(self.preset_box):
            self.preset_box.clear()
            for name in BUILTIN_PRESETS:
                self.preset_box.addItem(name)
            if self.user_presets:
                self.preset_box.insertSeparator(self.preset_box.count())
                for name in sorted(self.user_presets):
                    self.preset_box.addItem(name)
            self.preset_box.addItem("(modified)")
            i = self.preset_box.findText(self.preset_name)
            self.preset_box.setCurrentIndex(i if i >= 0 else self.preset_box.count() - 1)
        self.btn_del.setEnabled(self.preset_name in self.user_presets)

    def _preset_chosen(self, idx: int) -> None:
        name = self.preset_box.itemText(idx)
        presets = self._all_presets()
        if name not in presets:
            return
        new = dict(presets[name])
        for k in HARDWARE_KEYS:
            new[k] = self.settings[k]
        self.settings = clamp_settings(new)
        self.preset_name = name
        for box in self.boxes:
            box.set_values(self.settings)
        self._refresh_presets()
        self.push_timer.start()
        self.save_timer.start()

    def save_preset(self) -> None:
        name, ok = QInputDialog.getText(self, "Save preset", "Preset name:",
                                        text=self.preset_name if self.preset_name in self.user_presets else "")
        name = name.strip()
        if not ok or not name:
            return
        if name in BUILTIN_PRESETS or name == "(modified)":
            QMessageBox.warning(self, "Save preset", "That name is used by a built-in preset.")
            return
        self.user_presets[name] = {k: v for k, v in self.settings.items() if k not in HARDWARE_KEYS}
        self.preset_name = name
        self._refresh_presets()
        self.save()

    def delete_preset(self) -> None:
        if self.preset_name in self.user_presets:
            del self.user_presets[self.preset_name]
            self.preset_name = "(modified)"
            self._refresh_presets()
            self.save()

    # ------------------------------------------------------------------ changes
    def _mark_modified(self) -> None:
        if self.preset_name != "(modified)":
            self.preset_name = "(modified)"
            self._refresh_presets()

    def on_change(self, key: str, value: float) -> None:
        old = self.settings.get(key, value)
        self.settings[key] = value
        if key == "hw_boost":
            pw.set_hw_boost(int(value))
        else:
            if key == "preamp" and self.follow_preamp and value != old:
                for k in ("gate_thr", "exp_thr"):
                    p = PARAMS[k]
                    self.settings[k] = min(p.max, max(p.min, round(self.settings[k] + value - old, 2)))
                self._box("gate").set_values(self.settings)
                self._box("exp").set_values(self.settings)
            self._mark_modified()
            self.push_timer.start()
        self.save_timer.start()

    def set_bypass(self, on: bool) -> None:
        self.bypass = on
        self.btn_bypass.setText("BYPASSED - click to hear processing" if on else "Bypass (A/B)")
        self.push_timer.start()

    def push_controls(self) -> None:
        ctl = graph.controls(self.settings, self.lsp, self.bypass)
        diff = {k: v for k, v in ctl.items() if self.last_sent.get(k) != v}
        if not diff:
            return
        ok, _err = pw.set_controls(diff)
        if ok:
            self.last_sent.update(diff)
        else:
            self.last_sent.clear()     # resend everything once the chain is back

    def save(self) -> None:
        self.graph_sig_saved = self._graph_sig()
        pw.save_settings(self._data())
        # keep the startup config in step so the chain comes back as you left it
        if self.raw_source:
            pw.write_service_files(graph.build_config(self.settings, self.raw_source, self.lsp))

    def _data(self) -> dict:
        return {
            "current": self.settings,
            "presets": self.user_presets,
            "preset": self.preset_name,
            "graph_sig": self.graph_sig_saved,
            "follow_preamp": self.follow_preamp,
            "noise": self.noise_info,
            "monitor_sink": self.monitor_sink,
            "monitor_db": self.monitor_db,
        }

    # ------------------------------------------------------------------ service
    def _graph_sig(self) -> str:
        return f"v={graph.GRAPH_VERSION};lsp={int(self.lsp)};src={self.raw_source}"

    def _ensure_service_files(self) -> None:
        if not self.raw_source:
            return
        pw.write_service_files(graph.build_config(self.settings, self.raw_source, self.lsp))
        # the node layout changed (plugins installed, different mic): restart to rebuild it
        if self.graph_sig_saved != self._graph_sig() and pw.service_active():
            pw.service_restart()
            self.last_sent.clear()
        self.graph_sig_saved = self._graph_sig()
        pw.save_settings(self._data())

    def toggle_service(self) -> None:
        if pw.service_active():
            ok, err = pw.service_stop()
        else:
            if not self.raw_source:
                self.raw_source = pw.find_yeti_source()
                if not self.raw_source:
                    QMessageBox.warning(self, "Yeti Rack", "No Yeti microphone found. Is it plugged in?")
                    return
            self._ensure_service_files()
            ok, err = pw.service_start()
            self.last_sent.clear()
        if not ok:
            QMessageBox.warning(self, "Yeti Rack", f"systemctl failed:\n{err}\n\n{pw.service_log()}")
        QTimer.singleShot(800, self.poll)

    def make_default(self) -> None:
        if not pw.set_default_source(graph.SOURCE_NODE):
            QMessageBox.warning(self, "Yeti Rack", "Could not set the default input. Is processing running?")
        self.poll()

    # ------------------------------------------------------------------ polling
    def poll(self) -> None:
        if not self.raw_source:
            self.raw_source = pw.find_yeti_source()
            if self.raw_source:
                self._ensure_service_files()
        active = pw.service_active()
        live = active and pw.source_exists(graph.SOURCE_NODE)
        default = pw.default_source() == graph.SOURCE_NODE

        if live and not self.last_sent:
            self.push_controls()

        parts = []
        parts.append("Mic: <b style='color:#43a047'>connected</b>" if self.raw_source
                     else "Mic: <b style='color:#e53935'>not found</b>")
        if live:
            parts.append("Processing: <b style='color:#43a047'>running</b>")
        elif active:
            parts.append("Processing: <b style='color:#fbc02d'>starting…</b>")
        else:
            parts.append("Processing: <b style='color:#e53935'>off</b>")
        parts.append("Default mic: <b>Yeti (Processed)</b>" if default else "Default mic: other")
        if not self.lsp:
            parts.append("<span style='color:#fbc02d'>LSP plugins missing: gate/expander/compressor/limiter off</span>")
        self.status.setText(" &nbsp;·&nbsp; ".join(parts))
        self.btn_power.setText("Stop processing" if active else "Start processing")
        self.btn_default.setEnabled(live and not default)
        self.btn_monitor.setEnabled(live)
        if not live and self.monitor_proc:
            self._stop_monitor()              # never let it fall back to another mic
        if not self.monitor_proc:
            self._refresh_sinks()

        self.meter_in.set_source(self.raw_source)
        self.meter_out.set_source(graph.SOURCE_NODE if live else None)
        if not live:
            self.m_out.update_levels(FLOOR_DB, FLOOR_DB)

        hw = pw.get_hw_boost()
        if hw is not None and hw != int(self.settings["hw_boost"]):
            self.settings["hw_boost"] = hw
            self.boxes[0].set_values(self.settings)

    def _in_levels(self, peak: float, rms: float) -> None:
        self.m_in.update_levels(peak, rms)
        if self.m_in.hold > -1.0:
            self.hint.setText("<span style='color:#e53935'><b>Mic is clipping before the software.</b> "
                              "Turn down the Yeti's gain knob or the hardware boost.</span>")
        elif self.m_in.hold > -6.0:
            self.hint.setText("<span style='color:#fbc02d'>Mic peaks are hot: a little less knob/boost gives more headroom.</span>")
        else:
            self.hint.setText("")

    def closeEvent(self, e):
        self.save_timer.stop()
        self.measurer.cancel()
        self._stop_monitor()
        self.save()
        self.meter_in.stop()
        self.meter_out.stop()
        super().closeEvent(e)


def _dark_palette(app: QApplication) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    base, alt, text = QColor("#202329"), QColor("#2a2e35"), QColor("#e6e8eb")
    pal.setColor(QPalette.ColorRole.Window, base)
    pal.setColor(QPalette.ColorRole.WindowText, text)
    pal.setColor(QPalette.ColorRole.Base, QColor("#16181c"))
    pal.setColor(QPalette.ColorRole.AlternateBase, alt)
    pal.setColor(QPalette.ColorRole.Text, text)
    pal.setColor(QPalette.ColorRole.Button, alt)
    pal.setColor(QPalette.ColorRole.ButtonText, text)
    pal.setColor(QPalette.ColorRole.Highlight, QColor("#3d7dd8"))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.ToolTipBase, alt)
    pal.setColor(QPalette.ColorRole.ToolTipText, text)
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor("#8a8f98"))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor("#6b7079"))
    app.setPalette(pal)


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Yeti Rack")
    app.setDesktopFileName("yeti-rack")
    _dark_palette(app)
    w = MainWindow()
    w.show()
    return app.exec()
