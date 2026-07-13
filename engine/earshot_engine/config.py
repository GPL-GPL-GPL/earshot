"""Engine configuration — dataclasses + TOML at %LOCALAPPDATA%\\earshot2\\config.toml.

Defaults are the design-doc constants (docs/design/engine.md §2-§4):
200ms silence floor / 2000ms cap endpointing, 8s no-speech timeout, 7s
follow-up window, 900ms ack timer, barge-in Silero 0.7 with 6-of-8 debounce
and +6dB energy guard, 8s pre-roll ring, WS port 8517, tiered router.

Devices are selected by case-insensitive substring match ("USB",
"Sound Blaster") — never by index, never "default" (engine.md Risk 5).
Load is lenient (unknown keys in an old file are ignored); ``patch()`` is
strict (unknown keys raise) because it backs the ``settings.patch`` cmd.
"""

from __future__ import annotations

import json
import os
import tomllib
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any, Mapping

from .bus import RouterMode

DEFAULT_WS_PORT = 8517


def config_dir() -> Path:
    """%LOCALAPPDATA%\\earshot2 (created on demand by save())."""
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "earshot2"


def default_config_path() -> Path:
    return config_dir() / "config.toml"


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"  # loopback only, always (ARCHITECTURE topology)
    port: int = DEFAULT_WS_PORT


@dataclass
class AudioConfig:
    input_device: str = ""  # substring matcher; "" = system default (W0)
    output_device: str = ""
    pre_roll_s: float = 8.0
    half_duplex: bool = False  # last rung of the AEC fallback ladder ONLY


@dataclass
class EndpointConfig:
    silence_floor_ms: int = 200
    recheck_ms: list[int] = field(default_factory=lambda: [400, 800, 1400])
    silence_cap_ms: int = 2000
    no_speech_timeout_ms: int = 8000
    max_utterance_s: int = 60


@dataclass
class BargeinConfig:
    vad_threshold_listening: float = 0.5
    vad_threshold_speaking: float = 0.7
    debounce_chunks: int = 6  # >= 6 of the last 8 Silero chunks (~250ms)
    debounce_window: int = 8
    energy_guard_db: float = 6.0
    false_trigger_max_s: float = 0.25


@dataclass
class TtsConfig:
    router_mode: str = RouterMode.TIERED.value
    follow_up_ms: int = 7000
    ack_delay_ms: int = 900


_SECTIONS = ("server", "audio", "endpoint", "bargein", "tts")


@dataclass
class Config:
    server: ServerConfig = field(default_factory=ServerConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    endpoint: EndpointConfig = field(default_factory=EndpointConfig)
    bargein: BargeinConfig = field(default_factory=BargeinConfig)
    tts: TtsConfig = field(default_factory=TtsConfig)
    # where this config was loaded from / saves to; None = default path
    path: Path | None = field(default=None, repr=False, compare=False)

    # -- serialization ------------------------------------------------------

    def to_dict(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for section in _SECTIONS:
            sec = getattr(self, section)
            out[section] = {f.name: getattr(sec, f.name) for f in fields(sec)}
        return out

    def save(self, path: Path | None = None) -> Path:
        """Write TOML (tiny hand emitter — stdlib has no writer; W0 deps only)."""
        target = Path(path) if path is not None else (self.path or default_config_path())
        target.parent.mkdir(parents=True, exist_ok=True)
        lines: list[str] = ["# earshot2 engine config — edited by settings.patch and by hand\n"]
        for section, values in self.to_dict().items():
            lines.append(f"[{section}]")
            for key, value in values.items():
                lines.append(f"{key} = {_toml_value(value)}")
            lines.append("")
        target.write_text("\n".join(lines), encoding="utf-8", newline="\n")
        self.path = target
        return target

    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        """Defaults, overlaid with the TOML file if it exists (lenient)."""
        target = Path(path) if path is not None else default_config_path()
        cfg = cls(path=target)
        if target.is_file():
            with target.open("rb") as fh:
                data = tomllib.load(fh)
            for section, values in data.items():
                if section not in _SECTIONS or not isinstance(values, dict):
                    continue
                sec = getattr(cfg, section)
                known = {f.name: f for f in fields(sec)}
                for key, value in values.items():
                    if key in known:
                        try:
                            setattr(sec, key, _coerce(getattr(sec, key), value, f"{section}.{key}"))
                        except ValueError:
                            pass  # lenient on load: keep the default
        return cfg

    # -- partial update ------------------------------------------------------

    def patch(self, patch: Mapping[str, Any]) -> "Config":
        """Apply a nested partial update, e.g. ``{"tts": {"router_mode": "all_local"}}``.

        Strict: unknown sections/keys or wrong types raise ValueError and
        nothing is applied (validate-all-then-apply).
        """
        staged: list[tuple[Any, str, Any]] = []
        for section, values in patch.items():
            if section not in _SECTIONS:
                raise ValueError(f"unknown config section: {section!r}")
            if not isinstance(values, Mapping):
                raise ValueError(f"config section {section!r} patch must be a table/dict")
            sec = getattr(self, section)
            known = {f.name for f in fields(sec)}
            for key, value in values.items():
                if key not in known:
                    raise ValueError(f"unknown config key: {section}.{key}")
                coerced = _coerce(getattr(sec, key), value, f"{section}.{key}")
                if section == "tts" and key == "router_mode":
                    allowed = {m.value for m in RouterMode}
                    if coerced not in allowed:
                        raise ValueError(
                            f"tts.router_mode must be one of {sorted(allowed)}, got {coerced!r}"
                        )
                staged.append((sec, key, coerced))
        for sec, key, value in staged:
            setattr(sec, key, value)
        return self


def _coerce(current: Any, new: Any, where: str) -> Any:
    """Type-check ``new`` against the current value's type (bool is not int)."""
    if isinstance(current, bool):
        if not isinstance(new, bool):
            raise ValueError(f"{where} expects bool, got {type(new).__name__}")
        return new
    if isinstance(current, int):
        if isinstance(new, bool) or not isinstance(new, int):
            raise ValueError(f"{where} expects int, got {type(new).__name__}")
        return new
    if isinstance(current, float):
        if isinstance(new, bool) or not isinstance(new, (int, float)):
            raise ValueError(f"{where} expects number, got {type(new).__name__}")
        return float(new)
    if isinstance(current, str):
        if not isinstance(new, str):
            raise ValueError(f"{where} expects string, got {type(new).__name__}")
        return new
    if isinstance(current, list):
        if not isinstance(new, list) or not all(isinstance(x, int) and not isinstance(x, bool) for x in new):
            raise ValueError(f"{where} expects a list of ints")
        return list(new)
    raise ValueError(f"{where}: unsupported config value type {type(current).__name__}")


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value)  # valid TOML basic string
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    raise TypeError(f"cannot serialize {type(value).__name__} to TOML")


assert all(is_dataclass(t) for t in (ServerConfig, AudioConfig, EndpointConfig, BargeinConfig, TtsConfig))
