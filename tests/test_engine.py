from domain.engine import evaluate_rule
from domain.parser import parse_text
from domain.rules import validate_rule_dict

BASE = {
    "id": "app.demo.test",
    "title": "测试规则",
    "severity": "high",
    "explain": "说明",
    "action": "建议",
}


def _rule(match: dict):
    rule, problems = validate_rule_dict({**BASE, "match": match})
    assert rule is not None, problems
    return rule


def _finding(match, text):
    return evaluate_rule(_rule(match), "demo.log", parse_text(text).records)


def test_any_match():
    finding = _finding({"any": ["OutOfMemory"]}, "2026-12-01 10:00:00 java.lang.OutOfMemoryError\n")

    assert finding is not None
    assert finding.count == 1
    assert finding.first_line == 1


def test_all_requires_every_pattern():
    assert _finding({"all": ["alpha", "beta"]}, "2026-12-01 10:00:00 alpha only\n") is None

    finding = _finding({"all": ["alpha", "beta"]}, "2026-12-01 10:00:00 alpha and beta\n")
    assert finding is not None


def test_threshold_hit():
    text = """\
2026-12-01 10:00:00 Read timed out
2026-12-01 10:00:20 Read timed out
2026-12-01 10:00:50 Read timed out
"""
    finding = _finding({"any": ["Read timed out"], "within": "1m", "threshold": 3}, text)

    assert finding is not None
    assert finding.count == 3
    assert finding.approximate is False


def test_threshold_not_met():
    text = """\
2026-12-01 10:00:00 Read timed out
2026-12-01 10:00:20 Read timed out
"""
    assert _finding({"any": ["Read timed out"], "within": "1m", "threshold": 3}, text) is None


def test_threshold_window_is_sliding():
    text = """\
2026-12-01 10:00:00 Read timed out
2026-12-01 10:00:30 Read timed out
2026-12-01 10:02:00 Read timed out
"""
    # 首尾相差 2 分钟，任何 1 分钟窗口内都不足 3 次
    assert _finding({"any": ["Read timed out"], "within": "1m", "threshold": 3}, text) is None


def test_threshold_without_timestamp_is_approximate():
    text = """\
timeout
timeout
timeout
"""
    finding = _finding({"any": ["timeout"], "within": "1m", "threshold": 3}, text)

    assert finding is not None
    assert finding.approximate is True


def test_context_expands_evidence():
    text = """\
2026-12-01 10:00:00 before
2026-12-01 10:00:01 target error
2026-12-01 10:00:02 after
"""
    finding = _finding({"any": ["target error"], "context": 1}, text)

    assert finding is not None
    evidence = finding.evidence[0]
    assert "before" in evidence.text
    assert "after" in evidence.text


def test_same_rule_one_finding_with_count():
    text = """\
2026-12-01 10:00:00 boom
2026-12-01 10:00:01 boom
2026-12-01 10:00:02 boom
"""
    finding = _finding({"any": ["boom"]}, text)

    assert finding is not None
    assert finding.count == 3
    assert 1 <= len(finding.evidence) <= 3
