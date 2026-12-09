"""本地文件与目录来源，压缩包自动展开。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .archive import expand_archive, is_archive


@dataclass(frozen=True)
class LocalSource:
    path: Path
    name: str

    def read_bytes(self) -> bytes:
        return self.path.read_bytes()


def discover(paths: Iterable[str], *, max_total_bytes: int | None = None) -> list:
    inputs = [Path(item).expanduser() for item in paths]
    missing = [str(item) for item in inputs if not item.exists()]
    if missing:
        raise FileNotFoundError("路径不存在：" + "、".join(missing))

    multi = len(inputs) > 1
    sources: list = []
    for item in inputs:
        if item.is_dir():
            for file in sorted(p for p in item.rglob("*") if p.is_file()):
                sources.extend(_wrap(file, _relative_name(file, item, multi), max_total_bytes))
        else:
            sources.extend(_wrap(item, _relative_name(item, None, multi), max_total_bytes))
    return sources


def _relative_name(file: Path, root: Path | None, multi: bool) -> str:
    if root is not None:
        name = file.relative_to(root).as_posix()
        return f"{root.name}/{name}" if multi else name
    return f"{file.parent.name}/{file.name}" if multi else file.name


def _wrap(file: Path, name: str, max_total_bytes: int | None) -> list:
    if not is_archive(file):
        return [LocalSource(path=file, name=name)]
    return expand_archive(file, max_total_bytes=max_total_bytes)
