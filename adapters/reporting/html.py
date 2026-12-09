"""HTML 报告渲染，模板缺失时使用内置兜底模板。"""

from __future__ import annotations

from html import escape
from pathlib import Path

from .markdown import SEVERITY_LABEL, truncate_evidence

_FALLBACK_TEMPLATE = (
    "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
    "<title>{{TITLE}}</title></head><body>{{BODY}}</body></html>"
)


def _template_path() -> Path:
    return Path(__file__).resolve().parents[2] / "templates" / "report.html"


def render_html(doc: dict) -> str:
    template = _read_template()
    return template.replace("{{TITLE}}", escape(_title(doc))).replace("{{BODY}}", _body(doc))


def _read_template() -> str:
    path = _template_path()
    if path.is_file():
        return path.read_text(encoding="utf-8")
    return _FALLBACK_TEMPLATE


def _title(doc: dict) -> str:
    return f"logsop 日志巡检报告 · {doc['scope']}"


def _body(doc: dict) -> str:
    summary = doc["summary"]
    parts: list[str] = [f"<h1>{escape(_title(doc))}</h1>"]
    parts.append(
        '<div class="meta">'
        f"<span>生成时间：{escape(doc['generated_at'])}</span>"
        f"<span>工具版本：{escape(doc['tool']['name'] + ' ' + doc['tool']['version'])}</span>"
        f"<span>脱敏：{'已开启' if doc['masked'] else '未开启'}</span>"
        "</div>"
    )

    parts.append("<h2>1. 摘要</h2><ul>")
    parts.append(f"<li>扫描文件：{summary['files']} 个</li>")
    parts.append(f"<li>命中问题：{summary['findings']} 条</li>")
    dist = " / ".join(
        f"{SEVERITY_LABEL.get(severity, severity)} {summary['by_severity'].get(severity, 0)}"
        for severity in ("critical", "high", "medium", "low", "info")
    )
    parts.append(f"<li>严重度分布：{escape(dist)}</li>")
    parts.append(f"<li>未识别高危关键字：{summary['keyword_hits']} 条</li>")
    parts.append(f"<li>生效规则：{doc['rules']['effective']} / {doc['rules']['total']}</li>")
    parts.append("</ul>")

    parts.append("<h2>2. 问题列表</h2>")
    if not doc["findings"]:
        parts.append('<p class="empty">未发现问题。</p>')
    for index, finding in enumerate(doc["findings"], start=1):
        severity = finding["severity"]
        parts.append('<div class="card">')
        parts.append(
            f'<h3><span class="tag {escape(severity)}">'
            f"{escape(SEVERITY_LABEL.get(severity, severity))}</span>"
            f"{index}. {escape(finding['title'])}</h3>"
        )
        parts.append(
            "<ul>"
            f"<li><span class=\"label\">规则 ID：</span><code>{escape(finding['rule_id'])}</code></li>"
            f"<li><span class=\"label\">文件：</span><code>{escape(finding['file'])}</code></li>"
            f"<li><span class=\"label\">命中次数：</span>{finding['count']}</li>"
        )
        if finding.get("approximate"):
            parts.append("<li>日志无时间戳，阈值判定为近似结果</li>")
        parts.append("</ul>")
        parts.append(
            f'<p class="field"><span class="label">这是什么问题：</span><br>'
            f"{escape(finding['explain'])}</p>"
        )
        parts.append(
            f'<p class="field"><span class="label">处理建议：</span><br>'
            f"{escape(finding['action'])}</p>"
        )
        if finding["refs"]:
            refs = "、".join(escape(item) for item in finding["refs"])
            parts.append(f'<p><span class="label">参考：</span>{refs}</p>')
        parts.append('<p class="label">证据：</p>')
        for evidence in finding["evidence"]:
            stamp = f" @ {evidence['timestamp']}" if evidence.get("timestamp") else ""
            parts.append(
                f"<p><code>{escape(evidence['file'])}:{evidence['line']}</code>"
                f"{escape(stamp)}</p>"
            )
            parts.append(f"<pre><code>{escape(truncate_evidence(evidence['text']))}</code></pre>")
        parts.append("</div>")

    parts.append("<h2>3. 未识别高危附录</h2>")
    if not doc["keyword_hits"]:
        parts.append('<p class="empty">未发现未覆盖的高危关键字。</p>')
    else:
        parts.append("<p>以下日志命中了高危关键字，但没有规则覆盖，建议补充规则：</p>")
        parts.append("<table><thead><tr><th>文件</th><th>行号</th><th>关键字</th></tr></thead><tbody>")
        for hit in doc["keyword_hits"]:
            parts.append(
                f"<tr><td>{escape(hit['file'])}</td><td>{hit['line']}</td>"
                f"<td>{escape(hit['keyword'])}</td></tr>"
            )
        parts.append("</tbody></table>")

    parts.append("<h2>4. 未生效规则</h2>")
    if not doc["inactive_rules"]:
        parts.append('<p class="empty">全部规则均已生效。</p>')
    else:
        parts.append("<table><thead><tr><th>规则</th><th>名称</th><th>原因</th></tr></thead><tbody>")
        for item in doc["inactive_rules"]:
            parts.append(
                f"<tr><td><code>{escape(item['id'])}</code></td>"
                f"<td>{escape(item.get('title', ''))}</td>"
                f"<td>{escape(item['reason'])}</td></tr>"
            )
        parts.append("</tbody></table>")

    parts.append("<h2>5. 扫描信息</h2><ul>")
    parts.append(f"<li>开始时间：{escape(doc['scan']['started_at'])}</li>")
    parts.append(
        f"<li>生效规则：{doc['rules']['effective']} 条（共 {doc['rules']['total']} 条）</li>"
    )
    parts.append("</ul>")
    if doc["scan"]["files"]:
        parts.append(
            "<table><thead><tr><th>文件</th><th>编码</th><th>记录数</th>"
            "<th>近似切分</th><th>截断行</th></tr></thead><tbody>"
        )
        for info in doc["scan"]["files"]:
            parts.append(
                f"<tr><td>{escape(info['name'])}</td><td>{escape(info['encoding'])}</td>"
                f"<td>{info['records']}</td><td>{'是' if info['approximate'] else '否'}</td>"
                f"<td>{info['truncated']}</td></tr>"
            )
        parts.append("</tbody></table>")

    return "\n".join(parts)
