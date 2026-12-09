"""保留策略：清理过期报告目录与上传文件。"""

from __future__ import annotations

import shutil
from datetime import datetime, timedelta
from pathlib import Path

from application.config import AppConfig


def purge_expired(config: AppConfig) -> None:
    _purge_reports(Path(config.reports.dir), config.reports.keep_days)
    _purge_files(Path(config.upload.dir), config.upload.keep_days)


def _purge_reports(root: Path, keep_days: int) -> None:
    if keep_days <= 0 or not root.is_dir():
        return
    cutoff = (datetime.now() - timedelta(days=keep_days)).strftime("%Y%m%d")
    for child in root.iterdir():
        if not child.is_dir() or not child.name.isdigit() or len(child.name) != 8:
            continue
        if child.name < cutoff:
            shutil.rmtree(child, ignore_errors=True)


def _purge_files(root: Path, keep_days: int) -> None:
    if keep_days <= 0 or not root.is_dir():
        return
    cutoff = datetime.now() - timedelta(days=keep_days)
    for child in root.rglob("*"):
        if not child.is_file():
            continue
        try:
            modified = datetime.fromtimestamp(child.stat().st_mtime)
        except OSError:
            continue
        if modified < cutoff:
            try:
                child.unlink()
            except OSError:
                pass
