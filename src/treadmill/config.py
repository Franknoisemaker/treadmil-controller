"""Optional owner config (`config.toml`, see config.example.toml)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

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
