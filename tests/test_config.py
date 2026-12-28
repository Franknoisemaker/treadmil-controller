import pytest

from treadmill.config import Config, ConfigError, load_config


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
