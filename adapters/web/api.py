"""Web API：规则读写、试跑、上传、异步扫描、报告下载。"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import threading
import time
import uuid
import zipfile
from dataclasses import asdict
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request, send_file

from application.scan import ScanUseCase, highest_severity
from domain.engine import evaluate_rule
from domain.parser import parse_text
from domain.rules import validate_rule_dict

from ..reporting.json_report import result_to_dict
from ..reporting.naming import sanitize_scope, scope_from_paths
from ..reporting.report_store import write_reports
from ..sources.local import discover
from ..storage.builtin_rules import (
    builtin_rules_dir,
    builtin_status,
    restore_all_builtin_rules,
    restore_builtin_rule,
)
from ..storage.config_store import update_settings
from ..storage.retention import purge_expired
from ..storage.rule_package import export_package, import_package, rule_to_dict
from ..storage.rules_store import (
    load_rule_set,
    read_rule_file,
    read_rule_meta,
    set_rule_enabled,
    upsert_rule_file,
    validate_rule_content,
    save_rule_content,
)
from ..storage.trash_store import list_trash, purge_trash, restore_trash, soft_delete_rule

bp = Blueprint("api", __name__)
logger = logging.getLogger("logsop")

_MB = 1024 * 1024
_GB = 1024 * _MB
_SCAN_SUFFIXES = {".log", ".txt", ".gz", ".zip", ".out", ".jsonl"}
_REPORT_SUFFIXES = {".md", ".html", ".json"}
_IMPORT_MAX_FILES = 50
_IMPORT_MAX_BYTES = 20 * _MB
_IMPORT_MAX_TOTAL = 200 * _MB
_IMPORT_LOCK = threading.Lock()


def _state():
    cfg = current_app.config["LOGSOP"]
    return Path(cfg["root"]), cfg["config"], cfg["tasks"]


def _sample_root(root: Path) -> Path:
    return root / "tests" / "cases" / "rules"


def _builtin_status(root: Path, config) -> dict[str, dict]:
    defaults = builtin_rules_dir(root)
    if defaults is None:
        return {}
    return builtin_status(config.rules.dir, defaults)


def _rule_path(config, name: str) -> Path:
    base = Path(config.rules.dir).resolve()
    target = base / Path(name).name
    if target.suffix.lower() not in (".yaml", ".yml"):
        raise ValueError("规则文件必须是 .yaml 或 .yml")
    if target.parent != base:
        raise ValueError("规则文件路径不合法")
    return target


@bp.get("/api/health")
def health():
    return jsonify({"ok": True, "version": current_app.config["LOGSOP"].get("version")})


@bp.get("/api/rules")
def list_rules():
    root, config, _ = _state()
    rule_set = load_rule_set(config.rules.dir)
    status = _builtin_status(root, config)
    present = [info for info in status.values() if info["present"]]
    summary = {
        "baseline": len(status),
        "runtime": len(rule_set.rules),
        "missing": len(status) - len(present),
        "modified": sum(1 for info in present if info["modified"]),
    }
    return jsonify(
        {
            "files": rule_set.files,
            "builtin_summary": summary,
            "rules": [
                {
                    "id": rule.id,
                    "title": rule.title,
                    "severity": rule.severity.value,
                    "tags": list(rule.tags),
                    "enabled": rule.enabled,
                    "file": rule.source,
                    "origin": "builtin" if rule.id in status else "user",
                    "modified": bool(status.get(rule.id, {}).get("modified")),
                }
                for rule in rule_set.rules
            ],
            "problems": [asdict(problem) for problem in rule_set.problems],
            "inactive": [
                {"id": rule_id, "reason": reason}
                for rule_id, reason in rule_set.inactive()
            ],
        }
    )


@bp.get("/api/rules/file")
def get_rule_file():
    root, config, _ = _state()
    name = request.args.get("name", "")
    try:
        target = _rule_path(config, name)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if not target.is_file():
        return jsonify({"error": "文件不存在"}), 404
    return jsonify({"name": target.name, "content": read_rule_file(target)})


@bp.post("/api/rules/file")
def save_rule_file():
    root, config, _ = _state()
    data = request.get_json(force=True, silent=True) or {}
    name = str(data.get("name", ""))
    content = str(data.get("content", ""))
    try:
        target = _rule_path(config, name)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    problems = validate_rule_content(content, target.name)
    errors = [asdict(problem) for problem in problems if problem.level == "error"]
    if errors:
        return jsonify({"saved": False, "problems": [asdict(p) for p in problems]}), 400
    save_rule_content(target, content)
    logger.info("保存规则文件 name=%s", target.name)
    return jsonify({"saved": True, "problems": [asdict(p) for p in problems]})


def _generate_rule_id(config) -> str:
    existing = {rule.id for rule in load_rule_set(config.rules.dir).rules}
    while True:
        candidate = hashlib.sha1(uuid.uuid4().bytes).hexdigest()[:8]
        if candidate not in existing:
            return candidate


@bp.post("/api/rules")
def create_rule():
    root, config, _ = _state()
    data = request.get_json(force=True, silent=True) or {}
    rule_dict = dict(data.get("rule") or {})
    rule_dict["id"] = _generate_rule_id(config)
    rule, problems = validate_rule_dict(rule_dict, source="<new>")
    if rule is None:
        return jsonify({"saved": False, "problems": [asdict(p) for p in problems]}), 400

    try:
        upsert_rule_file(config.rules.dir, rule_dict)
    except ValueError as exc:
        return jsonify({"saved": False, "error": str(exc)}), 400
    logger.info("创建规则 id=%s", rule.id)
    return jsonify({"saved": True, "id": rule.id, "problems": [asdict(p) for p in problems]})


@bp.put("/api/rules/<rule_id>")
def update_rule(rule_id: str):
    root, config, _ = _state()
    if not any(rule.id == rule_id for rule in load_rule_set(config.rules.dir).rules):
        return jsonify({"error": "规则不存在"}), 404
    data = request.get_json(force=True, silent=True) or {}
    rule_dict = dict(data.get("rule") or {})
    rule_dict["id"] = rule_id
    rule, problems = validate_rule_dict(rule_dict, source=rule_id)
    if rule is None:
        return jsonify({"saved": False, "problems": [asdict(p) for p in problems]}), 400

    try:
        upsert_rule_file(config.rules.dir, rule_dict)
    except ValueError as exc:
        return jsonify({"saved": False, "error": str(exc)}), 400
    logger.info("更新规则 id=%s", rule.id)
    return jsonify({"saved": True, "id": rule.id, "problems": [asdict(p) for p in problems]})


@bp.post("/api/validate")
def validate_rule():
    data = request.get_json(force=True, silent=True) or {}
    content = str(data.get("content", ""))
    name = str(data.get("name", "content.yaml"))
    problems = validate_rule_content(content, name)
    return jsonify(
        {
            "ok": not any(problem.level == "error" for problem in problems),
            "problems": [asdict(problem) for problem in problems],
        }
    )


@bp.get("/api/rules/<rule_id>")
def get_rule(rule_id: str):
    root, config, _ = _state()
    rule_set = load_rule_set(config.rules.dir)
    rule = next((item for item in rule_set.rules if item.id == rule_id), None)
    if rule is None:
        return jsonify({"error": "规则不存在"}), 404
    meta = read_rule_meta(Path(config.rules.dir) / rule.source)
    return jsonify({"rule": rule_to_dict(rule), "file": rule.source, **meta})


@bp.patch("/api/rules/<rule_id>/enabled")
def toggle_rule_enabled(rule_id: str):
    root, config, _ = _state()
    data = request.get_json(force=True, silent=True) or {}
    enabled = data.get("enabled")
    if not isinstance(enabled, bool):
        return jsonify({"error": "enabled 必须是布尔值"}), 400
    try:
        files = set_rule_enabled(config.rules.dir, rule_id, enabled)
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    logger.info("切换规则启用 id=%s enabled=%s", rule_id, enabled)
    return jsonify({"enabled": enabled, "files": files})


@bp.delete("/api/rules/<rule_id>")
def delete_rule(rule_id: str):
    root, config, _ = _state()
    try:
        result = soft_delete_rule(config.rules.dir, rule_id)
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    logger.info("软删除规则 id=%s 文件=%s", rule_id, ",".join(result["files"]))
    return jsonify(result)


@bp.post("/api/rules/restore-builtin")
def restore_all_builtin():
    root, config, _ = _state()
    defaults = builtin_rules_dir(root)
    if defaults is None:
        return jsonify({"error": "未找到内置规则基线"}), 404
    result = restore_all_builtin_rules(config.rules.dir, defaults)
    logger.info(
        "恢复全部内置规则 恢复=%s 跳过=%s",
        len(result["restored"]),
        len(result["skipped"]),
    )
    return jsonify(result)


@bp.post("/api/rules/<rule_id>/restore")
def restore_rule_default(rule_id: str):
    root, config, _ = _state()
    defaults = builtin_rules_dir(root)
    if defaults is None:
        return jsonify({"error": "未找到内置规则基线"}), 404
    try:
        name = restore_builtin_rule(config.rules.dir, rule_id, defaults)
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    logger.info("恢复内置规则 id=%s 文件=%s", rule_id, name)
    return jsonify({"restored": True, "file": name})


@bp.get("/api/trash")
def get_trash():
    root, config, _ = _state()
    return jsonify({"items": list_trash(config.rules.dir)})


@bp.post("/api/trash/<entry_id>/restore")
def restore_trash_entry(entry_id: str):
    root, config, _ = _state()
    try:
        files = restore_trash(config.rules.dir, entry_id)
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    except FileExistsError as exc:
        return jsonify({"error": str(exc)}), 409
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    logger.info("还原规则 entry=%s 文件=%s", entry_id, ",".join(files))
    return jsonify({"restored": True, "files": files})


@bp.delete("/api/trash/<entry_id>")
def purge_trash_entry(entry_id: str):
    root, config, _ = _state()
    try:
        purge_trash(config.rules.dir, entry_id)
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    logger.info("彻底删除规则 entry=%s", entry_id)
    return jsonify({"purged": True})


@bp.post("/api/try")
def try_run():
    root, config, _ = _state()
    data = request.get_json(force=True, silent=True) or {}
    sample = str(data.get("sample", ""))
    rule_dict = data.get("rule")
    rule = None
    problems = []
    if isinstance(rule_dict, dict):
        rule, problems = validate_rule_dict(rule_dict, source="<try>")
    else:
        rule_id = str(data.get("rule_id", ""))
        rule_set = load_rule_set(config.rules.dir)
        rule = next((item for item in rule_set.rules if item.id == rule_id), None)
    if rule is None:
        return jsonify({"hit": False, "problems": [asdict(p) for p in problems]}), 400

    parsed = parse_text(sample, file="sample.log", max_line_chars=config.scan.max_line_chars)
    finding = evaluate_rule(rule, "sample.log", parsed.records)
    if finding is None:
        return jsonify({"hit": False, "problems": [asdict(p) for p in problems]})
    return jsonify(
        {
            "hit": True,
            "count": finding.count,
            "first_line": finding.first_line,
            "approximate": finding.approximate,
            "evidence": [
                {
                    "line": item.line,
                    "timestamp": item.timestamp.strftime("%Y-%m-%d %H:%M:%S") if item.timestamp else None,
                    "text": item.text,
                }
                for item in finding.evidence
            ],
        }
    )


@bp.get("/api/browse")
def browse():
    root, config, _ = _state()
    base = config.scan.log_dir
    raw = request.args.get("path") or base or str(root)
    path = Path(raw).expanduser()
    if not path.is_dir():
        return jsonify({"error": f"目录不存在：{path}"}), 404
    if base and request.args.get("scope") != "any" and not _within(base, path):
        return jsonify({"error": "只能浏览常用目录及其子目录"}), 403
    entries = sorted(path.iterdir(), key=lambda item: item.name.lower())
    return jsonify(
        {
            "path": str(path.resolve()),
            "parent": str(path.resolve().parent),
            "dirs": [entry.name for entry in entries if entry.is_dir()],
            "files": [
                entry.name
                for entry in entries
                if entry.is_file() and entry.suffix.lower() in _SCAN_SUFFIXES
            ],
        }
    )


def _within(base: str, target: Path) -> bool:
    try:
        Path(target).resolve().relative_to(Path(base).resolve())
        return True
    except ValueError:
        return False


@bp.get("/api/settings")
def get_settings():
    _, config, _ = _state()
    return jsonify(
        {
            "log_dir": config.scan.log_dir,
            "log_dirs": list(config.scan.log_dirs),
            "keep_days": config.reports.keep_days,
            "scan_max_files": config.scan.max_files,
            "scan_max_total_gb": config.scan.max_total_gb,
        }
    )


@bp.post("/api/settings")
def save_settings():
    root, config, _ = _state()
    data = request.get_json(force=True, silent=True) or {}
    log_dir = data.get("log_dir")
    log_dirs = data.get("log_dirs")
    keep_days = data.get("keep_days")
    if log_dirs is not None:
        if not isinstance(log_dirs, list):
            return jsonify({"error": "常用目录必须是列表"}), 400
        cleaned: list[str] = []
        for item in log_dirs:
            text = str(item or "").strip()
            if not text:
                continue
            path = Path(text).expanduser()
            if not path.is_dir():
                return jsonify({"error": f"目录不存在：{text}"}), 400
            resolved = str(path.resolve())
            if resolved not in cleaned:
                cleaned.append(resolved)
        log_dirs = cleaned
    if log_dir is not None:
        log_dir = str(log_dir).strip()
        if log_dir:
            path = Path(log_dir).expanduser()
            if not path.is_dir():
                return jsonify({"error": f"目录不存在：{log_dir}"}), 400
            log_dir = str(path.resolve())
    if keep_days is not None:
        try:
            keep_days = max(0, int(keep_days))
        except (TypeError, ValueError):
            return jsonify({"error": "保留天数必须是整数"}), 400
    updated = update_settings(
        root, log_dir=log_dir, log_dirs=log_dirs, keep_days=keep_days
    )
    current_app.config["LOGSOP"]["config"] = updated
    return jsonify(
        {
            "log_dir": updated.scan.log_dir,
            "log_dirs": list(updated.scan.log_dirs),
            "keep_days": updated.reports.keep_days,
        }
    )


@bp.post("/api/upload")
def upload():
    root, config, _ = _state()
    files = request.files.getlist("files")
    if not files:
        return jsonify({"error": "没有收到文件"}), 400

    max_file = config.upload.max_file_mb * _MB
    max_total = config.upload.max_total_gb * _GB
    dest = Path(config.upload.dir) / time.strftime("%Y%m%d_%H%M%S")
    dest.mkdir(parents=True, exist_ok=True)

    total = 0
    saved: list[str] = []
    for upload_file in files:
        name = Path(upload_file.filename or "").name or "upload.bin"
        data = upload_file.read()
        if len(data) > max_file:
            return jsonify({"error": f"{name} 超过单文件上限 {config.upload.max_file_mb}MB"}), 413
        total += len(data)
        if total > max_total:
            return jsonify({"error": f"上传总量超过 {config.upload.max_total_gb}GB"}), 413
        target = _unique(dest / name)
        target.write_bytes(data)
        saved.append(str(target))
    return jsonify({"paths": saved, "dir": str(dest)})


@bp.post("/api/scan")
def scan():
    root, config, tasks = _state()
    data = request.get_json(force=True, silent=True) or {}

    paths = data.get("paths") or ([data["path"]] if data.get("path") else [])
    if not paths:
        return jsonify({"error": "请选择日志目录"}), 400
    allowed = list(config.scan.log_dirs)
    if config.scan.log_dir and config.scan.log_dir not in allowed:
        allowed.append(config.scan.log_dir)
    if config.upload.dir:
        allowed.append(config.upload.dir)
    if allowed:
        outside = [
            item
            for item in paths
            if not any(_within(base, Path(item)) for base in allowed)
        ]
        if outside:
            return jsonify(
                {"error": f"只能扫描常用目录或上传目录下的文件：{outside[0]}"}
            ), 400

    try:
        sources = discover(paths, max_total_bytes=config.scan.max_total_gb * _GB)
    except (FileNotFoundError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400
    if not sources:
        return jsonify({"error": "没有找到可扫描的文件"}), 400
    max_files = config.scan.max_files
    if max_files > 0 and len(sources) > max_files:
        return jsonify(
            {"error": f"本次扫描包含 {len(sources)} 个文件，超过上限 {max_files} 个，请缩小范围"}
        ), 400
    max_bytes = config.scan.max_total_gb * _GB
    if max_bytes > 0:
        total_bytes = sum(source.path.stat().st_size for source in sources)
        if total_bytes > max_bytes:
            return jsonify(
                {
                    "error": f"本次扫描文件总大小 {total_bytes / _GB:.2f}GB，超过上限 {config.scan.max_total_gb}GB，请缩小范围"
                }
            ), 400

    scope = sanitize_scope(
        str(data.get("name") or scope_from_paths(paths))
    )
    patterns = tuple(data.get("rules") or [])
    mask = bool(data.get("mask"))
    formats = data.get("formats") or ["md", "json"]

    def runner(state):
        started = time.perf_counter()
        rule_set = load_rule_set(config.rules.dir).filtered(
            patterns
        )
        state.total = len(sources)
        logger.info(
            "扫描开始 task=%s scope=%s 文件=%d 生效规则=%d",
            state.id,
            scope,
            len(sources),
            len(rule_set.effective()),
        )

        def progress(index: int, total: int, name: str) -> None:
            state.scanned = index
            state.total = total
            state.current = name

        use_case = ScanUseCase(rule_set=rule_set, config=config, mask=mask)
        result = use_case.run(sources, scope, progress=progress)
        doc = result_to_dict(result)
        outputs = write_reports(doc, config, list(dict.fromkeys([*formats, "html"])))
        state.findings = len(result.findings)
        severity = highest_severity(result.findings)
        state.severity = severity.value if severity else None
        state.reports = {path.suffix.lstrip("."): str(path) for path in outputs}
        try:
            purge_expired(config)
        except OSError:
            logger.warning("清理过期报告失败 task=%s", state.id, exc_info=True)
        logger.info(
            "扫描完成 task=%s 问题=%d 最高=%s 耗时=%.2fs",
            state.id,
            state.findings,
            state.severity or "-",
            time.perf_counter() - started,
        )
        logger.info("报告输出 task=%s %s", state.id, "、".join(str(path) for path in outputs))

    task_id = tasks.submit(runner, scope=scope)
    if task_id is None:
        return jsonify({"error": "已有扫描任务在运行，请稍后再试"}), 409
    logger.info(
        "接收扫描请求 scope=%s 文件=%d 格式=%s", scope, len(sources), ",".join(formats)
    )
    return jsonify({"task_id": task_id, "scope": scope}), 202


@bp.get("/api/tasks/<task_id>")
def task_status(task_id: str):
    _, _, tasks = _state()
    snapshot = tasks.snapshot(task_id)
    if snapshot is None:
        return jsonify({"error": "任务不存在"}), 404
    return jsonify(snapshot)


@bp.get("/api/reports/<task_id>/download")
def download(task_id: str):
    _, _, tasks = _state()
    state = tasks.get(task_id)
    if state is None:
        return jsonify({"error": "任务不存在"}), 404
    fmt = request.args.get("fmt", "md")
    path_text = state.reports.get(fmt)
    if not path_text or not Path(path_text).is_file():
        return jsonify({"error": "报告不存在"}), 404
    return send_file(Path(path_text), as_attachment=True, download_name=Path(path_text).name)


_VIEW_MIMES = {"html": "text/html", "md": "text/plain", "json": "text/plain"}


@bp.get("/api/reports/<task_id>/view")
def view_report(task_id: str):
    _, _, tasks = _state()
    state = tasks.get(task_id)
    if state is None:
        return jsonify({"error": "任务不存在"}), 404
    fmt = request.args.get("fmt", "html")
    path_text = state.reports.get(fmt)
    if not path_text or not Path(path_text).is_file():
        return jsonify({"error": "报告不存在"}), 404
    return send_file(
        Path(path_text),
        as_attachment=False,
        mimetype=_VIEW_MIMES.get(fmt, "text/plain"),
    )


@bp.get("/api/reports/history")
def report_history():
    _, config, _ = _state()
    base = Path(config.reports.dir)
    items: dict[str, dict] = {}
    if base.is_dir():
        for file in base.rglob("scan_*.*"):
            if not file.is_file() or file.suffix.lower() not in _REPORT_SUFFIXES:
                continue
            key = file.relative_to(base).with_suffix("").as_posix()
            item = items.setdefault(
                key,
                {"id": key, "generated_at": "", "scope": "", "findings": 0, "formats": []},
            )
            fmt = file.suffix.lstrip(".").lower()
            if fmt not in item["formats"]:
                item["formats"].append(fmt)
            if fmt != "json":
                continue
            try:
                doc = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            item["generated_at"] = str(doc.get("generated_at", ""))
            item["scope"] = str(doc.get("scope", ""))
            item["findings"] = int(doc.get("summary", {}).get("findings", 0))
    ordered = sorted(items.values(), key=lambda item: item["generated_at"], reverse=True)
    return jsonify({"items": ordered})


def _history_report(base: Path, name: str) -> Path:
    target = (base / name).resolve()
    if not target.is_relative_to(base.resolve()):
        raise ValueError("报告路径不合法")
    if target.suffix.lower() not in _REPORT_SUFFIXES:
        raise ValueError("报告格式不支持")
    if not target.is_file():
        raise FileNotFoundError(name)
    return target


@bp.get("/api/reports/history/file")
def history_file():
    _, config, _ = _state()
    name = request.args.get("name", "")
    try:
        target = _history_report(Path(config.reports.dir), name)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except FileNotFoundError:
        return jsonify({"error": "报告不存在"}), 404
    fmt = target.suffix.lstrip(".")
    inline = request.args.get("inline") == "1"
    return send_file(
        target,
        as_attachment=not inline,
        download_name=target.name,
        mimetype=_VIEW_MIMES.get(fmt, "text/plain"),
    )


@bp.get("/api/reports/history/zip")
def history_zip():
    _, config, _ = _state()
    base = Path(config.reports.dir)
    raw = request.args.get("names", "")
    names = [name.strip() for name in raw.split(",") if name.strip()]
    fmt = request.args.get("fmt", "md").lstrip(".").lower()
    if fmt not in {"md", "html", "json"}:
        return jsonify({"error": "打包格式不支持"}), 400
    buffer = io.BytesIO()
    included = 0
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in names:
            try:
                target = _history_report(base, f"{name}.{fmt}")
            except (ValueError, FileNotFoundError):
                continue
            archive.writestr(target.name, target.read_bytes())
            included += 1
    if included == 0:
        return jsonify({"error": "没有可打包的报告文件"}), 404
    buffer.seek(0)
    return send_file(
        buffer,
        as_attachment=True,
        download_name=f"logsop-reports-{time.strftime('%Y%m%d_%H%M%S')}.zip",
        mimetype="application/zip",
    )


@bp.delete("/api/reports/history")
def history_delete():
    _, config, _ = _state()
    base = Path(config.reports.dir)
    raw = request.args.get("names") or request.args.get("name", "")
    names = [name.strip() for name in raw.split(",") if name.strip()]
    removed = 0
    missing: list[str] = []
    for name in names:
        found = 0
        for suffix in sorted(_REPORT_SUFFIXES):
            try:
                target = _history_report(base, f"{name}{suffix}")
            except (ValueError, FileNotFoundError):
                continue
            try:
                target.unlink()
                found += 1
                removed += 1
            except OSError:
                continue
        if found == 0:
            missing.append(name)
    if removed == 0:
        return jsonify({"error": "报告不存在", "missing": missing}), 404
    return jsonify({"removed": removed, "missing": missing})


@bp.post("/api/rules/import")
def import_rules():
    root, config, _ = _state()
    if request.content_length and request.content_length > _IMPORT_MAX_TOTAL:
        return jsonify({"error": "单次导入请求超过 200MB 限制"}), 413
    if not _IMPORT_LOCK.acquire(blocking=False):
        return jsonify({"error": "已有导入正在进行，请稍后再试"}), 409
    try:
        return _do_import(root, config)
    finally:
        _IMPORT_LOCK.release()


def _do_import(root, config):
    uploads = request.files.getlist("files") or request.files.getlist("file")
    uploads = [item for item in uploads if item and item.filename]
    if not uploads:
        return jsonify({"error": "没有收到文件"}), 400
    if len(uploads) > _IMPORT_MAX_FILES:
        return jsonify({"error": f"单次最多导入 {_IMPORT_MAX_FILES} 个文件"}), 400

    strategy = request.form.get("strategy", "skip")
    added: list[str] = []
    skipped: list[dict] = []
    failed: list[dict] = []
    per_file: list[dict] = []

    for upload in uploads:
        name = Path(upload.filename or "").name
        payload = upload.read()
        if len(payload) > _IMPORT_MAX_BYTES:
            failed.append({"id": name, "reason": "文件超过 20MB 限制"})
            per_file.append({"name": name, "added": 0, "skipped": 0, "failed": 1})
            continue
        try:
            result = import_package(
                payload,
                name,
                rules_dir=config.rules.dir,
                sample_root=_sample_root(root),
                strategy=strategy,
            )
        except (ValueError, zipfile.BadZipFile) as exc:
            failed.append({"id": name, "reason": str(exc)})
            per_file.append({"name": name, "added": 0, "skipped": 0, "failed": 1})
            continue
        added.extend(result["added"])
        skipped.extend(result["skipped"])
        failed.extend(result["failed"])
        per_file.append(
            {
                "name": name,
                "added": len(result["added"]),
                "skipped": len(result["skipped"]),
                "failed": len(result["failed"]),
            }
        )

    logger.info(
        "导入规则 文件=%d added=%d skipped=%d failed=%d",
        len(uploads),
        len(added),
        len(skipped),
        len(failed),
    )
    return jsonify({"added": added, "skipped": skipped, "failed": failed, "files": per_file})


@bp.get("/api/rules/export")
def export_rules():
    root, config, _ = _state()
    ids = [item for item in request.args.get("ids", "").split(",") if item.strip()]
    try:
        name, payload = export_package(ids, rules_dir=config.rules.dir, sample_root=_sample_root(root))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    logger.info("导出规则 ids=%s", ",".join(ids) or "all")
    from io import BytesIO

    return send_file(
        BytesIO(payload),
        as_attachment=True,
        download_name=name,
        mimetype="application/octet-stream",
    )


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    counter = 2
    while True:
        candidate = path.with_name(f"{path.stem}_{counter}{path.suffix}")
        if not candidate.exists():
            return candidate
        counter += 1
