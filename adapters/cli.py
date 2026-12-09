"""命令行入口：scan / validate / report / ui。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from bin.version import __version__

from application.scan import ScanUseCase, highest_severity

from .logging_setup import setup_logging
from .reporting.json_report import result_to_dict
from .reporting.naming import sanitize_scope, scope_from_paths
from .reporting.report_store import render_document, write_reports
from .sources.local import discover
from .storage.bootstrap import ensure_runtime
from .storage.config_store import default_root, load_config
from .storage.retention import purge_expired
from .storage.rules_store import load_rule_set

from .web.app import run_ui

_EXIT_BY_SEVERITY = {"critical": 2, "high": 1}


def _force_utf8_console() -> None:
    """Windows 控制台统一按 UTF-8 输出，避免 exe 在 cp936 环境下中文乱码。"""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            ctypes.windll.kernel32.SetConsoleCP(65001)
        except Exception:
            pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv: list[str] | None = None) -> int:
    _force_utf8_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        # 无子命令时默认启动 Web UI，便于双击 exe 直接使用
        args = parser.parse_args(["ui"])
    ensure_runtime(default_root())
    handler = {
        "scan": _cmd_scan,
        "validate": _cmd_validate,
        "report": _cmd_report,
        "ui": _cmd_ui,
    }[args.command]
    return handler(args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="logsop",
        description="日志 SOP 巡检器：按规则扫描日志，输出业务可读的问题报告。",
    )
    parser.add_argument("--version", action="version", version=f"logsop {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    scan = subparsers.add_parser("scan", help="扫描日志并生成报告")
    scan.add_argument("paths", nargs="*", help="日志文件或目录，可多个")
    scan.add_argument("--rules", help="规则 id 过滤，逗号分隔，如 db.*,app.*")
    scan.add_argument("--rules-dir", help="规则目录，默认取配置文件里的 rules.dir")
    scan.add_argument("--name", help="报告文件名中的范围名，默认按路径推断")
    scan.add_argument("--ascii-name", action="store_true", help="范围名只保留 ASCII 字符")
    scan.add_argument("--mask", action="store_true", help="对 IPv4 与邮箱脱敏")
    scan.add_argument("--format", default="md", help="报告格式，逗号分隔：md,json,html")

    validate = subparsers.add_parser("validate", help="校验规则文件")
    validate.add_argument("--rules", help="规则 id 过滤，逗号分隔")
    validate.add_argument("--rules-dir", help="规则目录，默认取配置文件里的 rules.dir")

    report = subparsers.add_parser("report", help="把已保存的 JSON 报告重新渲染")
    report.add_argument("source", help="scan 生成的 .json 报告路径")
    report.add_argument("--format", default="md", help="输出格式：md,html,json")
    report.add_argument("--out", help="输出文件路径，缺省打印到标准输出")

    subparsers.add_parser("ui", help="启动本地 Web UI")

    ui = subparsers.choices["ui"]
    ui.add_argument("--host", help="监听地址，默认取配置文件")
    ui.add_argument("--port", type=int, help="监听端口，0 表示随机端口")
    ui.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")

    return parser


def _cmd_scan(args: argparse.Namespace) -> int:
    root = default_root()
    config = load_config(root)
    logger = setup_logging(
        root,
        level=config.log.level,
        max_bytes=config.log.max_bytes,
        backups=config.log.backups,
    )
    purge_expired(config)

    scan_paths = list(args.paths)
    if not scan_paths:
        print("错误：请提供日志路径。", file=sys.stderr)
        return 2

    try:
        sources = discover(scan_paths)
    except (FileNotFoundError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if not sources:
        print("错误：没有找到可扫描的文件。", file=sys.stderr)
        return 2

    sample_root = root / "tests" / "cases" / "rules"
    rules_dir = args.rules_dir or config.rules.dir
    patterns = _split_patterns(args.rules) or config.rules.include
    rule_set = load_rule_set(rules_dir, sample_root=sample_root).filtered(patterns)
    _report_rule_problems(rule_set.problems, logger)
    if not rule_set.rules:
        print(f"错误：规则目录 {rules_dir} 下没有可用规则。", file=sys.stderr)
        return 2

    scope = args.name or scope_from_paths(scan_paths)
    scope = sanitize_scope(scope, ascii_only=args.ascii_name)

    formats = [item.strip() for item in args.format.split(",") if item.strip()]
    try:
        use_case = ScanUseCase(
            rule_set=rule_set,
            config=config,
            mask=args.mask,
        )
        result = use_case.run(sources, scope)
        doc = result_to_dict(result)
        outputs = write_reports(doc, config, formats)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    severity = highest_severity(result.findings)
    print(
        f"扫描完成：{len(result.files)} 个文件，{len(result.findings)} 条问题"
        + (f"（最高 {severity.value}）" if severity else "")
    )
    for path in outputs:
        print(f"报告：{path}")
    logger.info(
        "扫描完成 scope=%s files=%d findings=%d", scope, len(result.files), len(result.findings)
    )
    return _EXIT_BY_SEVERITY.get(severity.value if severity else "", 0)


def _cmd_validate(args: argparse.Namespace) -> int:
    root = default_root()
    config = load_config(root)
    setup_logging(
        root,
        level=config.log.level,
        max_bytes=config.log.max_bytes,
        backups=config.log.backups,
    )
    rules_dir = args.rules_dir or config.rules.dir
    patterns = _split_patterns(args.rules) or config.rules.include
    rule_set = load_rule_set(
        rules_dir, sample_root=root / "tests" / "cases" / "rules"
    ).filtered(patterns)

    print(f"规则目录：{rules_dir}")
    print(f"规则文件：{'、'.join(rule_set.files) or '无'}")
    print(f"规则总数：{len(rule_set.rules)}，生效：{len(rule_set.effective())}")
    print("")

    for rule in rule_set.rules:
        flags = []
        if not rule.enabled:
            flags.append("disabled")
        suffix = f"（{'、'.join(flags)}）" if flags else ""
        print(f"  [{rule.severity.value}] {rule.id} — {rule.title}{suffix}")

    inactive = rule_set.inactive()
    if inactive:
        print("")
        print("未生效规则：")
        for rule_id, reason in inactive:
            print(f"  {rule_id}：{reason}")

    if rule_set.problems:
        print("")
        print("问题清单：")
        for problem in rule_set.problems:
            target = f"{problem.rule_id}.{problem.field}" if problem.rule_id and problem.field else (
                problem.rule_id or problem.field or "文件"
            )
            print(f"  [{problem.level}] {target}：{problem.message}")

    has_error = any(problem.level == "error" for problem in rule_set.problems)
    return 1 if has_error else 0


def _cmd_report(args: argparse.Namespace) -> int:
    source = Path(args.source)
    if not source.is_file():
        print(f"错误：文件不存在：{source}", file=sys.stderr)
        return 2
    try:
        doc = json.loads(source.read_text(encoding="utf-8"))
        content = render_document(doc, args.format)
    except (ValueError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    if args.out:
        Path(args.out).write_text(content, encoding="utf-8")
        print(f"已写入：{args.out}")
    else:
        print(content)
    return 0


def _cmd_ui(args: argparse.Namespace) -> int:
    root = default_root()
    config = load_config(root)
    setup_logging(
        root,
        level=config.log.level,
        max_bytes=config.log.max_bytes,
        backups=config.log.backups,
    )
    purge_expired(config)
    run_ui(config, host=args.host, port=args.port, no_browser=args.no_browser)
    return 0


def _report_rule_problems(problems, logger) -> None:
    for problem in problems:
        level = "error" if problem.level == "error" else "warning"
        message = f"{problem.rule_id or '文件'}.{problem.field or ''}：{problem.message}".strip("：")
        print(f"规则提示[{problem.level}] {message}", file=sys.stderr)
        logger.warning("规则问题 level=%s %s", level, message)


def _split_patterns(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(item.strip() for item in value.split(",") if item.strip())


if __name__ == "__main__":
    raise SystemExit(main())
