"""规则包导入导出：单条 YAML 与带 manifest 的 zip。"""

from __future__ import annotations

import hashlib
import io
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import yaml

from bin.version import __version__
from domain.models import Rule
from domain.rules import ID_PATTERN

from .rules_store import (
    SUPPORTED_SCHEMA_VERSION,
    load_rule_set,
    upsert_rule_file,
    validate_rule_content,
)

MANIFEST_VERSION = 1


def import_package(
    payload: bytes,
    filename: str,
    *,
    rules_dir: str | Path,
    sample_root: str | Path,
    strategy: str = "skip",
) -> dict:
    rules_path = Path(rules_dir)
    samples_path = Path(sample_root)
    lower = filename.lower()

    if lower.endswith((".yaml", ".yml")):
        return _import_single(payload, filename, rules_path, samples_path, strategy)
    if lower.endswith(".zip"):
        return _import_zip(payload, rules_path, samples_path, strategy)
    raise ValueError("只支持 .yaml / .yml / .zip 文件")


def export_package(
    ids: list[str],
    *,
    rules_dir: str | Path,
    sample_root: str | Path,
) -> tuple[str, bytes]:
    rule_set = load_rule_set(rules_dir)
    selected = [rule for rule in rule_set.rules if not ids or rule.id in ids]
    if not selected:
        raise ValueError("没有可导出的规则")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    rules_path = Path(rules_dir)
    if len(selected) == 1:
        rule = selected[0]
        content = _standalone_yaml(
            [rule], name=rule.id, meta=_rule_meta(rules_path, rule)
        )
        return f"{rule.id}.yaml", content.encode("utf-8")

    buffer = io.BytesIO()
    entries: list[dict] = []
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        grouped: dict[str, tuple[list[Rule], dict]] = {}
        for rule in selected:
            grouped[f"{rule.id}.yaml"] = ([rule], _rule_meta(rules_path, rule))

        for name, (rules, meta) in grouped.items():
            content = _standalone_yaml(rules, name=Path(name).stem, meta=meta).encode("utf-8")
            archive.writestr(f"rules/{name}", content)
            entries.append(
                {
                    "path": f"rules/{name}",
                    "sha256": hashlib.sha256(content).hexdigest(),
                }
            )

        sample_dirs = Path(sample_root)
        samples_included = False
        for rule in selected:
            directory = sample_dirs / rule.id
            if not directory.is_dir():
                continue
            for file in sorted(p for p in directory.rglob("*") if p.is_file()):
                archive.write(file, f"tests/cases/rules/{rule.id}/{file.relative_to(directory).as_posix()}")
                samples_included = True

        manifest = {
            "manifest_version": MANIFEST_VERSION,
            "name": f"logsop-export-{stamp}",
            "version": __version__,
            "author": "logsop",
            "description": "logsop 规则导出的规则包",
            "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "tool": {"name": "logsop", "version": __version__},
            "schema_version": SUPPORTED_SCHEMA_VERSION,
            "rules": [
                {"id": rule.id, "file": f"rules/{rule.id}.yaml"}
                for rule in selected
            ],
            "samples": samples_included,
            "files": entries,
        }
        archive.writestr("manifest.yaml", yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False))

    return f"logsop-rules-{stamp}.zip", buffer.getvalue()


def _import_single(
    payload: bytes,
    filename: str,
    rules_dir: Path,
    sample_root: Path,
    strategy: str,
) -> dict:
    text = payload.decode("utf-8-sig", errors="replace")
    problems = validate_rule_content(text, filename)
    if any(problem.level == "error" for problem in problems):
        raise ValueError("；".join(p.message for p in problems if p.level == "error"))

    rule_dicts = _rule_dicts(text)
    created_at = _document_meta(text).get("created_at")
    result = {"added": [], "skipped": [], "failed": []}
    existing = {rule.id for rule in load_rule_set(rules_dir).rules}
    for rule_dict in rule_dicts:
        rule_id = rule_dict.get("id", "")
        rule_dict = _resolve_conflict(rule_dict, existing, strategy, result)
        if rule_dict is None:
            continue
        try:
            upsert_rule_file(rules_dir, rule_dict, created_at=created_at)
        except ValueError as exc:
            result["failed"].append({"id": rule_id, "reason": str(exc)})
            continue
        existing.add(rule_dict["id"])
        result["added"].append(rule_dict["id"])
    return result


def _import_zip(payload: bytes, rules_dir: Path, sample_root: Path, strategy: str) -> dict:
    result = {"added": [], "skipped": [], "failed": []}
    max_total = 2 * 1024 * 1024 * 1024
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = [info.filename.replace("\\", "/") for info in archive.infolist()]
        if sum(info.file_size for info in archive.infolist()) > max_total:
            raise ValueError("压缩包解压后超出大小上限")

        manifest = _read_manifest(archive, names)
        if manifest is None:
            raise ValueError("压缩包缺少 manifest.yaml，暂不支持裸 zip 导入")

        _verify_manifest_files(archive, manifest)
        existing = {rule.id for rule in load_rule_set(rules_dir).rules}
        declared = manifest.get("rules") or []
        for entry in declared:
            rule_id = str(entry.get("id", ""))
            source_file = str(entry.get("file", ""))
            if not _safe_member(source_file):
                result["failed"].append({"id": rule_id, "reason": "manifest 中的文件路径不安全"})
                continue
            if source_file not in names:
                result["failed"].append({"id": rule_id, "reason": f"包内缺少 {source_file}"})
                continue
            text = archive.read(source_file).decode("utf-8-sig", errors="replace")
            rule_dict = next((item for item in _rule_dicts(text) if item.get("id") == rule_id), None)
            if rule_dict is None:
                result["failed"].append({"id": rule_id, "reason": "文件中未找到该规则"})
                continue
            created_at = _document_meta(text).get("created_at")
            rule_dict = _resolve_conflict(rule_dict, existing, strategy, result)
            if rule_dict is None:
                continue
            try:
                upsert_rule_file(rules_dir, rule_dict, created_at=created_at)
            except ValueError as exc:
                result["failed"].append({"id": rule_id, "reason": str(exc)})
                continue
            existing.add(rule_dict["id"])
            result["added"].append(rule_dict["id"])

        if manifest.get("samples"):
            _extract_samples(archive, names, sample_root)

    return result


