"""Talking to PipeWire, systemd and ALSA via their command-line tools."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from .graph import CAPTURE_NODE, SOURCE_NODE

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "yeti-rack"
PW_CONF = CONFIG_DIR / "yeti-rack.conf"
SETTINGS_FILE = CONFIG_DIR / "settings.json"
UNIT_NAME = "yeti-rack.service"
UNIT_FILE = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "systemd" / "user" / UNIT_NAME

UNIT_TEXT = f"""[Unit]
Description=Yeti Rack microphone processing (PipeWire filter-chain)
After=pipewire.service wireplumber.service
BindsTo=pipewire.service

[Service]
Type=simple
ExecStart=/usr/bin/pipewire -c {PW_CONF}
Restart=on-failure
RestartSec=2
Slice=session.slice

[Install]
WantedBy=pipewire.service
"""

YETI_HW_CONTROL = "Mic Capture Volume"


def _run(*args: str, timeout: float = 3.0) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


# ---------------------------------------------------------------- sources

def find_yeti_source() -> str | None:
    """Name of the raw Yeti capture source, e.g. alsa_input.usb-Blue_Microphones_Yeti..."""
    try:
        out = _run("pactl", "list", "sources", "short").stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in out.splitlines():
        cols = line.split("\t")
        if len(cols) > 1 and cols[1].startswith("alsa_input.") and "yeti" in cols[1].lower():
            return cols[1]
    return None


def source_exists(name: str) -> bool:
    try:
        out = _run("pactl", "list", "sources", "short").stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return any(line.split("\t")[1:2] == [name] for line in out.splitlines())


def default_source() -> str:
    try:
        return _run("pactl", "get-default-source").stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def set_default_source(name: str) -> bool:
    try:
        return _run("pactl", "set-default-source", name).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# ---------------------------------------------------------------- live params

def set_controls(ctl: dict[str, float]) -> tuple[bool, str]:
    """Push control values to the running filter-chain without restarting it."""
    if not ctl:
        return True, ""
    items = " ".join(f'"{k}" {v:.6g}' for k, v in ctl.items())
    try:
        r = _run("pw-cli", "set-param", CAPTURE_NODE, "Props", f"{{ params = [ {items} ] }}")
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    err = (r.stderr or "").strip()
    return r.returncode == 0 and "Error" not in err, err


def read_controls() -> dict[str, float]:
    """Current control values as reported by the filter-chain (used to check it is alive)."""
    try:
        out = _run("pw-cli", "enum-params", CAPTURE_NODE, "Props").stdout
    except (OSError, subprocess.TimeoutExpired):
        return {}
    vals: dict[str, float] = {}
    for m in re.finditer(r'String "([^"]+:[^"]+)"\s+(?:Float|Double|Int) (-?[\d.eE+-]+)', out):
        vals[m.group(1)] = float(m.group(2))
    return vals


# ---------------------------------------------------------------- service

def write_service_files(conf_text: str) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    PW_CONF.write_text(conf_text)
    UNIT_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not UNIT_FILE.exists() or UNIT_FILE.read_text() != UNIT_TEXT:
        UNIT_FILE.write_text(UNIT_TEXT)
        _run("systemctl", "--user", "daemon-reload")


def service_active() -> bool:
    try:
        return _run("systemctl", "--user", "is-active", UNIT_NAME).stdout.strip() == "active"
    except (OSError, subprocess.TimeoutExpired):
        return False


def service_enabled() -> bool:
    try:
        return _run("systemctl", "--user", "is-enabled", UNIT_NAME).stdout.strip() == "enabled"
    except (OSError, subprocess.TimeoutExpired):
        return False


def service_start(enable: bool = True) -> tuple[bool, str]:
    args = ["systemctl", "--user", "enable", "--now", UNIT_NAME] if enable else \
           ["systemctl", "--user", "start", UNIT_NAME]
    r = _run(*args, timeout=10)
    return r.returncode == 0, r.stderr.strip()


def service_restart() -> tuple[bool, str]:
    r = _run("systemctl", "--user", "restart", UNIT_NAME, timeout=10)
    return r.returncode == 0, r.stderr.strip()


def service_stop(disable: bool = True) -> tuple[bool, str]:
    args = ["systemctl", "--user", "disable", "--now", UNIT_NAME] if disable else \
           ["systemctl", "--user", "stop", UNIT_NAME]
    r = _run(*args, timeout=10)
    return r.returncode == 0, r.stderr.strip()


def service_log(lines: int = 30) -> str:
    try:
        return _run("journalctl", "--user", "-u", UNIT_NAME, "-n", str(lines), "--no-pager").stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


# ---------------------------------------------------------------- Yeti hardware gain

def yeti_card() -> str | None:
    """ALSA card index of the Yeti, from /proc/asound/cards."""
    try:
        text = Path("/proc/asound/cards").read_text()
    except OSError:
        return None
    for m in re.finditer(r"^\s*(\d+)\s+\[[^\]]*\]:\s*(.*)$", text, re.M):
        if "yeti" in m.group(2).lower():
            return m.group(1)
    # second line of each entry holds the long name
    for m in re.finditer(r"^\s*(\d+)\s+\[.*\n\s+(.*)$", text, re.M):
        if "yeti" in m.group(2).lower():
            return m.group(1)
    return None


def get_hw_boost() -> int | None:
    card = yeti_card()
    if card is None:
        return None
    try:
        out = _run("amixer", "-c", card, "cget", f"name={YETI_HW_CONTROL}").stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r": values=(\d+)", out)
    return int(m.group(1)) if m else None


def set_hw_boost(db: int) -> bool:
    """The Yeti's control runs 0..34 in 1 dB steps, so the raw value equals dB."""
    card = yeti_card()
    if card is None:
        return False
    db = max(0, min(34, int(round(db))))
    try:
        return _run("amixer", "-c", card, "cset", f"name={YETI_HW_CONTROL}", f"{db},{db}").returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# ---------------------------------------------------------------- monitoring

