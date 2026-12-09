"""匹配引擎：记录级匹配、窗口阈值、证据提取与聚合。"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Sequence

from .models import Evidence, Finding, LogRecord, MatchSpec, Rule, parse_duration

_EVIDENCE_LIMIT = 3


@lru_cache(maxsize=4096)
def _compile(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


def _record_matches(spec: MatchSpec, text: str) -> bool:
    if spec.all:
        return all(_compile(p).search(text) for p in spec.all)
    if spec.any:
        return any(_compile(p).search(text) for p in spec.any)
    return False


def _threshold_met(spec: MatchSpec, matched: list[tuple[int, LogRecord]]) -> tuple[bool, bool]:
    need = spec.threshold
    timestamps = [record.timestamp for _, record in matched]
    if all(ts is not None for ts in timestamps):
        window = parse_duration(spec.within)
        left = 0
        for right in range(len(timestamps)):
            while timestamps[right] - timestamps[left] > window:
                left += 1
            if right - left + 1 >= need:
                return True, False
        return False, False
    # 无时间戳：退化为整文件计数，并要求报告标注「近似」
    return len(matched) >= need, True


def _pick_positions(matched: list[tuple[int, LogRecord]]) -> list[int]:
    if len(matched) <= _EVIDENCE_LIMIT:
        return [index for index, _ in matched]
    step = (len(matched) - 1) / (_EVIDENCE_LIMIT - 1)
    picked = {int(round(i * step)) for i in range(_EVIDENCE_LIMIT)}
    return [matched[i][0] for i in sorted(picked)]


def evaluate_rule(rule: Rule, file: str, records: Sequence[LogRecord]) -> Finding | None:
    matched = [(index, record) for index, record in enumerate(records) if _record_matches(rule.match, record.text)]
    if not matched:
        return None

    approximate = False
    if rule.match.has_threshold:
        met, approximate = _threshold_met(rule.match, matched)
        if not met:
            return None

    context = max(0, rule.match.context)
    evidence: list[Evidence] = []
    for position in _pick_positions(matched):
        low = max(0, position - context)
        high = min(len(records) - 1, position + context)
        text = "\n".join(record.text for record in records[low : high + 1])
        record = records[position]
        evidence.append(
            Evidence(
                file=file,
                line=record.start_line,
                timestamp=record.timestamp,
                text=text,
            )
        )

    return Finding(
        rule=rule,
        file=file,
        count=len(matched),
        first_line=matched[0][1].start_line,
        evidence=evidence,
        approximate=approximate,
        matched_lines=tuple(record.start_line for _, record in matched),
    )


def evaluate_rules(
    rules: Sequence[Rule],
    file: str,
    records: Sequence[LogRecord],
) -> list[Finding]:
    findings = []
    for rule in rules:
        finding = evaluate_rule(rule, file, records)
        if finding is not None:
            findings.append(finding)
    return findings
