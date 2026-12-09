"""配置读取：缺失时生成默认配置。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import yaml

from application.config import (
    DEFAULT_KEYWORD_WATCH,
    AppConfig,
    LogConfig,
    ReportsConfig,
    RulesConfig,
    ScanConfig,
    UploadConfig,
    WebConfig,
)

DEFAULT_CONFIG_YAML = """\
# logsop 配置文件（首次启动自动生成，可直接编辑）
rules:
  dir: rules
  include: []

reports:
  dir: reports
  keep_days: 30
  latest_copy: true

scan:
  default_encoding: auto
  max_line_chars: 4096
  timestamp_regex: ""
  log_dir: ""
  log_dirs: []
  max_files: 500
  max_total_gb: 2
  keyword_watch:
    - OutOfMemory
    - No space left on device
    - Connection refused
    - Connection timed out
    - Read timed out
    - Segmentation fault
    - core dumped
    - panic:
    - disk quota exceeded

upload:
  dir: uploads
  max_file_mb: 500
  max_total_gb: 2
  keep_days: 7

web:
  host: 127.0.0.1
  port: 0

log:
  level: INFO
  max_bytes: 1000000
  backups: 3
"""


def default_root() -> Path:
    env = os.environ.get("LOGSOP_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    # adapters/storage/config_store.py -> 项目根
    return Path(__file__).resolve().parents[2]


def config_file(root: Path) -> Path:
    return Path(root) / "config" / "logsop.config.yaml"


def local_config_file(root: Path) -> Path:
    """本机个人配置：不入库，字段覆盖 config_file 中的同名项。"""
    return Path(root) / "config" / "local.config.yaml"


LOCAL_CONFIG_HEADER = """\
# 本地个人配置（不纳入版本管理）
# 仅保存本机自定义项，字段覆盖 config/logsop.config.yaml 中的同名项
"""


def load_config(root: Path | None = None, *, create: bool = True) -> AppConfig:
    root_path = Path(root).resolve() if root else default_root()
    path = config_file(root_path)

    raw: dict = {}
    if path.exists():
        raw = _read_yaml_dict(path)
    elif create:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DEFAULT_CONFIG_YAML, encoding="utf-8")
        raw = yaml.safe_load(DEFAULT_CONFIG_YAML) or {}

    local = local_config_file(root_path)
    if local.exists():
        raw = _deep_merge(raw, _read_yaml_dict(local))

    return build_config(root_path, raw)


def update_settings(
    root: Path,
    *,
    log_dir: str | None = None,
    log_dirs: list[str] | None = None,
    keep_days: int | None = None,
) -> AppConfig:
    """读写本机个人配置 local.config.yaml，不修改入库的 logsop.config.yaml。"""
    from ruamel.yaml import YAML

    root_path = Path(root).resolve()
    path = local_config_file(root_path)
    handle_yaml = YAML()
    handle_yaml.preserve_quotes = True

    data: dict = {}
    if path.exists():
        with path.open("r", encoding="utf-8") as handle:
            loaded = handle_yaml.load(handle)
        if isinstance(loaded, dict):
            data = loaded
    if not isinstance(data, dict):
        data = {}

    if log_dirs is not None or log_dir is not None:
        scan = data.get("scan")
        if not isinstance(scan, dict):
            scan = {}
            data["scan"] = scan
        if log_dirs is not None:
            scan["log_dirs"] = [
                str(Path(item).expanduser().resolve()) for item in log_dirs
            ]
        if log_dir is not None:
            scan["log_dir"] = log_dir
            if log_dir:
                normalized = str(Path(log_dir).expanduser().resolve())
                existing = scan.get("log_dirs")
                if not isinstance(existing, list):
                    existing = []
                existing = [
                    str(Path(item).expanduser().resolve())
                    for item in existing
                    if str(item or "").strip()
                ]
                if normalized not in existing:
                    scan["log_dirs"] = [normalized, *existing]
    if keep_days is not None:
        reports = data.get("reports")
        if not isinstance(reports, dict):
            reports = {}
            data["reports"] = reports
        reports["keep_days"] = keep_days

    path.parent.mkdir(parents=True, exist_ok=True)
    created = not path.exists()
    with path.open("w", encoding="utf-8") as handle:
        if created:
            handle.write(LOCAL_CONFIG_HEADER)
        handle_yaml.dump(data, handle)
    merged = _deep_merge(_read_yaml_dict(config_file(root_path)), data)
    return build_config(root_path, merged)


def _read_yaml_dict(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        loaded = yaml.safe_load(handle) or {}
    return loaded if isinstance(loaded, dict) else {}


def _deep_merge(base: dict, override: dict) -> dict:
    merged = dict(base)
    for key, value in override.items():
        current = merged.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            merged[key] = _deep_merge(current, value)
        else:
            merged[key] = value
    return merged


def build_config(root: Path, raw: dict) -> AppConfig:
    rules_raw = raw.get("rules") if isinstance(raw.get("rules"), dict) else {}
    reports_raw = raw.get("reports") if isinstance(raw.get("reports"), dict) else {}
    scan_raw = raw.get("scan") if isinstance(raw.get("scan"), dict) else {}
    upload_raw = raw.get("upload") if isinstance(raw.get("upload"), dict) else {}
    web_raw = raw.get("web") if isinstance(raw.get("web"), dict) else {}
    log_raw = raw.get("log") if isinstance(raw.get("log"), dict) else {}

    keywords = scan_raw.get("keyword_watch")
    if not isinstance(keywords, list) or not all(isinstance(item, str) for item in keywords):
        keywords = list(DEFAULT_KEYWORD_WATCH)

    include = rules_raw.get("include", [])
    if not isinstance(include, list) or not all(isinstance(item, str) for item in include):
        include = []

    log_dirs_raw = scan_raw.get("log_dirs")
    if not isinstance(log_dirs_raw, list):
        log_dirs_raw = []
    log_dirs = tuple(
        dict.fromkeys(_abs(root, item) for item in log_dirs_raw if str(item or "").strip())
    )
    log_dir = _abs(root, scan_raw.get("log_dir", "")) if scan_raw.get("log_dir") else ""
    if log_dir and log_dir not in log_dirs:
        log_dirs = (log_dir, *log_dirs)
    if not log_dir and log_dirs:
        log_dir = log_dirs[0]

    return AppConfig(
        root=str(root),
        rules=RulesConfig(
            dir=_abs(root, rules_raw.get("dir", "rules")),
            include=tuple(include),
        ),
        reports=ReportsConfig(
            dir=_abs(root, reports_raw.get("dir", "reports")),
            keep_days=_as_int(reports_raw.get("keep_days"), 30),
            latest_copy=bool(reports_raw.get("latest_copy", True)),
        ),
        scan=ScanConfig(
            default_encoding=str(scan_raw.get("default_encoding", "auto")),
            max_line_chars=_as_int(scan_raw.get("max_line_chars"), 4096),
            timestamp_regex=str(scan_raw.get("timestamp_regex", "") or ""),
            keyword_watch=tuple(keywords),
            log_dir=log_dir,
            log_dirs=log_dirs,
            max_files=_as_int(scan_raw.get("max_files"), 500),
            max_total_gb=_as_int(scan_raw.get("max_total_gb"), 2),
        ),
        upload=UploadConfig(
            dir=_abs(root, upload_raw.get("dir", "uploads")),
            max_file_mb=_as_int(upload_raw.get("max_file_mb"), 500),
            max_total_gb=_as_int(upload_raw.get("max_total_gb"), 2),
            keep_days=_as_int(upload_raw.get("keep_days"), 7),
        ),
        web=WebConfig(
            host=str(web_raw.get("host", "127.0.0.1")),
            port=_as_int(web_raw.get("port"), 0),
        ),
        log=LogConfig(
            level=str(log_raw.get("level", "INFO")).upper(),
            max_bytes=_as_int(log_raw.get("max_bytes"), 1_000_000),
            backups=_as_int(log_raw.get("backups"), 3),
        ),
    )


def _as_int(value, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _abs(root: Path, value) -> str:
    text = str(value or "").strip()
    if not text:
        return str(root)
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = Path(root) / path
    return str(path.resolve())
