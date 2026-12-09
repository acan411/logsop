"""领域模型：纯数据与枚举，不依赖任何外部库。"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum


class Severity(str, Enum):
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        return _SEVERITY_RANK[self]


_SEVERITY_RANK = {
    Severity.INFO: 0,
    Severity.LOW: 1,
    Severity.MEDIUM: 2,
    Severity.HIGH: 3,
    Severity.CRITICAL: 4,
}

SEVERITY_ORDER = tuple(s.value for s in Severity)


_DURATION_RE = re.compile(r"^(\d+)([smhd])$")
_DURATION_UNIT = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def parse_duration(text: str) -> timedelta:
    """把 5m / 30s / 1h 这类窗口表达式转成 timedelta。"""
    match = _DURATION_RE.match(text.strip())
    if not match:
        raise ValueError(f"无法识别的窗口表达式：{text!r}")
    return timedelta(seconds=int(match.group(1)) * _DURATION_UNIT[match.group(2)])


@dataclass(frozen=True)
class MatchSpec:
    """规则匹配条件。any 与 all 二选一，within/threshold 成对出现。"""

    any: tuple[str, ...] = ()
    all: tuple[str, ...] = ()
    within: str = ""
    threshold: int = 0
    context: int = 0

    @property
    def has_threshold(self) -> bool:
        return bool(self.within) and self.threshold > 0


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    severity: Severity
    tags: tuple[str, ...]
    match: MatchSpec
    explain: str
    action: str
    refs: tuple[str, ...] = ()
    enabled: bool = True
    source: str = ""


@dataclass(frozen=True)
class RuleProblem:
    """规则校验或文件级问题。"""

    level: str
    rule_id: str
    field: str
    message: str


@dataclass
class RuleSet:
    rules: list[Rule] = field(default_factory=list)
    problems: list[RuleProblem] = field(default_factory=list)
    skip_reasons: dict[str, str] = field(default_factory=dict)
    files: list[str] = field(default_factory=list)

    def effective(self) -> list[Rule]:
        result = []
        for rule in self.rules:
            if not rule.enabled:
                continue
            if rule.id in self.skip_reasons:
                continue
            result.append(rule)
        return result

    def inactive(self) -> list[tuple[str, str]]:
        result = []
        for rule in self.rules:
            if not rule.enabled:
                result.append((rule.id, "enabled=false"))
            elif rule.id in self.skip_reasons:
                result.append((rule.id, self.skip_reasons[rule.id]))
        return result

    def filtered(self, patterns: tuple[str, ...] | list[str]) -> "RuleSet":
        if not patterns:
            return self
        kept = [
            rule
            for rule in self.rules
            if any(fnmatch.fnmatchcase(rule.id, pattern) for pattern in patterns)
        ]
        kept_ids = {rule.id for rule in kept}
        return RuleSet(
            rules=kept,
            problems=self.problems,
            skip_reasons={k: v for k, v in self.skip_reasons.items() if k in kept_ids},
            files=self.files,
        )


@dataclass(frozen=True)
class LogRecord:
    """一条日志记录，可包含堆栈续行。"""

    file: str
    start_line: int
    end_line: int
    timestamp: datetime | None
    lines: tuple[str, ...]

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


@dataclass(frozen=True)
class ParsedLog:
    records: tuple[LogRecord, ...]
    encoding: str
    approximate: bool
    truncated_lines: int
    total_lines: int


@dataclass(frozen=True)
class Evidence:
    file: str
    line: int
    timestamp: datetime | None
    text: str


@dataclass
class Finding:
    rule: Rule
    file: str
    count: int
    first_line: int
    evidence: list[Evidence]
    approximate: bool = False
    matched_lines: tuple[int, ...] = ()


@dataclass(frozen=True)
class KeywordHit:
    file: str
    line: int
    keyword: str
    text: str


@dataclass(frozen=True)
class FileInfo:
    name: str
    encoding: str
    approximate: bool
    records: int
    truncated: int


@dataclass
class ScanResult:
    scope: str
    findings: list[Finding]
    rule_set: RuleSet
    files: list[FileInfo]
    keyword_hits: list[KeywordHit]
    scanned_at: datetime
    masked: bool
