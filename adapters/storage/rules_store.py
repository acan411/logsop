"""规则文件的加载、校验与写入。"""

from __future__ import annotations

import os
import tempfile
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path

import yaml
from ruamel.yaml import YAML

from domain.models import Rule, RuleProblem, RuleSet
from domain.rules import validate_rule_dict

SUPPORTED_SCHEMA_VERSION = 1
RULE_SUFFIXES = {".yaml", ".yml"}


def load_rule_set(
    rules_dir: str | Path,
    *,
    sample_root: str | Path | None = None,
) -> RuleSet:
    rule_set = RuleSet()
    directory = Path(rules_dir)
    if not directory.is_dir():
        rule_set.problems.append(
            RuleProblem("error", "", "", f"规则目录不存在：{directory}")
        )
        return rule_set

    sample_base = Path(sample_root) if sample_root else None
    gate_samples = bool(sample_base and sample_base.is_dir())

    seen: set[str] = set()
    for path in _rule_files(directory):
        rule_set.files.append(path.name)
        rules, problems = _load_file(path, seen)
        rule_set.problems.extend(problems)
        for rule in rules:
            if gate_samples and sample_base is not None:
                if not (sample_base / rule.id).is_dir():
                    rule_set.skip_reasons[rule.id] = "缺少样例"
            rule_set.rules.append(rule)

    return rule_set


def read_rule_file(path: str | Path) -> str:
    return Path(path).read_text(encoding="utf-8")


def validate_rule_content(text: str, source: str = "<content>") -> list[RuleProblem]:
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return [RuleProblem("error", "", "", f"{source} YAML 解析失败：{exc}")]

    rules, problems = parse_rule_document(raw, source)
    seen: set[str] = set()
    for rule in rules:
        if rule.id in seen:
            problems.append(
                RuleProblem("error", rule.id, "id", f"{source} 内存在重复的规则 id")
            )
        seen.add(rule.id)
    return problems


def _now_timestamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _parse_timestamp(value) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def _file_mtime(path: Path) -> str:
    try:
        moment = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
    except OSError:
        moment = datetime.now().astimezone()
    return moment.isoformat(timespec="seconds")


def read_rule_meta(path: str | Path) -> dict:
    """读取规则文件 meta 中的创建/修改时间，缺失或解析失败时返回空字典。"""
    try:
        raw = yaml.safe_load(read_rule_file(path))
    except (OSError, yaml.YAMLError):
        return {}
    meta = raw.get("meta") if isinstance(raw, dict) else None
    if not isinstance(meta, dict):
        return {}
    return {
        key: str(meta[key]) for key in ("created_at", "updated_at") if meta.get(key)
    }


def _file_created_at(path: Path) -> str | None:
    return read_rule_meta(path).get("created_at")


def _apply_timestamps(
    document: dict, *, created_at: str | None = None, updated_at: str | None = None
) -> None:
    """维护 meta 中的创建/修改时间：已有 created_at 不覆盖，updated_at 每次刷新。"""
    meta = document.get("meta")
    if not isinstance(meta, dict):
        meta = {}
        document["meta"] = meta
    if not meta.get("created_at"):
        meta["created_at"] = created_at or _now_timestamp()
    meta["updated_at"] = updated_at or _now_timestamp()


def write_rule_file(path: str | Path, text: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temp_name, target)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def upsert_rule_in_file(
    path: str | Path,
    rule_dict: dict,
    *,
    created_at: str | None = None,
    updated_at: str | None = None,
) -> None:
    """按 id 覆盖或追加一条规则，保留文件内其它规则与注释。"""
    target = Path(path)
    yaml_rt = YAML()
    yaml_rt.preserve_quotes = True
    with target.open("r", encoding="utf-8") as handle:
        document = yaml_rt.load(handle)
    if not isinstance(document, dict) or not isinstance(document.get("rules"), list):
        raise ValueError("规则文件结构不正确，缺少 rules 数组")

    _apply_timestamps(document, created_at=created_at, updated_at=updated_at)

    replaced = False
    for index, item in enumerate(document["rules"]):
        if isinstance(item, dict) and item.get("id") == rule_dict.get("id"):
            document["rules"][index] = rule_dict
            replaced = True
            break
    if not replaced:
        document["rules"].append(rule_dict)

    from io import StringIO

    buffer = StringIO()
    yaml_rt.dump(document, buffer)
    text = buffer.getvalue()

    problems = validate_rule_content(text, target.name)
    if any(problem.level == "error" for problem in problems):
        detail = "；".join(problem.message for problem in problems if problem.level == "error")
        raise ValueError(detail)
    write_rule_file(target, text)


def rule_file_name(rule_id: str) -> str:
    return f"{rule_id}.yaml"


def upsert_rule_file(
    rules_dir: str | Path,
    rule_dict: dict,
    *,
    created_at: str | None = None,
    updated_at: str | None = None,
) -> Path:
    """一条规则一个 YAML 文件，按规则 id 定位文件并写入。"""
    directory = Path(rules_dir)
    directory.mkdir(parents=True, exist_ok=True)
    rule_id = str(rule_dict.get("id", ""))
    target = directory / rule_file_name(rule_id)
    if target.exists():
        upsert_rule_in_file(
            target, rule_dict, created_at=created_at, updated_at=updated_at
        )
        return target

    document = {
        "schema_version": SUPPORTED_SCHEMA_VERSION,
        "meta": {
            "name": rule_id,
            "author": "logsop",
            "version": 1,
            "created_at": created_at or _now_timestamp(),
            "updated_at": updated_at or _now_timestamp(),
        },
        "rules": [rule_dict],
    }
    text = yaml.safe_dump(document, allow_unicode=True, sort_keys=False)
    problems = validate_rule_content(text, target.name)
    if any(problem.level == "error" for problem in problems):
        detail = "；".join(problem.message for problem in problems if problem.level == "error")
        raise ValueError(detail)
    write_rule_file(target, text)
    return target


