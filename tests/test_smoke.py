from bin.version import __version__
from adapters.storage.config_store import config_file, load_config


def test_version_is_string():
    assert isinstance(__version__, str)
    assert __version__.count(".") >= 1


def test_config_generated_when_missing(tmp_path):
    path = config_file(tmp_path)
    assert not path.exists()

    config = load_config(tmp_path)

    assert path.is_file()
    assert config.scan.max_line_chars == 4096
    assert config.reports.keep_days == 30
    assert config.upload.keep_days == 7
    assert config.web.host == "127.0.0.1"
    assert config.rules.dir.endswith("rules")
    assert config.log.level == "INFO"
    assert config.log.max_bytes == 1_000_000
    assert config.log.backups == 3


def test_config_reads_existing_values(tmp_path):
    path = config_file(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(
        "reports:\n  keep_days: 7\nscan:\n  max_line_chars: 128\n",
        encoding="utf-8",
    )

    config = load_config(tmp_path)

    assert config.reports.keep_days == 7
    assert config.scan.max_line_chars == 128
    assert config.reports.latest_copy is True


def test_local_config_overrides_base(tmp_path):
    path = config_file(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(
        "reports:\n  keep_days: 30\nscan:\n  max_line_chars: 4096\n",
        encoding="utf-8",
    )
    local = tmp_path / "config" / "local.config.yaml"
    local.write_text(
        "reports:\n  keep_days: 7\nscan:\n  log_dir: /tmp/logs\n",
        encoding="utf-8",
    )

    config = load_config(tmp_path)

    assert config.reports.keep_days == 7
    assert config.scan.max_line_chars == 4096
    assert config.scan.log_dir.endswith("logs")
