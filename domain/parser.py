"""日志解码与记录切分。"""

from __future__ import annotations

import re
from datetime import datetime

from .models import LogRecord, ParsedLog

DEFAULT_TIMESTAMP_REGEX = (
    r"^(?P<ts>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d{1,6})?)"
)

_TS_FORMATS = (
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%dT%H:%M:%S",
)


def decode_bytes(data: bytes) -> tuple[str, str]:
    """UTF-8（含 BOM）优先，失败回退 GBK，再失败按替换字符处理。"""
    try:
        return data.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("gbk"), "gbk"
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace"), "utf-8(replace)"


def parse_timestamp(raw: str) -> datetime | None:
    text = raw.strip().replace(",", ".")
    for fmt in _TS_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def parse_bytes(
    data: bytes,
    *,
    file: str = "<memory>",
    timestamp_regex: str = "",
    max_line_chars: int = 4096,
) -> ParsedLog:
    text, encoding = decode_bytes(data)
    parsed = parse_text(
        text,
        file=file,
        timestamp_regex=timestamp_regex,
        max_line_chars=max_line_chars,
    )
    return ParsedLog(
        records=parsed.records,
        encoding=encoding,
        approximate=parsed.approximate,
        truncated_lines=parsed.truncated_lines,
        total_lines=parsed.total_lines,
    )


def parse_text(
    text: str,
    *,
    file: str = "<memory>",
    timestamp_regex: str = "",
    max_line_chars: int = 4096,
) -> ParsedLog:
    pattern = re.compile(timestamp_regex or DEFAULT_TIMESTAMP_REGEX)
    raw_lines = text.splitlines()
    truncated = 0

    lines: list[str] = []
    for line in raw_lines:
        if len(line) > max_line_chars:
            line = line[:max_line_chars]
            truncated += 1
        lines.append(line)

    has_timestamp = any(pattern.match(line) for line in lines)

    records: list[LogRecord] = []
    current: list[str] = []
    current_start = 0
    current_ts: datetime | None = None

    def flush(end_line: int) -> None:
        nonlocal current, current_start, current_ts
        if current:
            records.append(
                LogRecord(
                    file=file,
                    start_line=current_start,
                    end_line=end_line,
                    timestamp=current_ts,
                    lines=tuple(current),
                )
            )
        current = []

    for index, line in enumerate(lines, start=1):
        if has_timestamp:
            match = pattern.match(line)
            if match:
                flush(index - 1)
                current_start = index
                current_ts = parse_timestamp(match.group("ts"))
                current = [line]
            elif not current:
                current_start = index
                current_ts = None
                current = [line]
            else:
                current.append(line)
        else:
            # 无时间戳：行首非空白视为新记录，缩进行视为续行
            is_new = bool(line) and not line[0].isspace()
            if is_new or not current:
                flush(index - 1)
                current_start = index
                current_ts = None
                current = [line]
            else:
                current.append(line)

    flush(len(lines))

    return ParsedLog(
        records=tuple(records),
        encoding="utf-8",
        approximate=not has_timestamp,
        truncated_lines=truncated,
        total_lines=len(lines),
    )
