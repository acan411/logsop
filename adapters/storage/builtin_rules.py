"""内置规则基线：读取 defaults/rules，判定修改状态并恢复默认值。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import yaml

from domain.models import Rule

from .bootstrap import bundled_defaults
from .rules_store import load_rule_set, upsert_rule_in_file, write_rule_file


def builtin_rules_dir(root: str | Path) -> Path | None:
    """内置规则目录：优先取运行目录下的 defaults/rules，其次取打包资源。"""
    candidate = Path(root) / "defaults" / "rules"
    if candidate.is_dir():
        return candidate
    defaults = bundled_defaults()
    if defaults is not None:
        fallback = defaults / "rules"
        if fallback.is_dir():
            return fallback
    return None


def _load_default_entries(defaults_dir: str | Path) -> dict[str, dict]:
    """把基线目录里的规则按 id 展开，返回 id -> {path, raw, text}。"""
    entries: dict[str, dict] = {}
    for path in sorted(Path(defaults_dir).iterdir()):
        if path.suffix.lower() not in (".yaml", ".yml") or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
            document = yaml.safe_load(text)
        except (OSError, yaml.YAMLError):
            continue
        rules = document.get("rules") if isinstance(document, dict) else None
        if not isinstance(rules, list):
            continue
        for raw in rules:
            if not isinstance(raw, dict) or not raw.get("id"):
                continue
            entries.setdefault(
                str(raw["id"]), {"path": path, "raw": raw, "text": text}
            )
    return entries


def _normalized(rule: Rule) -> Rule:
    return replace(rule, source="")


def builtin_status(rules_dir: str | Path, defaults_dir: str | Path) -> dict[str, dict]:
    """返回每条内置规则的 {present, modified}，未出现在基线里的规则不返回。"""
    default_rules = {
        rule.id: rule
        for rule in load_rule_set(defaults_dir).rules
    }
    if not default_rules:
        return {}
    current_rules = {rule.id: rule for rule in load_rule_set(rules_dir).rules}
    status: dict[str, dict] = {}
    for rule_id, default_rule in default_rules.items():
        current = current_rules.get(rule_id)
        status[rule_id] = {
            "present": current is not None,
            "modified": current is None
            or _normalized(current) != _normalized(default_rule),
        }
    return status


def restore_builtin_rule(
    rules_dir: str | Path, rule_id: str, defaults_dir: str | Path
) -> str:
    """用基线内容覆盖指定内置规则，返回写入的文件名。"""
    entry = _load_default_entries(defaults_dir).get(rule_id)
    if entry is None:
        raise LookupError("该规则不是系统内置规则")

    current = next(
        (rule for rule in load_rule_set(rules_dir).rules if rule.id == rule_id), None
    )
    if current is not None and current.source:
        target = Path(rules_dir) / Path(current.source).name
    else:
        target = Path(rules_dir) / f"{rule_id}.yaml"

    rule_count = 0
    if target.is_file():
        try:
            document = yaml.safe_load(target.read_text(encoding="utf-8"))
            rules = document.get("rules") if isinstance(document, dict) else None
            rule_count = len(rules) if isinstance(rules, list) else 0
        except (OSError, yaml.YAMLError):
            rule_count = 0

    if rule_count > 1:
        # 多规则文件只替换目标规则，保留文件内其它规则。
        upsert_rule_in_file(target, dict(entry["raw"]))
    else:
        write_rule_file(target, entry["text"])
    return target.name


def restore_all_builtin_rules(
    rules_dir: str | Path, defaults_dir: str | Path
) -> dict[str, list[str]]:
    """恢复全部已修改或缺失的内置规则，未修改的跳过。"""
    status = builtin_status(rules_dir, defaults_dir)
    restored: list[str] = []
    skipped: list[str] = []
    for rule_id, info in status.items():
        if info["modified"]:
            restore_builtin_rule(rules_dir, rule_id, defaults_dir)
            restored.append(rule_id)
        else:
            skipped.append(rule_id)
    return {"restored": restored, "skipped": skipped}
