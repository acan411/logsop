"""Markdown 报告渲染。"""

from __future__ import annotations

SEVERITY_LABEL = {
    "critical": "严重",
    "high": "高危",
    "medium": "中危",
    "low": "低危",
    "info": "提示",
}

_EVIDENCE_MAX = 2000


def truncate_evidence(text: str) -> str:
    if len(text) <= _EVIDENCE_MAX:
        return text
    return text[:_EVIDENCE_MAX] + "\n...（已截断）"


def _severity_text(severity: str) -> str:
    return SEVERITY_LABEL.get(severity, severity)


def render_markdown(doc: dict) -> str:
    summary = doc["summary"]
    lines: list[str] = []
    lines.append("# logsop 日志巡检报告")
    lines.append("")
    lines.append(f"- 生成时间：{doc['generated_at']}")
    lines.append(f"- 扫描范围：{doc['scope']}")
    lines.append(f"- 工具版本：{doc['tool']['name']} {doc['tool']['version']}")
    lines.append(f"- 脱敏：{'已开启' if doc['masked'] else '未开启'}")
    lines.append("")

    lines.append("## 1. 摘要")
    lines.append("")
    lines.append(f"- 扫描文件：{summary['files']} 个")
    lines.append(f"- 命中问题：{summary['findings']} 条")
    dist = " / ".join(
        f"{_severity_text(severity)} {summary['by_severity'].get(severity, 0)}"
        for severity in ("critical", "high", "medium", "low", "info")
    )
    lines.append(f"- 严重度分布：{dist}")
    lines.append(f"- 未识别高危关键字：{summary['keyword_hits']} 条")
    lines.append(f"- 生效规则：{doc['rules']['effective']} / {doc['rules']['total']}")
    lines.append("")

    lines.append("## 2. 问题列表")
    if not doc["findings"]:
        lines.append("")
        lines.append("未发现问题。")
    for index, finding in enumerate(doc["findings"], start=1):
        lines.append("")
        lines.append(
            f"### 2.{index} [{_severity_text(finding['severity'])}] {finding['title']}"
        )
        lines.append("")
        lines.append(f"- 规则 ID：`{finding['rule_id']}`")
        lines.append(f"- 文件：`{finding['file']}`")
        lines.append(f"- 命中次数：{finding['count']}")
        if finding.get("approximate"):
            lines.append("- 说明：日志无时间戳，阈值判定为近似结果")
        if finding["refs"]:
            lines.append("- 参考：" + "、".join(finding["refs"]))
        lines.append("")
        lines.append("**这是什么问题**")
        lines.append("")
        lines.append(finding["explain"])
        lines.append("")
        lines.append("**处理建议**")
        lines.append("")
        lines.append(finding["action"])
        lines.append("")
        lines.append("**证据**")
        for evidence in finding["evidence"]:
            stamp = f" @ {evidence['timestamp']}" if evidence.get("timestamp") else ""
            lines.append("")
            lines.append(f"- `{evidence['file']}:{evidence['line']}`{stamp}")
            lines.append("")
            lines.append("```text")
            lines.append(truncate_evidence(evidence["text"]))
            lines.append("```")
    lines.append("")

    lines.append("## 3. 未识别高危附录")
    lines.append("")
    if not doc["keyword_hits"]:
        lines.append("未发现未覆盖的高危关键字。")
    else:
        lines.append("以下日志命中了高危关键字，但没有规则覆盖，建议补充规则：")
        lines.append("")
        lines.append("| 文件 | 行号 | 关键字 |")
        lines.append("| --- | --- | --- |")
        for hit in doc["keyword_hits"]:
            lines.append(f"| {hit['file']} | {hit['line']} | {hit['keyword']} |")
    lines.append("")

    lines.append("## 4. 未生效规则")
    lines.append("")
    if not doc["inactive_rules"]:
        lines.append("全部规则均已生效。")
    else:
        lines.append("| 规则 | 名称 | 原因 |")
        lines.append("| --- | --- | --- |")
        for item in doc["inactive_rules"]:
            lines.append(f"| `{item['id']}` | {item.get('title', '')} | {item['reason']} |")
    lines.append("")

    lines.append("## 5. 扫描信息")
    lines.append("")
    lines.append(f"- 开始时间：{doc['scan']['started_at']}")
    lines.append(
        f"- 生效规则：{doc['rules']['effective']} 条（共 {doc['rules']['total']} 条）"
    )
    lines.append("")
    if doc["scan"]["files"]:
        lines.append("| 文件 | 编码 | 记录数 | 近似切分 | 截断行 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for info in doc["scan"]["files"]:
            approximate = "是" if info["approximate"] else "否"
            lines.append(
                f"| {info['name']} | {info['encoding']} | {info['records']} | "
                f"{approximate} | {info['truncated']} |"
            )
    lines.append("")

    return "\n".join(lines)
