"""Optional owner config (`config.toml`, see config.example.toml)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from treadmill.ftms import MAX_KMH, LimitError, cap_units

DEFAULT_PATH = Path("config.toml")


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    write_uuid: str | None = None
    notify_uuid: str | None = None
    name_prefixes: tuple[str, ...] | None = None  # None: use devices.DEFAULT_PREFIXES


def load_config(path: Path = DEFAULT_PATH) -> Config:
    """A missing file means no fallback UUIDs; a malformed one is an error."""
    if not path.exists():
        return Config()
    try:
        data = tomllib.loads(path.read_text())
    except (tomllib.TOMLDecodeError, OSError) as e:
        raise ConfigError(f"cannot read {path}: {e}") from e
    ble = data.get("ble", {})
    if not isinstance(ble, dict):
        raise ConfigError(f"{path}: [ble] must be a table")
    values = {}
    for key in ("write_uuid", "notify_uuid"):
        v = ble.get(key)
        if v is not None and not isinstance(v, str):
            raise ConfigError(f"{path}: [ble] {key} must be a string")
        values[key] = v or None
    scan = data.get("scan", {})
    if not isinstance(scan, dict):
        raise ConfigError(f"{path}: [scan] must be a table")
    prefixes = scan.get("name_prefixes")
    if prefixes is not None:
        if not isinstance(prefixes, list) or not prefixes or not all(
            isinstance(p, str) and p for p in prefixes
        ):
            raise ConfigError(f"{path}: [scan] name_prefixes must be a non-empty list of strings")
        values["name_prefixes"] = tuple(prefixes)
    return Config(**values)


def load_speed_cap(path: Path = DEFAULT_PATH) -> float:
    """`[speed] max_kmh`, or the treadmill's 10.0 km/h when it is not set.

    Kept out of `load_config` so that a bad cap cannot break `scan` or `listen`.
    """
    if not path.exists():
        return MAX_KMH
    try:
        data = tomllib.loads(path.read_text())
    except (ValueError, OSError) as e:
        raise ConfigError(f"cannot read {path}: {e}") from e
    speed = data.get("speed", {})
    if not isinstance(speed, dict):
        raise ConfigError(f"{path}: [speed] must be a table")
    unknown = sorted(set(speed) - {"max_kmh"})
    if unknown:  # a misspelled cap must not silently mean "no lower cap"
        raise ConfigError(f"{path}: [speed] has unknown settings: {', '.join(unknown)} (only max_kmh is known)")
    cap = speed.get("max_kmh", MAX_KMH)
    try:
        return cap_units(cap) / 100  # as it will be enforced: 5.55 is 5.5
    except LimitError as e:
        raise ConfigError(f"{path}: [speed] max_kmh: {e}") from e
