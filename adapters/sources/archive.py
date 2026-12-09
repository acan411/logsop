"""压缩包展开：.gz 与 .zip，包内相对路径作为文件名。"""

from __future__ import annotations

import gzip
import zipfile
from pathlib import Path, PurePosixPath

from .base import BytesSource

ARCHIVE_SUFFIXES = (".gz", ".zip")


def is_archive(path: Path) -> bool:
    return path.name.lower().endswith(ARCHIVE_SUFFIXES)


def expand_archive(path: Path, *, max_total_bytes: int | None = None) -> list[BytesSource]:
    lower = path.name.lower()
    if lower.endswith(".gz"):
        data = gzip.decompress(path.read_bytes())
        _check_limit(len(data), max_total_bytes, path.name)
        return [BytesSource(name=path.name[:-3], data=data)]
    if lower.endswith(".zip"):
        return _expand_zip(path, max_total_bytes=max_total_bytes)
    return []


def _expand_zip(path: Path, *, max_total_bytes: int | None) -> list[BytesSource]:
    sources: list[BytesSource] = []
    total = 0
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            if not _safe_member(name) or name.startswith("__MACOSX/"):
                continue
            data = archive.read(info)
            if name.lower().endswith(".gz"):
                data = gzip.decompress(data)
                name = name[:-3]
            total += len(data)
            _check_limit(total, max_total_bytes, path.name)
            sources.append(BytesSource(name=name, data=data))
    return sources


def _safe_member(name: str) -> bool:
    pure = PurePosixPath(name)
    if pure.is_absolute():
        return False
    return ".." not in pure.parts


def _check_limit(size: int, limit: int | None, archive: str) -> None:
    if limit and size > limit:
        raise ValueError(f"压缩包 {archive} 展开后超出大小上限")
