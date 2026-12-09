import json
from datetime import datetime

from adapters.reporting.html import render_html
from adapters.reporting.json_report import result_to_dict, to_json
from adapters.reporting.markdown import render_markdown
from adapters.reporting.naming import sanitize_scope, scope_from_paths
from adapters.reporting.report_store import write_reports
from adapters.storage.config_store import build_config
from domain.models import (
    Evidence,
    FileInfo,
    Finding,
    RuleSet,
    ScanResult,
    Severity,
)
from domain.rules import validate_rule_dict


def _sample_result() -> ScanResult:
    rule, _ = validate_rule_dict(
        {
            "id": "net.tcp.connection_refused",
            "title": "上游连接被拒绝",
            "severity": "high",
            "match": {"any": ["Connection refused"]},
            "explain": "目标服务未启动",
            "action": "确认服务进程",
        }
    )
    finding = Finding(
        rule=rule,
        file="app.log",
        count=2,
        first_line=3,
        evidence=[
            Evidence(
                file="app.log",
                line=3,
                timestamp=datetime(2026, 12, 1, 10, 0, 0),
                text="2026-12-01 10:00:00 connect: Connection refused",
            )
        ],
    )
    return ScanResult(
        scope="demo",
        findings=[finding],
        rule_set=RuleSet(rules=[rule], files=["network.yaml"]),
        files=[FileInfo(name="app.log", encoding="utf-8", approximate=False, records=5, truncated=0)],
        keyword_hits=[],
        scanned_at=datetime(2026, 12, 7, 15, 30, 0),
        masked=False,
    )


def test_markdown_has_five_sections():
    doc = result_to_dict(_sample_result())
    text = render_markdown(doc)

    for heading in ("## 1. 摘要", "## 2. 问题列表", "## 3. 未识别高危附录", "## 4. 未生效规则", "## 5. 扫描信息"):
        assert heading in text
    assert "上游连接被拒绝" in text
    assert "Connection refused" in text
    assert "生效规则：1 条" in text


def test_json_round_trip():
    doc = result_to_dict(_sample_result())
    loaded = json.loads(to_json(doc))

    assert loaded["summary"]["findings"] == 1
    assert loaded["findings"][0]["rule_id"] == "net.tcp.connection_refused"
    assert loaded["findings"][0]["severity"] == Severity.HIGH.value


def test_html_renders():
    text = render_html(result_to_dict(_sample_result()))

    assert "<h1>" in text
    assert "## 1." not in text
    assert "上游连接被拒绝" in text


def test_scope_sanitize():
    assert sanitize_scope("a/b:c*d") == "a-b-c-d"
    assert sanitize_scope("中文目录", ascii_only=True) == "scan"
    assert sanitize_scope("") == "scan"


def test_scope_from_paths(tmp_path):
    generic = tmp_path / "app" / "logs"
    generic.mkdir(parents=True)
    assert scope_from_paths([str(generic)]) == "app-logs"

    named = tmp_path / "order-service"
    named.mkdir()
    assert scope_from_paths([str(named)]) == "order-service"

    assert scope_from_paths([str(named), str(generic)]) == "multi"


def test_write_reports_and_latest(tmp_path):
    config = build_config(tmp_path, {})
    doc = result_to_dict(_sample_result())

    outputs = write_reports(doc, config, ["md", "json"])

    assert len(outputs) == 2
    for path in outputs:
        assert path.is_file()
        assert path.parent.name == "20261207"
        assert path.name.startswith("scan_20261207_153000_demo.")
    assert (tmp_path / "reports" / "latest.md").is_file()


def test_same_second_gets_suffix(tmp_path):
    config = build_config(tmp_path, {})
    doc = result_to_dict(_sample_result())

    first = write_reports(doc, config, ["md"])
    second = write_reports(doc, config, ["md"])

    assert first[0].name != second[0].name
    assert second[0].stem.endswith("_2")