MONITOR_NODE = "yeti_rack_monitor"           # pw-loopback names its streams input./output.<this>
YETI_DIRECT_MONITOR = "Mic Playback Switch"  # the Yeti's own zero-latency mic -> headphone feed


def list_sinks() -> list[dict]:
    """Output devices: [{name, description, port}], port = active port name."""
    try:
        r = _run("pactl", "-f", "json", "list", "sinks")
        return [{"name": s["name"], "description": s.get("description") or s["name"],
                 "port": s.get("active_port") or ""} for s in json.loads(r.stdout)]
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        return []


def default_sink() -> str:
    try:
        return _run("pactl", "get-default-sink").stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def monitor_args(sink: str) -> list[str]:
    return ["-n", MONITOR_NODE, "-C", SOURCE_NODE, "-P", sink, "-c", "1", "-m", "[ MONO ]", "-l", "10",
            "-i", '{ node.description = "Yeti Rack monitor (in)" node.dont-reconnect = true }',
            "-o", '{ node.description = "Yeti Rack monitor" media.name = "Yeti Rack monitor" '
                  'node.dont-reconnect = true }']


def set_monitor_volume(db: float) -> bool:
    lin = min(10.0, 10 ** (db / 20))
    try:
        r = _run("pw-cli", "set-param", f"output.{MONITOR_NODE}", "Props",
                 f"{{ channelVolumes = [ {lin:.5f} ] }}")
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0 and "Error" not in r.stderr


def get_direct_monitor() -> bool | None:
    card = yeti_card()
    if card is None:
        return None
    try:
        out = _run("amixer", "-c", card, "cget", f"name={YETI_DIRECT_MONITOR}").stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r": values=(on|off)", out)
    return (m.group(1) == "on") if m else None


def set_direct_monitor(on: bool) -> bool:
    card = yeti_card()
    if card is None:
        return False
    try:
        return _run("amixer", "-c", card, "cset", f"name={YETI_DIRECT_MONITOR}",
                    "on" if on else "off").returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# ---------------------------------------------------------------- settings file

def load_settings() -> dict:
    try:
        return json.loads(SETTINGS_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save_settings(data: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True))
    tmp.replace(SETTINGS_FILE)


__all__ = [n for n in dir() if not n.startswith("_")] + ["SOURCE_NODE"]