def save_rule_content(path: str | Path, text: str) -> None:
    """保存 YAML 原文：保留 created_at，刷新 updated_at，其余内容与注释不变。"""
    target = Path(path)
    created_at = _file_created_at(target) or _file_mtime(target)
    yaml_rt = YAML()
    yaml_rt.preserve_quotes = True
    document = yaml_rt.load(StringIO(text))
    if not isinstance(document, dict):
        raise ValueError("规则文件结构不正确")
    _apply_timestamps(document, created_at=created_at)
    buffer = StringIO()
    yaml_rt.dump(document, buffer)
    write_rule_file(target, buffer.getvalue())


def set_rule_enabled(rules_dir: str | Path, rule_id: str, enabled: bool) -> list[str]:
    """切换规则的启用状态，保留文件内其它规则与注释。"""
    directory = Path(rules_dir)
    changed: list[str] = []
    for path in _rule_files(directory):
        if _set_enabled_in_file(path, rule_id, enabled):
            changed.append(path.name)
    if not changed:
        raise LookupError("规则不存在")
    return changed


def _set_enabled_in_file(path: Path, rule_id: str, enabled: bool) -> bool:
    yaml_rt = YAML()
    yaml_rt.preserve_quotes = True
    try:
        with path.open("r", encoding="utf-8") as handle:
            document = yaml_rt.load(handle)
    except (OSError, yaml.YAMLError):
        return False
    if not isinstance(document, dict) or not isinstance(document.get("rules"), list):
        return False

    found = False
    changed = False
    for item in document["rules"]:
        if isinstance(item, dict) and item.get("id") == rule_id:
            found = True
            if item.get("enabled", True) != enabled:
                item["enabled"] = enabled
                changed = True

    if changed:
        _apply_timestamps(document, created_at=_file_created_at(path) or _file_mtime(path))
        buffer = StringIO()
        yaml_rt.dump(document, buffer)
        write_rule_file(path, buffer.getvalue())
    return found


def parse_rule_document(raw, source: str) -> tuple[list[Rule], list[RuleProblem]]:
    problems: list[RuleProblem] = []
    if not isinstance(raw, dict):
        return [], [RuleProblem("error", "", "", f"{source} 顶层必须是映射")]

    if raw.get("schema_version") != SUPPORTED_SCHEMA_VERSION:
        return [], [
            RuleProblem(
                "error",
                "",
                "schema_version",
                f"{source} 的 schema_version={raw.get('schema_version')!r} 不受支持，需为 {SUPPORTED_SCHEMA_VERSION}",
            )
        ]

    if not isinstance(raw.get("meta"), dict):
        problems.append(
            RuleProblem("warning", "", "meta", f"{source} 缺少 meta 段，建议补充规则集元信息")
        )

    rules_raw = raw.get("rules")
    if not isinstance(rules_raw, list) or not rules_raw:
        problems.append(RuleProblem("error", "", "rules", f"{source} 的 rules 必须是非空数组"))
        return [], problems

    rules: list[Rule] = []
    for item in rules_raw:
        rule, rule_problems = validate_rule_dict(item, source=source)
        problems.extend(rule_problems)
        if rule is not None:
            rules.append(rule)
    return rules, problems


def _rule_files(directory: Path) -> list[Path]:
    """按创建时间升序返回规则文件，新建的规则自然排在末尾。"""
    paths = [p for p in directory.iterdir() if p.suffix.lower() in RULE_SUFFIXES]
    return sorted(paths, key=_rule_sort_key)


def _rule_sort_key(path: Path) -> tuple[datetime, str]:
    try:
        raw = yaml.safe_load(read_rule_file(path))
    except (OSError, yaml.YAMLError):
        raw = None
    created = None
    if isinstance(raw, dict) and isinstance(raw.get("meta"), dict):
        created = _parse_timestamp(raw["meta"].get("created_at"))
    if created is None:
        try:
            created = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        except OSError:
            created = datetime.min.replace(tzinfo=timezone.utc)
    return created, path.name


def _load_file(path: Path, seen: set[str]) -> tuple[list[Rule], list[RuleProblem]]:
    try:
        text = read_rule_file(path)
    except OSError as exc:
        return [], [RuleProblem("error", "", "", f"{path.name} 读取失败：{exc}")]

    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return [], [RuleProblem("error", "", "", f"{path.name} YAML 解析失败：{exc}")]

    rules, problems = parse_rule_document(raw, path.name)
    kept: list[Rule] = []
    for rule in rules:
        if rule.id in seen:
            problems.append(
                RuleProblem(
                    "warning",
                    rule.id,
                    "id",
                    f"重复的规则 id，保留先加载者，忽略 {path.name} 中的这条",
                )
            )
            continue
        seen.add(rule.id)
        kept.append(rule)
    return kept, problems
