"""把扫描结果序列化为结构化文档，JSON 报告与 md/html 渲染都基于它。"""

from __future__ import annotations

import json

from bin.version import __version__
from domain.models import SEVERITY_ORDER, ScanResult

from .masking import mask_text


def result_to_dict(result: ScanResult) -> dict:
    findings = []
    for finding in result.findings:
        findings.append(
            {
                "rule_id": finding.rule.id,
                "title": finding.rule.title,
                "severity": finding.rule.severity.value,
                "tags": list(finding.rule.tags),
                "file": finding.file,
                "count": finding.count,
                "first_line": finding.first_line,
                "approximate": finding.approximate,
                "explain": finding.rule.explain,
                "action": finding.rule.action,
                "refs": list(finding.rule.refs),
                "evidence": [
                    {
                        "file": evidence.file,
                        "line": evidence.line,
                        "timestamp": evidence.timestamp.strftime("%Y-%m-%d %H:%M:%S")
                        if evidence.timestamp
                        else None,
                        "text": mask_text(evidence.text) if result.masked else evidence.text,
                    }
                    for evidence in finding.evidence
                ],
            }
        )

    by_severity = {severity: 0 for severity in SEVERITY_ORDER}
    for finding in findings:
        by_severity[finding["severity"]] += 1

    keyword_hits = [
        {
            "file": hit.file,
            "line": hit.line,
            "keyword": hit.keyword,
            "text": mask_text(hit.text) if result.masked else hit.text,
        }
        for hit in result.keyword_hits
    ]

    titles = {rule.id: rule.title for rule in result.rule_set.rules}
    inactive = [
        {"id": rule_id, "title": titles.get(rule_id, ""), "reason": reason}
        for rule_id, reason in result.rule_set.inactive()
    ]

    generated_at = result.scanned_at.strftime("%Y-%m-%d %H:%M:%S")

    return {
        "tool": {"name": "logsop", "version": __version__},
        "generated_at": generated_at,
        "scope": result.scope,
        "masked": result.masked,
        "summary": {
            "files": len(result.files),
            "findings": len(findings),
            "by_severity": by_severity,
            "keyword_hits": len(keyword_hits),
        },
        "findings": findings,
        "keyword_hits": keyword_hits,
        "inactive_rules": inactive,
        "rules": {
            "files": list(result.rule_set.files),
            "total": len(result.rule_set.rules),
            "effective": len(result.rule_set.effective()),
        },
        "scan": {
            "started_at": generated_at,
            "files": [
                {
                    "name": info.name,
                    "encoding": info.encoding,
                    "approximate": info.approximate,
                    "records": info.records,
                    "truncated": info.truncated,
                }
                for info in result.files
            ],
        },
    }


def to_json(doc: dict) -> str:
    return json.dumps(doc, ensure_ascii=False, indent=2)
