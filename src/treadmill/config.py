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
    return Config(**values)
