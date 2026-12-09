"""报告命名规则。"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Sequence

_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_GENERIC = {
    "log",
    "logs",
    "out",
    "output",
    "data",
    "tmp",
    "temp",
    "var",
    "opt",
    "home",
    "root",
    "scan",
    "reports",
    "dump",
    "dumps",
}
_MAX_SCOPE = 40


def sanitize_scope(text: str, *, ascii_only: bool = False) -> str:
    value = _ILLEGAL.sub("-", (text or "").strip())
    if ascii_only:
        value = value.encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"-{2,}", "-", value).strip("- .")
    if not value:
        return "scan"
    return value[:_MAX_SCOPE]


def scope_from_paths(paths: Sequence[str]) -> str:
    if not paths:
        return "manual"
    if len(paths) > 1:
        return "multi"
    path = Path(paths[0])
    if path.is_dir():
        name = path.name
        if name.lower() in _GENERIC:
            parent = path.parent.name
            if parent:
                name = f"{parent}-{name}"
        return name
    return path.stem


def timestamp_stamp(moment: datetime) -> str:
    return moment.strftime("%Y%m%d_%H%M%S")


def day_stamp(moment: datetime) -> str:
    return moment.strftime("%Y%m%d")
