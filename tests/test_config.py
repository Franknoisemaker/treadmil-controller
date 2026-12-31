import pytest

from treadmill.config import Config, ConfigError, load_config, load_speed_cap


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
    from pathlib import Path

    example = Path(__file__).parent.parent / "config.example.toml"
    assert load_config(example) == Config()
    assert load_speed_cap(example) == 10.0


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
