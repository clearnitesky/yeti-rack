"""User-facing parameters, their ranges, and the built-in presets.

Everything here is in musician units (dB, ms, Hz). graph.py converts these
into the raw control values PipeWire and the LSP plugins expect.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Param:
    key: str
    label: str
    unit: str = ""
    min: float = 0.0
    max: float = 1.0
    step: float = 0.1
    default: float = 0.0
    decimals: int = 1
    log: bool = False          # slider moves in log space (frequencies, times)
    kind: str = "float"        # float | bool | int
    tip: str = ""


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    params: list[Param] = field(default_factory=list)
    toggle: str | None = None  # key of the bool param that enables the section
    needs_lsp: bool = False
    blurb: str = ""


SECTIONS: list[Section] = [
    Section("input", "Input", blurb="Mic hardware boost, rumble filter and the fine software pre-amp.", params=[
        Param("hw_boost", "Yeti hardware boost", "dB", 0, 34, 1, 10, 0, kind="int",
              tip="Digital gain inside the Yeti, before USB. Clipping here cannot be undone, "
                  "so keep it low and use the pre-amp below instead."),
        Param("hpf_on", "High-pass filter", kind="bool", default=1),
        Param("hpf_freq", "High-pass frequency", "Hz", 20, 300, 1, 80, 0, log=True,
              tip="Removes desk thumps, rumble and plosive energy below this frequency."),
        Param("lpf_on", "Low-pass filter", kind="bool", default=0),
        Param("lpf_freq", "Low-pass frequency", "Hz", 4000, 20000, 10, 14000, 0, log=True,
              tip="Removes hiss and high-pitched noise above this frequency. Speech has little "
                  "above 12-14 kHz; much lower starts to sound dull or phone-like."),
        Param("preamp", "Pre-amp", "dB", -30, 40, 0.1, 0, 1,
              tip="Fine software gain, applied in floating point (cannot clip internally)."),
    ]),
    Section("gate", "Noise gate", toggle="gate_on", needs_lsp=True,
            blurb="Silences the signal when you are not speaking.", params=[
        Param("gate_on", "Enabled", kind="bool", default=1),
        Param("gate_thr", "Threshold", "dB", -80, 0, 0.5, -50, 1,
              tip="The gate opens when the level rises above this."),
        Param("gate_hyst", "Hysteresis", "dB", 0, 20, 0.5, 4, 1,
              tip="The gate closes only once the level falls this far below the threshold. Stops chatter."),
        Param("gate_range", "Range (reduction)", "dB", -72, 0, 0.5, -30, 1,
              tip="How much quieter it gets when closed. -72 is near silence; -10 to -20 sounds more natural."),
        Param("gate_at", "Attack", "ms", 0.1, 100, 0.1, 2, 1, log=True),
        Param("gate_hold", "Hold", "ms", 0, 1000, 1, 200, 0),
        Param("gate_rt", "Release", "ms", 5, 2000, 1, 150, 0, log=True),
    ]),
    Section("exp", "Expander", toggle="exp_on", needs_lsp=True,
            blurb="A gentler gate: pushes quiet sounds down by a ratio instead of cutting them.", params=[
        Param("exp_on", "Enabled", kind="bool", default=0),
        Param("exp_thr", "Threshold", "dB", -80, 0, 0.5, -45, 1),
        Param("exp_ratio", "Ratio", ":1", 1, 10, 0.1, 2, 1),
        Param("exp_knee", "Knee", "dB", -24, 0, 0.5, -6, 1),
        Param("exp_at", "Attack", "ms", 0.1, 200, 0.1, 5, 1, log=True),
        Param("exp_rt", "Release", "ms", 5, 2000, 1, 200, 0, log=True),
    ]),
    Section("eq", "Equaliser", toggle="eq_on", blurb="Four-band tone shaping.", params=[
        Param("eq_on", "Enabled", kind="bool", default=1),
        Param("eq_ls_f", "Low shelf freq", "Hz", 40, 500, 1, 120, 0, log=True),
        Param("eq_ls_g", "Low shelf gain", "dB", -15, 15, 0.1, -2, 1, tip="Cut to reduce boominess/proximity effect."),
        Param("eq_p1_f", "Mid 1 freq", "Hz", 100, 2000, 1, 300, 0, log=True),
        Param("eq_p1_g", "Mid 1 gain", "dB", -15, 15, 0.1, -2, 1, tip="Cut around 250-400 Hz for less 'boxy' sound."),
        Param("eq_p1_q", "Mid 1 Q", "", 0.3, 6, 0.05, 1.0, 2),
        Param("eq_p2_f", "Mid 2 freq", "Hz", 1000, 8000, 10, 3500, 0, log=True),
        Param("eq_p2_g", "Mid 2 gain", "dB", -15, 15, 0.1, 2, 1, tip="Boost around 3-5 kHz for clarity."),
        Param("eq_p2_q", "Mid 2 Q", "", 0.3, 6, 0.05, 1.0, 2),
        Param("eq_hs_f", "High shelf freq", "Hz", 4000, 16000, 10, 10000, 0, log=True),
        Param("eq_hs_g", "High shelf gain", "dB", -15, 15, 0.1, 0, 1, tip="Boost for 'air', cut to tame sibilance."),
    ]),
    Section("comp", "Compressor", toggle="comp_on", needs_lsp=True,
            blurb="Evens out loud and quiet speech.", params=[
        Param("comp_on", "Enabled", kind="bool", default=1),
        Param("comp_thr", "Threshold", "dB", -60, 0, 0.5, -24, 1),
        Param("comp_ratio", "Ratio", ":1", 1, 20, 0.1, 3, 1),
        Param("comp_knee", "Knee", "dB", -24, 0, 0.5, -6, 1),
        Param("comp_at", "Attack", "ms", 0.1, 200, 0.1, 10, 1, log=True),
        Param("comp_rt", "Release", "ms", 5, 2000, 1, 120, 0, log=True),
        Param("comp_mk", "Make-up gain", "dB", 0, 30, 0.1, 4, 1),
    ]),
    Section("lim", "Limiter", toggle="lim_on", needs_lsp=True,
            blurb="Safety net: the output never goes above the ceiling.", params=[
        Param("lim_on", "Enabled", kind="bool", default=1),
        Param("lim_ceil", "Ceiling", "dB", -24, 0, 0.1, -1, 1),
        Param("lim_lk", "Look-ahead", "ms", 0.1, 20, 0.1, 0.1, 1,
              tip="Adds this much delay. Keep at 0.1 for calls; 5 ms is cleaner for recordings."),
        Param("lim_rt", "Release", "ms", 0.25, 20, 0.05, 5, 2),
    ]),
    Section("output", "Output", params=[
        Param("out_gain", "Output gain", "dB", -30, 20, 0.1, 0, 1),
    ]),
]

PARAMS: dict[str, Param] = {p.key: p for s in SECTIONS for p in s.params}

DEFAULTS: dict[str, float] = {k: p.default for k, p in PARAMS.items()}


def _preset(**overrides: float) -> dict[str, float]:
    d = dict(DEFAULTS)
    d.update(overrides)
    return d


BUILTIN_PRESETS: dict[str, dict[str, float]] = {
    "Call": _preset(),
    "Recording - natural": _preset(
        gate_on=0, exp_on=1, exp_thr=-48, exp_ratio=2,
        comp_thr=-20, comp_ratio=2, comp_at=15, comp_rt=150, comp_mk=2,
        lim_lk=5,
    ),
    "Recording - broadcast": _preset(
        hpf_freq=90, gate_on=0, exp_on=1, exp_thr=-45, exp_ratio=2.5,
        eq_ls_g=-3, eq_p1_g=-3, eq_p2_g=3, eq_hs_g=2,
        comp_thr=-28, comp_ratio=4, comp_at=5, comp_rt=100, comp_mk=8,
        lim_ceil=-1.5, lim_lk=5,
    ),
    "Flat (gain only)": _preset(
        hpf_on=0, gate_on=0, exp_on=0, eq_on=0, comp_on=0, lim_on=0,
    ),
}


def clamp_settings(s: dict) -> dict[str, float]:
    """Fill missing keys with defaults and clamp everything into range."""
    out: dict[str, float] = {}
    for k, p in PARAMS.items():
        v = s.get(k, p.default)
        try:
            v = float(v)
        except (TypeError, ValueError):
            v = p.default
        out[k] = min(p.max, max(p.min, v))
    return out
