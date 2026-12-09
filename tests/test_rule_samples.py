"""规则样例回归：遍历 tests/cases/rules/*/expected.json。"""

import json
from pathlib import Path

import pytest

from adapters.storage.rules_store import load_rule_set
from domain.engine import evaluate_rule
from domain.parser import parse_bytes

ROOT = Path(__file__).resolve().parents[1]
CASES_DIR = ROOT / "tests" / "cases" / "rules"
RULES_DIR = ROOT / "rules"

_RULE_SET = load_rule_set(RULES_DIR, sample_root=CASES_DIR)
_RULES_BY_ID = {rule.id: rule for rule in _RULE_SET.rules}


def _discover_cases():
    cases = []
    for directory in sorted(p for p in CASES_DIR.iterdir() if p.is_dir()):
        expected_path = directory / "expected.json"
        if expected_path.is_file():
            cases.append(expected_path)
    return cases


@pytest.mark.parametrize("expected_path", _discover_cases(), ids=lambda p: p.parent.name)
def test_rule_sample(expected_path: Path):
    expected = json.loads(expected_path.read_text(encoding="utf-8"))
    rule = _RULES_BY_ID.get(expected["rule_id"])
    assert rule is not None, f"规则不存在：{expected['rule_id']}"

    for case in expected["cases"]:
        sample = expected_path.parent / case["file"]
        parsed = parse_bytes(sample.read_bytes(), file=case["file"])
        finding = evaluate_rule(rule, case["file"], parsed.records)

        if case["hits"] == 0:
            assert finding is None
            continue

        assert finding is not None
        assert finding.count == case["hits"]
        assert finding.first_line == case["first_line"]
        needle = case.get("evidence_contains")
        if needle:
            assert any(needle in evidence.text for evidence in finding.evidence)
