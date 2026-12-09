"""扫描用例：编排解析、匹配与关键字兜底，产出 ScanResult。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Iterable, Protocol, Sequence

from domain.engine import evaluate_rules
from domain.models import FileInfo, KeywordHit, RuleSet, ScanResult, Severity
from domain.parser import parse_bytes

from .config import AppConfig


class Source(Protocol):
    """日志来源的最小契约，由 adapters 实现。"""

    @property
    def name(self) -> str: ...

    def read_bytes(self) -> bytes: ...


@dataclass
class ScanUseCase:
    rule_set: RuleSet
    config: AppConfig
    mask: bool = False

    def run(
        self,
        sources: Iterable[Source],
        scope: str,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> ScanResult:
        scan_config = self.config.scan
        effective_rules = self.rule_set.effective()
        findings = []
        files: list[FileInfo] = []
        keyword_hits: list[KeywordHit] = []
        covered: set[tuple[str, int]] = set()

        source_list = list(sources)
        total = len(source_list)
        for index, source in enumerate(source_list, start=1):
            parsed = parse_bytes(
                source.read_bytes(),
                file=source.name,
                timestamp_regex=scan_config.timestamp_regex,
                max_line_chars=scan_config.max_line_chars,
            )
            file_findings = evaluate_rules(effective_rules, source.name, parsed.records)
            findings.extend(file_findings)
            for finding in file_findings:
                for line in finding.matched_lines:
                    covered.add((finding.file, line))

            files.append(
                FileInfo(
                    name=source.name,
                    encoding=parsed.encoding,
                    approximate=parsed.approximate,
                    records=len(parsed.records),
                    truncated=parsed.truncated_lines,
                )
            )

            keyword_hits.extend(
                _keyword_hits(source.name, parsed.records, scan_config.keyword_watch, covered)
            )
            if progress is not None:
                progress(index, total, source.name)

        findings.sort(key=lambda f: (-f.rule.severity.rank, f.rule.id, f.file))

        return ScanResult(
            scope=scope,
            findings=findings,
            rule_set=self.rule_set,
            files=files,
            keyword_hits=keyword_hits[:_KEYWORD_LIMIT],
            scanned_at=datetime.now(),
            masked=self.mask,
        )


_KEYWORD_LIMIT = 100


def _keyword_hits(
    file: str,
    records: Sequence,
    keywords: Sequence[str],
    covered: set[tuple[str, int]],
) -> list[KeywordHit]:
    if not keywords:
        return []
    lowered = [keyword.lower() for keyword in keywords]
    hits: list[KeywordHit] = []
    for record in records:
        if (file, record.start_line) in covered:
            continue
        text = record.text
        haystack = text.lower()
        for keyword, needle in zip(keywords, lowered):
            if needle in haystack:
                hits.append(
                    KeywordHit(
                        file=file,
                        line=record.start_line,
                        keyword=keyword,
                        text=text,
                    )
                )
                break
    return hits


def highest_severity(findings) -> Severity | None:
    if not findings:
        return None
    return max((finding.rule.severity for finding in findings), key=lambda s: s.rank)
