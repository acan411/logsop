"""报告落盘：命名、同秒去重、latest 副本。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from application.config import AppConfig

from .html import render_html
from .json_report import to_json
from .markdown import render_markdown
from .naming import day_stamp, sanitize_scope, timestamp_stamp

_RENDERERS = {
    "md": render_markdown,
    "html": render_html,
    "json": to_json,
}

_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def normalize_format(fmt: str) -> str:
    value = fmt.strip().lower()
    if value in ("markdown", "md"):
        return "md"
    if value in ("html", "htm"):
        return "html"
    if value == "json":
        return "json"
    raise ValueError(f"不支持的报告格式：{fmt}")


def render_document(doc: dict, fmt: str) -> str:
    return _RENDERERS[normalize_format(fmt)](doc)


def write_reports(doc: dict, config: AppConfig, formats: list[str]) -> list[Path]:
    moment = datetime.strptime(doc["generated_at"], _TIME_FORMAT)
    base = Path(config.reports.dir)
    target = base / day_stamp(moment)
    target.mkdir(parents=True, exist_ok=True)

    scope = sanitize_scope(doc["scope"])
    stamp = timestamp_stamp(moment)

    outputs: list[Path] = []
    markdown_path: Path | None = None
    for fmt in formats:
        ext = normalize_format(fmt)
        content = render_document(doc, ext)
        path = _unique_path(target / f"scan_{stamp}_{scope}.{ext}")
        path.write_text(content, encoding="utf-8")
        outputs.append(path)
        if ext == "md":
            markdown_path = path

    if config.reports.latest_copy and markdown_path is not None:
        latest = base / "latest.md"
        latest.parent.mkdir(parents=True, exist_ok=True)
        latest.write_text(markdown_path.read_text(encoding="utf-8"), encoding="utf-8")

    return outputs


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    counter = 2
    while True:
        candidate = path.with_name(f"{path.stem}_{counter}{path.suffix}")
        if not candidate.exists():
            return candidate
        counter += 1
