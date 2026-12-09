"""规则回收站：软删除、还原与彻底删除。

软删除把规则从规则文件移到 ``rules/.trash/`` 下的独立文件，还原时回填到原文件，
彻底删除则直接移除回收站文件。
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime
from io import StringIO
from pathlib import Path

import yaml
from ruamel.yaml import YAML

from .rules_store import RULE_SUFFIXES, load_rule_set, upsert_rule_in_file, write_rule_file

logger = logging.getLogger("logsop")

TRASH_DIRNAME = ".trash"
TRASH_VERSION = 1
_SAFE_NAME = re.compile(r"[^0-9A-Za-z_.-]+")
_EMPTY_RULE_FILE = (
    "schema_version: 1\nmeta:\n  name: {name}\n  author: logsop\n  version: 1\nrules: []\n"
)


def trash_dir(rules_dir: str | Path) -> Path:
    return Path(rules_dir) / TRASH_DIRNAME


def soft_delete_rule(rules_dir: str | Path, rule_id: str) -> dict:
    """把规则从所有规则文件移入回收站，返回条目信息。"""
    directory = Path(rules_dir)
    if not directory.is_dir():
        raise LookupError("规则目录不存在")

    occurrences: list[dict] = []
    for path in sorted(p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in RULE_SUFFIXES):
        removed = _remove_rule_from_file(path, rule_id)
        if removed is not None:
            occurrences.append({"file": path.name, **removed})

    if not occurrences:
        raise LookupError("规则不存在")

    target = trash_dir(directory)
    target.mkdir(parents=True, exist_ok=True)
    entry_id = _new_entry_id(rule_id)
    payload = {
        "trash_version": TRASH_VERSION,
        "deleted_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "rule_id": rule_id,
        "occurrences": occurrences,
    }
    write_rule_file(
        target / f"{entry_id}.yaml",
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
    )
    _sync_manifest(directory)
    return {"entry_id": entry_id, "files": [item["file"] for item in occurrences]}


def list_trash(rules_dir: str | Path) -> list[dict]:
    directory = trash_dir(rules_dir)
    if not directory.is_dir():
        return []
    items: list[dict] = []
    for path in sorted(directory.glob("*.yaml"), reverse=True):
        entry = _load_entry(path)
        if entry is None:
            continue
        occurrences = entry.get("occurrences") or []
        first_rule = occurrences[0].get("rule", {}) if occurrences else {}
        items.append(
            {
                "entry_id": path.stem,
                "rule_id": entry.get("rule_id") or first_rule.get("id", ""),
                "title": first_rule.get("title", ""),
                "severity": first_rule.get("severity", ""),
                "deleted_at": entry.get("deleted_at", ""),
                "files": [item.get("file", "") for item in occurrences],
                "rule": first_rule if isinstance(first_rule, dict) else {},
            }
        )
    return items


def restore_trash(rules_dir: str | Path, entry_id: str) -> list[str]:
    """把回收站条目还原到原规则文件，返回写入的文件名。"""
    directory = Path(rules_dir)
    path = _entry_path(directory, entry_id)
    entry = _load_entry(path)
    if entry is None:
        raise LookupError("回收站条目不存在")

    rule_id = str(entry.get("rule_id") or "")
    if rule_id and _rule_exists(directory, rule_id):
        raise FileExistsError(f"规则 id 已存在：{rule_id}")

    restored: list[str] = []
    for occurrence in entry.get("occurrences") or []:
        rule = occurrence.get("rule")
        if not isinstance(rule, dict):
            continue
        name = Path(str(occurrence.get("file", ""))).name
        if Path(name).suffix.lower() not in RULE_SUFFIXES:
            name = "app.yaml"
        target = directory / name
        if not target.is_file():
            write_rule_file(target, _EMPTY_RULE_FILE.format(name=target.stem))
        upsert_rule_in_file(
            target,
            rule,
            created_at=occurrence.get("created_at"),
            updated_at=occurrence.get("updated_at"),
        )
        restored.append(target.name)

    if not restored:
        raise ValueError("回收站条目已损坏，无法还原")
    path.unlink()
    _sync_manifest(directory)
    return restored


def purge_trash(rules_dir: str | Path, entry_id: str) -> None:
    """彻底删除回收站条目（不可恢复）。"""
    _entry_path(Path(rules_dir), entry_id).unlink()


def _new_entry_id(rule_id: str) -> str:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    return f"{stamp}_{_SAFE_NAME.sub('_', rule_id)}"


def _entry_path(directory: Path, entry_id: str) -> Path:
    base = trash_dir(directory)
    name = f"{Path(entry_id).name}.yaml"
    target = base / name
    if target.parent != base or not target.is_file():
        raise LookupError("回收站条目不存在")
    return target


def _load_entry(path: Path) -> dict | None:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        logger.warning("回收站条目解析失败：%s", path.name)
        return None
    if not isinstance(data, dict) or data.get("trash_version") != TRASH_VERSION:
        return None
    return data


def _remove_rule_from_file(path: Path, rule_id: str) -> dict | None:
    """从单个规则文件移除指定 id；文件删空时直接移除文件。"""
    yaml_rt = YAML()
    yaml_rt.preserve_quotes = True
    try:
        with path.open("r", encoding="utf-8") as handle:
            document = yaml_rt.load(handle)
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(document, dict) or not isinstance(document.get("rules"), list):
        return None

    meta = document.get("meta")
    meta = meta if isinstance(meta, dict) else {}
    removed: dict | None = None
    kept = []
    for item in document["rules"]:
        if isinstance(item, dict) and item.get("id") == rule_id:
            removed = _to_plain(item)
            continue
        kept.append(item)
    if removed is None:
        return None

    info = {
        "rule": removed,
        "created_at": str(meta.get("created_at") or ""),
        "updated_at": str(meta.get("updated_at") or ""),
    }
    if not kept:
        path.unlink()
        return info

    document["rules"] = kept
    buffer = StringIO()
    yaml_rt.dump(document, buffer)
    write_rule_file(path, buffer.getvalue())
    return info


def _to_plain(value):
    if isinstance(value, dict):
        return {str(key): _to_plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_to_plain(item) for item in value]
    if isinstance(value, str):
        return str(value)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    return value


def _rule_exists(directory: Path, rule_id: str) -> bool:
    try:
        rule_set = load_rule_set(directory)
    except Exception:  # noqa: BLE001 - 校验失败时按不存在处理，交给后续写入校验
        return False
    return any(rule.id == rule_id for rule in rule_set.rules)


def _sync_manifest(directory: Path) -> None:
    """规则目录存在 manifest.yaml 时，同步文件 sha256 与规则清单。"""
    path = directory / "manifest.yaml"
    if not path.is_file():
        return
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        logger.warning("manifest.yaml 解析失败，跳过同步")
        return
    if not isinstance(document, dict):
        return

    entries = document.get("files")
    if isinstance(entries, list):
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            relative = str(entry.get("path", ""))
            target = directory / Path(relative).name
            if relative.startswith("rules/") and target.is_file():
                entry["sha256"] = hashlib.sha256(target.read_bytes()).hexdigest()

    try:
        rule_set = load_rule_set(directory)
    except Exception:  # noqa: BLE001 - 同步失败不影响删除/还原结果
        return
    ids = {rule.id for rule in rule_set.rules}
    rules = document.get("rules")
    if isinstance(rules, list):
        document["rules"] = [
            item for item in rules if isinstance(item, dict) and item.get("id") in ids
        ]

    write_rule_file(path, yaml.safe_dump(document, allow_unicode=True, sort_keys=False))
