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


ESTIMATE, TREADMILL, NO_DISTANCE = "estimate", "treadmill", "none"
DISTANCE_KINDS = (ESTIMATE, TREADMILL, NO_DISTANCE)
MIN_FACTOR, MAX_FACTOR = 0.5, 2.0
# Every section of the file and, for those of a workout, every setting.
_SECTIONS = ("ble", "scan", "speed", "workouts", "distance")
_WORKOUT_SETTINGS = {"workouts": ("folder",), "distance": ("kind", "factor")}


@dataclass(frozen=True)
class WorkoutSettings:
    """Where the window's workout CSVs go, and which distance they hold."""

    folder: Path = Path("workouts")
    distance: str = ESTIMATE  # one of DISTANCE_KINDS
    factor: float = 1.0  # for the estimate only


def load_workout_settings(path: Path = DEFAULT_PATH) -> WorkoutSettings:
    """`[workouts] folder`, `[distance] kind` and `factor`.

    Only for the window, as `load_speed_cap`: a mistake here breaks no other command. That is also why
    unknown sections are refused here only: `[workout]` must not silently mean the default.
    """
    if not path.exists():
        return WorkoutSettings()
    try:
        data = tomllib.loads(path.read_text())
    except (ValueError, OSError) as e:
        raise ConfigError(f"cannot read {path}: {e}") from e
    unknown = sorted(set(data) - set(_SECTIONS))
    if unknown:
        known = ", ".join(f"[{name}]" for name in _SECTIONS)
        raise ConfigError(f"{path} has unknown sections or settings outside one: {', '.join(unknown)} (only {known} are known)")
    for section, known in _WORKOUT_SETTINGS.items():
        table = data.setdefault(section, {})
        if not isinstance(table, dict):
            raise ConfigError(f"{path}: [{section}] must be a table")
        unknown = sorted(set(table) - set(known))
        if unknown:
            raise ConfigError(
                f"{path}: [{section}] has unknown settings: {', '.join(unknown)} (only {' and '.join(known)} can be set)"
            )
    values: dict[str, object] = {}
    if "folder" in data["workouts"]:
        values["folder"] = _folder(path, data["workouts"]["folder"])
    if "kind" in data["distance"]:
        values["distance"] = kind = data["distance"]["kind"]
        if kind not in DISTANCE_KINDS:
            allowed = ", ".join(f'"{k}"' for k in DISTANCE_KINDS)
            raise ConfigError(f"{path}: [distance] kind must be one of {allowed}, not {kind!r}")
    if "factor" in data["distance"]:
        factor = data["distance"]["factor"]
        is_number = isinstance(factor, (int, float)) and not isinstance(factor, bool)
        if not is_number or not MIN_FACTOR <= factor <= MAX_FACTOR:
            raise ConfigError(
                f"{path}: [distance] factor must be a number from {MIN_FACTOR} to {MAX_FACTOR}, not {factor!r}"
            )
        values["factor"] = float(factor)
    return WorkoutSettings(**values)


def _folder(path: Path, folder: object) -> Path:
    """Only what can never be a folder is refused here; whether it can be made shows when a workout starts."""
    if not isinstance(folder, str) or not folder.strip() or "\0" in folder:
        raise ConfigError(f"{path}: [workouts] folder must be the path of a folder, such as \"~/Workouts\", not {folder!r}")
    try:
        return Path(folder).expanduser()
    except RuntimeError as e:  # ~somebody
        raise ConfigError(f"{path}: [workouts] folder must be the path of a folder, not {folder!r}: {e}") from e
