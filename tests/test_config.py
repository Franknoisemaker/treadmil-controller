from pathlib import Path

import pytest

from treadmill.config import (
    Config, ConfigError, WorkoutSettings, load_config, load_speed_cap, load_workout_settings,
)


def test_missing_file_means_no_fallback(tmp_path):
    assert load_config(tmp_path / "config.toml") == Config()


def test_reads_ble_uuids(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[ble]\nwrite_uuid = "0000ffe1-0000-1000-8000-00805f9b34fb"\nnotify_uuid = "x"\n')
    assert load_config(p) == Config("0000ffe1-0000-1000-8000-00805f9b34fb", "x")


def test_file_without_ble_table(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("# nothing yet\n")
    assert load_config(p) == Config()


def test_reads_name_prefixes(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[scan]\nname_prefixes = ["LJJ-", "FS-"]\n')
    assert load_config(p).name_prefixes == ("LJJ-", "FS-")


@pytest.mark.parametrize(
    "text",
    [
        "[ble\n",
        "ble = 3\n",
        "[ble]\nwrite_uuid = 5\n",
        "scan = 1\n",
        "[scan]\nname_prefixes = \"LJJ-\"\n",
        "[scan]\nname_prefixes = []\n",
        "[scan]\nname_prefixes = [\"\"]\n",
    ],
)
def test_malformed_config_is_an_error(tmp_path, text):
    p = tmp_path / "config.toml"
    p.write_text(text)
    with pytest.raises(ConfigError):
        load_config(p)


def test_example_config_parses():
    example = Path(__file__).parent.parent / "config.example.toml"
    assert load_config(example) == Config()
    assert load_speed_cap(example) == 10.0
    assert load_workout_settings(example) == WorkoutSettings()


@pytest.mark.parametrize("text, cap", [("", 10.0), ("[speed]\n", 10.0), ("[speed]\nmax_kmh = 5\n", 5.0),
                                       ("[speed]\nmax_kmh = 1.7\n", 1.7), ("[speed]\nmax_kmh = 10\n", 10.0),
                                       ("[speed]\nmax_kmh = 5.55\n", 5.5)])
def test_speed_cap(tmp_path, text, cap):
    p = tmp_path / "config.toml"
    assert load_speed_cap(p) == 10.0  # no file
    p.write_text(text)
    assert load_speed_cap(p) == cap


@pytest.mark.parametrize(
    "text",
    ["speed = 5\n", "[speed\n", "[speed]\nmax_kmph = 5\n"]
    + [f"[speed]\nmax_kmh = {v}\n" for v in ("10.1", "1.6", "1.0", "nan", "inf", '"5"', "true", "-3", "1" + "0" * 400)],
)
def test_bad_speed_cap(tmp_path, text):
    p = tmp_path / "config.toml"
    p.write_text(text)
    with pytest.raises(ConfigError):
        load_speed_cap(p)
    if not text.startswith("[speed\n"):
        assert load_config(p) == Config()  # scan and listen do not care


@pytest.mark.parametrize("text, settings", [
    ("", WorkoutSettings(Path("workouts"), "estimate", 1.0)),
    ("[workouts]\n[distance]\n[ble]\n[scan]\n[speed]\n", WorkoutSettings()),
    ('[workouts]\nfolder = "/some where/else"\n', WorkoutSettings(folder=Path("/some where/else"))),
    ('[workouts]\nfolder = "~/runs"\n', WorkoutSettings(folder=Path.home() / "runs")),
    ("[distance]\nfactor = 1.05\n", WorkoutSettings(factor=1.05)),
    ("[distance]\nfactor = 2\n", WorkoutSettings(factor=2.0)),
    ("[distance]\nfactor = 0.5\n", WorkoutSettings(factor=0.5)),
    ('[distance]\nkind = "treadmill"\n', WorkoutSettings(distance="treadmill")),
    ('[distance]\nkind = "none"\n', WorkoutSettings(distance="none")),
])
def test_workout_settings(tmp_path, text, settings):
    p = tmp_path / "config.toml"
    assert load_workout_settings(p) == WorkoutSettings()  # no file
    p.write_text(text)
    assert load_workout_settings(p) == settings


FACTOR = "[distance] factor must be a number from 0.5 to 2.0"
BAD_WORKOUT_SETTINGS = [
    *((f"[distance]\nfactor = {v}\n", FACTOR) for v in ("0.4", "2.1", "nan", "inf", "-1", "true", '"1.05"', "1" + "0" * 400)),
    ('[distance]\nkind = "guess"\n', '[distance] kind must be one of "estimate", "treadmill", "none"'),
    ("[distance]\nkind = []\n", "[distance] kind must be one of"),
    ("[distance]\nfaktor = 1\n", "[distance] has unknown settings: faktor (only kind and factor can be set)"),
    ("distance = 1\n", "[distance] must be a table"),
    *((f"[workouts]\nfolder = {v}\n", "[workouts] folder must be the path of a folder") for v in (
        '""', '"  "', "3", '"a\\u0000b"', '"~nobody-of-that-name/x"')),
    ("[workouts]\ndir = 'x'\n", "[workouts] has unknown settings: dir (only folder can be set)"),
    ("workouts = 'x'\n", "[workouts] must be a table"),
    ("[workout]\nfolder = 'x'\n", "unknown sections or settings outside one: workout"),
    ("factor = 1.05\n", "unknown sections or settings outside one: factor"),
]


@pytest.mark.parametrize("text, said", BAD_WORKOUT_SETTINGS)
def test_bad_workout_settings(tmp_path, text, said):
    p = tmp_path / "config.toml"
    p.write_text(text)
    with pytest.raises(ConfigError) as e:
        load_workout_settings(p)
    assert said in str(e.value) and "\n" not in str(e.value)
    assert load_config(p) == Config() and load_speed_cap(p) == 10.0  # nothing else cares
