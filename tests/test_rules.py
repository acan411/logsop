import textwrap

from domain.models import Severity
from domain.rules import validate_rule_dict
from adapters.storage.rules_store import load_rule_set

VALID = {
    "id": "db.mysql.deadlock",
    "title": "死锁",
    "severity": "high",
    "match": {"any": ["Deadlock found"]},
    "explain": "事务互相等待",
    "action": "统一加锁顺序",
}


def test_valid_rule():
    rule, problems = validate_rule_dict(VALID)
    assert rule is not None
    assert rule.severity is Severity.HIGH
    assert [p for p in problems if p.level == "error"] == []


def test_invalid_severity():
    rule, problems = validate_rule_dict({**VALID, "severity": "爆炸"})
    assert rule is None
    assert any(p.field == "severity" and p.level == "error" for p in problems)


def test_bad_regex():
    rule, problems = validate_rule_dict({**VALID, "match": {"any": ["(unclosed"]}})
    assert rule is None
    assert any("正则无法编译" in p.message for p in problems)


def test_any_and_all_conflict():
    rule, problems = validate_rule_dict(
        {**VALID, "match": {"any": ["a"], "all": ["b"]}}
    )
    assert rule is None
    assert any("二选一" in p.message for p in problems)


def test_within_without_threshold():
    rule, problems = validate_rule_dict({**VALID, "match": {"any": ["a"], "within": "5m"}})
    assert rule is None
    assert any(p.field == "match.threshold" for p in problems)


def test_bad_duration():
    rule, problems = validate_rule_dict(
        {**VALID, "match": {"any": ["a"], "within": "5x", "threshold": 3}}
    )
    assert rule is None
    assert any(p.field == "match.within" for p in problems)


def _write(path, body):
    path.write_text(textwrap.dedent(body), encoding="utf-8")


def test_duplicate_id_keeps_first(tmp_path):
    _write(
        tmp_path / "a.yaml",
        """
        schema_version: 1
        meta: {name: a}
        rules:
          - id: net.tcp.refused
            title: 第一次
            severity: high
            match: {any: ["Connection refused"]}
            explain: x
            action: y
        """,
    )
    _write(
        tmp_path / "b.yaml",
        """
        schema_version: 1
        meta: {name: b}
        rules:
          - id: net.tcp.refused
            title: 第二次
            severity: low
            match: {any: ["Connection refused"]}
            explain: x
            action: y
        """,
    )

    rule_set = load_rule_set(tmp_path)

    assert len(rule_set.rules) == 1
    assert rule_set.rules[0].title == "第一次"
    assert any("重复的规则 id" in p.message for p in rule_set.problems)


def test_schema_version_rejected(tmp_path):
    _write(
        tmp_path / "c.yaml",
        """
        schema_version: 2
        meta: {name: c}
        rules:
          - id: net.tcp.refused
            title: x
            severity: high
            match: {any: ["a"]}
            explain: x
            action: y
        """,
    )

    rule_set = load_rule_set(tmp_path)

    assert rule_set.rules == []
    assert any("schema_version" in p.field for p in rule_set.problems)


def test_legacy_status_field_ignored(tmp_path):
    _write(
        tmp_path / "d.yaml",
        """
        schema_version: 1
        meta: {name: d}
        rules:
          - id: app.demo.draft
            title: 草稿
            severity: low
            match: {any: ["deprecated"]}
            explain: x
            action: y
            status: draft
        """,
    )

    rule_set = load_rule_set(tmp_path)

    assert len(rule_set.effective()) == 1
    assert rule_set.inactive() == []
