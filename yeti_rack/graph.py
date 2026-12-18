"""Builds the PipeWire filter-chain config and maps settings -> control values.

Signal flow (mono):
  Yeti FL+FR -> downmix -> high-pass -> low-pass -> pre-amp (2 stages) -> gate -> expander
  -> low shelf -> mid 1 -> mid 2 -> high shelf -> compressor -> limiter -> output gain
"""
from __future__ import annotations

import math
import os

from .params import clamp_settings

LSP_DIR_CANDIDATES = ["/usr/lib/lv2/lsp-plugins.lv2", "/usr/lib/x86_64-linux-gnu/lv2/lsp-plugins.lv2",
                      "/usr/local/lib/lv2/lsp-plugins.lv2", os.path.expanduser("~/.lv2/lsp-plugins.lv2")]
LSP_URI = "http://lsp-plug.in/plugins/lv2/"

SOURCE_NODE = "yeti_rack"            # the processed virtual microphone apps record from
CAPTURE_NODE = "yeti_rack_capture"   # filter-chain's input stream; we set params on this
DESCRIPTION = "Yeti (Processed)"

MIXER_MAX = 10.0                     # builtin mixer gain ceiling (+20 dB) per stage
GRAPH_VERSION = 2                    # bump when the node layout changes: forces a service restart
LPF_OFF_HZ = 23500.0                 # "off": corner just under Nyquist (24 kHz), inaudible


def have_lsp() -> bool:
    return any(os.path.exists(os.path.join(d, "gate_mono.ttl")) for d in LSP_DIR_CANDIDATES)


def db2lin(db: float) -> float:
    return 10.0 ** (db / 20.0)


def _split_gain(lin: float) -> tuple[float, float]:
    """Spread a linear gain over two mixer stages, each limited to MIXER_MAX."""
    a = min(lin, MIXER_MAX)
    b = lin / a if a > 0 else 0.0
    return a, min(b, MIXER_MAX)


# Order of processing nodes. (name, type, label/plugin, needs_lsp)
def _nodes(lsp: bool) -> list[tuple[str, str, str]]:
    n = [
        ("downmix", "builtin", "mixer"),
        ("hpf", "builtin", "bq_highpass"),
        ("lpf", "builtin", "bq_lowpass"),
        ("pre1", "builtin", "mixer"),
        ("pre2", "builtin", "mixer"),
    ]
    if lsp:
        n += [("gate", "lv2", LSP_URI + "gate_mono"),
              ("exp", "lv2", LSP_URI + "expander_mono")]
    n += [
        ("eq_ls", "builtin", "bq_lowshelf"),
        ("eq_p1", "builtin", "bq_peaking"),
        ("eq_p2", "builtin", "bq_peaking"),
        ("eq_hs", "builtin", "bq_highshelf"),
    ]
    if lsp:
        n += [("comp", "lv2", LSP_URI + "compressor_mono"),
              ("lim", "lv2", LSP_URI + "limiter_mono")]
    n += [("out", "builtin", "mixer")]
    return n


def _ports(name: str, typ: str) -> tuple[str, str]:
    if typ == "lv2":
        return f"{name}:in", f"{name}:out"
    if name in ("downmix", "pre1", "pre2", "out"):
        return f"{name}:In 1", f"{name}:Out"
    return f"{name}:In", f"{name}:Out"


