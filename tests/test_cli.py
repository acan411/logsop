import json
from pathlib import Path

import pytest

from adapters import cli

ROOT = Path(__file__).resolve().parents[1]


def _write_log(directory: Path, name: str, content: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(content, encoding="utf-8")
    return path


def test_version_exits_zero():
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--version"])
    assert excinfo.value.code == 0


def test_scan_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("LOGSOP_ROOT", str(tmp_path))
    log_dir = tmp_path / "logs"
    _write_log(log_dir, "app.log", "2026-12-01 10:00:00 connect: Connection refused\n")

    code = cli.main(["scan", str(log_dir), "--rules-dir", str(ROOT / "rules"), "--format", "md,json"])

    assert code == 1
    markdown_files = list((tmp_path / "reports").rglob("scan_*.md"))
    assert len(markdown_files) == 1
    text = markdown_files[0].read_text(encoding="utf-8")
    assert "上游连接被拒绝" in text
    assert "## 5. 扫描信息" in text
    assert (tmp_path / "reports" / "latest.md").is_file()

    json_files = list((tmp_path / "reports").rglob("scan_*.json"))
    assert len(json_files) == 1
    doc = json.loads(json_files[0].read_text(encoding="utf-8"))
    assert doc["summary"]["findings"] >= 1
    assert doc["summary"]["keyword_hits"] == 0


def test_uncovered_keyword_appears_in_appendix(tmp_path, monkeypatch):
    monkeypatch.setenv("LOGSOP_ROOT", str(tmp_path))
    log_dir = tmp_path / "logs"
    _write_log(log_dir, "app.log", "2026-12-01 10:00:00 write failed: disk quota exceeded\n")

    code = cli.main(["scan", str(log_dir), "--rules-dir", str(ROOT / "rules"), "--format", "json"])

    assert code == 0
    json_file = next((tmp_path / "reports").rglob("scan_*.json"))
    doc = json.loads(json_file.read_text(encoding="utf-8"))
    assert doc["summary"]["keyword_hits"] == 1
    assert doc["keyword_hits"][0]["keyword"] == "disk quota exceeded"


def test_scan_critical_exit_code(tmp_path, monkeypatch):
    monkeypatch.setenv("LOGSOP_ROOT", str(tmp_path))
    log_dir = tmp_path / "logs"
    _write_log(log_dir, "app.log", "2026-12-01 10:00:00 java.lang.OutOfMemoryError: Java heap space\n")

    code = cli.main(["scan", str(log_dir), "--rules-dir", str(ROOT / "rules")])

    assert code == 2


def test_scan_missing_path(tmp_path, monkeypatch):
    monkeypatch.setenv("LOGSOP_ROOT", str(tmp_path))

    code = cli.main(["scan", str(tmp_path / "nope"), "--rules-dir", str(ROOT / "rules")])

    assert code == 2


def test_validate_ok(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOGSOP_ROOT", str(tmp_path))

    code = cli.main(["validate", "--rules-dir", str(ROOT / "rules")])

    assert code == 0
    output = capsys.readouterr().out
    assert "ef106306" in output
    assert "cff9d082" in output


def test_report_rerender(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOGSOP_ROOT", str(tmp_path))
    log_dir = tmp_path / "logs"
    _write_log(log_dir, "app.log", "2026-12-01 10:00:00 connect: Connection refused\n")
    cli.main(["scan", str(log_dir), "--rules-dir", str(ROOT / "rules"), "--format", "json"])
    capsys.readouterr()

    json_file = next((tmp_path / "reports").rglob("scan_*.json"))
    code = cli.main(["report", str(json_file), "--format", "md"])

    assert code == 0
    assert "日志巡检报告" in capsys.readouterr().out