def _read_manifest(archive: zipfile.ZipFile, names: list[str]) -> dict | None:
    if "manifest.yaml" not in names:
        return None
    data = yaml.safe_load(archive.read("manifest.yaml")) or {}
    if not isinstance(data, dict):
        raise ValueError("manifest.yaml 格式不正确")
    if data.get("manifest_version") != MANIFEST_VERSION:
        raise ValueError("manifest_version 不匹配，拒绝导入")
    if data.get("schema_version") != SUPPORTED_SCHEMA_VERSION:
        raise ValueError("manifest 的 schema_version 与当前版本不匹配")
    return data


def _verify_manifest_files(archive: zipfile.ZipFile, manifest: dict) -> None:
    present = {info.filename.replace("\\", "/") for info in archive.infolist()}
    for entry in manifest.get("files") or []:
        path = str(entry.get("path", ""))
        expected = str(entry.get("sha256", ""))
        if not path or not expected or path not in present:
            raise ValueError(f"manifest 校验失败：缺少 {path}")
        actual = hashlib.sha256(archive.read(path)).hexdigest()
        if actual != expected:
            raise ValueError(f"manifest 校验失败：{path} 的 sha256 不一致")


def _resolve_conflict(rule_dict: dict, existing: set[str], strategy: str, result: dict):
    rule_id = str(rule_dict.get("id", ""))
    if rule_id not in existing:
        return rule_dict
    if strategy == "overwrite":
        return rule_dict
    if strategy == "rename":
        candidate = f"{rule_id}.imported"
        suffix = 2
        while candidate in existing:
            candidate = f"{rule_id}.imported{suffix}"
            suffix += 1
        rule_dict = {**rule_dict, "id": candidate}
        if not ID_PATTERN.match(candidate):
            result["failed"].append({"id": rule_id, "reason": "改名后的 id 不合法"})
            return None
        return rule_dict
    result["skipped"].append({"id": rule_id, "reason": "已存在同 id 规则"})
    return None


def _extract_samples(archive: zipfile.ZipFile, names: list[str], sample_root: Path) -> None:
    prefix = "tests/cases/rules/"
    for name in names:
        if not name.startswith(prefix) or not _safe_member(name):
            continue
        target = sample_root / name[len(prefix):]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(archive.read(name))


def _rule_dicts(text: str) -> list[dict]:
    raw = yaml.safe_load(text) or {}
    items = raw.get("rules") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def _rule_meta(rules_dir: Path, rule: Rule) -> dict:
    """读取规则源文件的 meta，用于导出时保留创建/修改时间。"""
    path = rules_dir / Path(rule.source).name
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    meta = raw.get("meta") if isinstance(raw, dict) else None
    return meta if isinstance(meta, dict) else {}


def _document_meta(text: str) -> dict:
    raw = yaml.safe_load(text) or {}
    meta = raw.get("meta") if isinstance(raw, dict) else None
    return meta if isinstance(meta, dict) else {}


def _standalone_yaml(rules: list[Rule], *, name: str, meta: dict | None = None) -> str:
    source_meta = meta or {}
    meta_out: dict = {
        "name": name,
        "author": "logsop",
        "version": __version__,
    }
    for key in ("created_at", "updated_at"):
        if source_meta.get(key):
            meta_out[key] = str(source_meta[key])
    document = {
        "schema_version": SUPPORTED_SCHEMA_VERSION,
        "meta": meta_out,
        "rules": [rule_to_dict(rule) for rule in rules],
    }
    return yaml.safe_dump(document, allow_unicode=True, sort_keys=False)


def rule_to_dict(rule: Rule) -> dict:
    match: dict = {}
    if rule.match.any:
        match["any"] = list(rule.match.any)
    if rule.match.all:
        match["all"] = list(rule.match.all)
    if rule.match.within:
        match["within"] = rule.match.within
        match["threshold"] = rule.match.threshold
    if rule.match.context:
        match["context"] = rule.match.context
    return {
        "id": rule.id,
        "title": rule.title,
        "severity": rule.severity.value,
        "tags": list(rule.tags),
        "match": match,
        "explain": rule.explain,
        "action": rule.action,
        "refs": list(rule.refs),
        "enabled": rule.enabled,
    }


def _safe_member(name: str) -> bool:
    from pathlib import PurePosixPath

    pure = PurePosixPath(name)
    return not pure.is_absolute() and ".." not in pure.parts


__all__ = ["import_package", "export_package", "rule_to_dict"]