def controls(settings: dict, lsp: bool, bypass: bool = False) -> dict[str, float]:
    """All control values for the graph, keyed 'node:port'.

    bypass=True keeps the gain stages but makes every processor neutral, for A/B listening.
    """
    s = clamp_settings(settings)
    on = (lambda k: 0.0 if bypass else float(s[k] >= 0.5))

    c: dict[str, float] = {
        "downmix:Gain 1": 0.5, "downmix:Gain 2": 0.5,
        "hpf:Freq": s["hpf_freq"] if on("hpf_on") else 5.0, "hpf:Q": 0.707,
        "lpf:Freq": s["lpf_freq"] if on("lpf_on") else LPF_OFF_HZ, "lpf:Q": 0.707,
    }
    c["pre1:Gain 1"], c["pre2:Gain 1"] = _split_gain(db2lin(s["preamp"]))

    eq = on("eq_on")
    c.update({
        "eq_ls:Freq": s["eq_ls_f"], "eq_ls:Q": 0.707, "eq_ls:Gain": s["eq_ls_g"] * eq,
        "eq_p1:Freq": s["eq_p1_f"], "eq_p1:Q": s["eq_p1_q"], "eq_p1:Gain": s["eq_p1_g"] * eq,
        "eq_p2:Freq": s["eq_p2_f"], "eq_p2:Q": s["eq_p2_q"], "eq_p2:Gain": s["eq_p2_g"] * eq,
        "eq_hs:Freq": s["eq_hs_f"], "eq_hs:Q": 0.707, "eq_hs:Gain": s["eq_hs_g"] * eq,
    })
    c["out:Gain 1"] = min(db2lin(s["out_gain"]), MIXER_MAX)

    if lsp:
        c.update({
            "gate:enabled": on("gate_on"),
            "gate:scm": 1,                                  # RMS sidechain
            "gate:gt": db2lin(s["gate_thr"]),
            "gate:gh": 1.0 if s["gate_hyst"] > 0 else 0.0,
            "gate:ht": db2lin(max(-80.0, s["gate_thr"] - s["gate_hyst"])),
            "gate:gr": db2lin(s["gate_range"]),
            "gate:at": s["gate_at"], "gate:hold": s["gate_hold"], "gate:rt": s["gate_rt"],

            "exp:enabled": on("exp_on"),
            "exp:em": 0,                                    # downward
            "exp:scm": 1,
            "exp:al": db2lin(s["exp_thr"]), "exp:er": s["exp_ratio"], "exp:kn": db2lin(s["exp_knee"]),
            "exp:at": s["exp_at"], "exp:rt": s["exp_rt"],

            "comp:enabled": on("comp_on"),
            "comp:cm": 0, "comp:sct": 0, "comp:scm": 1,     # downward, feed-forward, RMS
            "comp:al": db2lin(s["comp_thr"]), "comp:cr": s["comp_ratio"], "comp:kn": db2lin(s["comp_knee"]),
            "comp:at": s["comp_at"], "comp:rt": s["comp_rt"], "comp:mk": db2lin(s["comp_mk"]),

            "lim:enabled": on("lim_on"),
            "lim:mode": 0,          # Herm Thin
            "lim:boost": 0,         # don't raise output to 0 dBFS: ceiling means ceiling
            "lim:alr": 0,
            "lim:th": db2lin(s["lim_ceil"]), "lim:lk": s["lim_lk"],
            "lim:at": max(0.25, min(5.0, s["lim_lk"])),   # LSP clamps attack to look-ahead
            "lim:rt": s["lim_rt"],
        })
    return c


def _fmt(v: float) -> str:
    return f"{v:.6g}"


def build_config(settings: dict, raw_source: str, lsp: bool) -> str:
    """Return a complete pipewire.conf for a standalone `pipewire -c` process."""
    ctl = controls(settings, lsp)
    nodes = _nodes(lsp)

    node_lines = []
    for name, typ, label in nodes:
        mine = {k.split(":", 1)[1]: v for k, v in ctl.items() if k.split(":", 1)[0] == name}
        cstr = " ".join(f'"{p}" = {_fmt(v)}' for p, v in mine.items())
        if typ == "lv2":
            node_lines.append(f'{{ type = lv2 name = {name} plugin = "{label}" control = {{ {cstr} }} }}')
        else:
            node_lines.append(f'{{ type = builtin name = {name} label = {label} control = {{ {cstr} }} }}')

    links = []
    for (a, ta, _), (b, tb, _) in zip(nodes, nodes[1:]):
        links.append(f'{{ output = "{_ports(a, ta)[1]}" input = "{_ports(b, tb)[0]}" }}')

    nl = "\n                ".join(node_lines)
    ll = "\n                ".join(links)
    return f"""# Generated by Yeti Rack. Edits will be overwritten.
context.properties = {{
    log.level = 2
}}
context.spa-libs = {{
    audio.convert.* = audioconvert/libspa-audioconvert
    support.*       = support/libspa-support
}}
context.modules = [
    {{ name = libpipewire-module-rt flags = [ ifexists nofail ] }}
    {{ name = libpipewire-module-protocol-native }}
    {{ name = libpipewire-module-client-node }}
    {{ name = libpipewire-module-adapter }}
    {{ name = libpipewire-module-filter-chain
        args = {{
            node.description = "{DESCRIPTION}"
            media.name       = "{DESCRIPTION}"
            filter.graph = {{
                nodes = [
                {nl}
                ]
                links = [
                {ll}
                ]
                inputs  = [ "downmix:In 1" "downmix:In 2" ]
                outputs = [ "out:Out" ]
            }}
            capture.props = {{
                node.name         = "{CAPTURE_NODE}"
                node.description  = "Yeti Rack input"
                audio.position    = [ FL FR ]
                stream.dont-remix = true
                target.object     = "{raw_source}"
                node.dont-fallback = true
                node.passive      = true
            }}
            playback.props = {{
                node.name        = "{SOURCE_NODE}"
                node.description = "{DESCRIPTION}"
                media.class      = Audio/Source
                audio.position   = [ MONO ]
            }}
        }}
    }}
]
"""
