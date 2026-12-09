"""首次运行准备：创建运行目录，并从内置资源释放配置与规则。"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

from .config_store import DEFAULT_CONFIG_YAML


def bundled_defaults() -> Path | None:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidate = Path(sys._MEIPASS) / "defaults"
    else:
        candidate = Path(__file__).resolve().parents[2] / "defaults"
    return candidate if candidate.is_dir() else None


def ensure_runtime(root: Path) -> None:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    for name in ("reports", "uploads", "logs"):
        (root / name).mkdir(exist_ok=True)

    config_target = root / "config" / "logsop.config.yaml"
    if not config_target.exists():
        config_target.parent.mkdir(parents=True, exist_ok=True)
        sample = bundled_defaults()
        source = (sample / "config.sample.yaml") if sample else None
        if source and source.is_file():
            shutil.copyfile(source, config_target)
        else:
            config_target.write_text(DEFAULT_CONFIG_YAML, encoding="utf-8")

    rules_target = root / "rules"
    if not rules_target.is_dir() or not any(rules_target.iterdir()):
        sample = bundled_defaults()
        source = (sample / "rules") if sample else None
        if source and source.is_dir():
            rules_target.mkdir(parents=True, exist_ok=True)
            for item in source.glob("*.yaml"):
                shutil.copyfile(item, rules_target / item.name)
