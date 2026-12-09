"""应用配置的数据结构（不含解析逻辑）。"""

from __future__ import annotations

from dataclasses import dataclass, field

DEFAULT_KEYWORD_WATCH: tuple[str, ...] = (
    "OutOfMemory",
    "No space left on device",
    "Connection refused",
    "Connection timed out",
    "Read timed out",
    "Segmentation fault",
    "core dumped",
    "panic:",
    "disk quota exceeded",
)


@dataclass(frozen=True)
class RulesConfig:
    dir: str = "rules"
    include: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReportsConfig:
    dir: str = "reports"
    keep_days: int = 30
    latest_copy: bool = True


@dataclass(frozen=True)
class ScanConfig:
    default_encoding: str = "auto"
    max_line_chars: int = 4096
    timestamp_regex: str = ""
    keyword_watch: tuple[str, ...] = DEFAULT_KEYWORD_WATCH
    log_dir: str = ""
    log_dirs: tuple[str, ...] = ()
    max_files: int = 500
    max_total_gb: int = 2


@dataclass(frozen=True)
class UploadConfig:
    dir: str = "uploads"
    max_file_mb: int = 500
    max_total_gb: int = 2
    keep_days: int = 7


@dataclass(frozen=True)
class WebConfig:
    host: str = "127.0.0.1"
    port: int = 0


@dataclass(frozen=True)
class LogConfig:
    level: str = "INFO"
    max_bytes: int = 1_000_000
    backups: int = 3


@dataclass(frozen=True)
class AppConfig:
    root: str
    rules: RulesConfig = field(default_factory=RulesConfig)
    reports: ReportsConfig = field(default_factory=ReportsConfig)
    scan: ScanConfig = field(default_factory=ScanConfig)
    upload: UploadConfig = field(default_factory=UploadConfig)
    web: WebConfig = field(default_factory=WebConfig)
    log: LogConfig = field(default_factory=LogConfig)
