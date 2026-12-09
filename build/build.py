"""跨平台构建脚本：清理 → 依赖 → 测试 → 打包 → 冒烟 → zip + sha256。

用法：python build/build.py [--python 3.12] [--skip-tests] [--skip-smoke] [--rules builtin|all|both]
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv-build"
DIST = ROOT / "dist"
WORK = ROOT / "build" / "tmp"
LOCK_REQ = ROOT / "build" / "requirements.lock.txt"
IS_WINDOWS = sys.platform == "win32"
EXE_NAME = "logsop.exe" if IS_WINDOWS else "logsop"


def step(text: str) -> None:
    print(f"==> {text}", flush=True)


def run(args: list[str], *, cwd: Path = ROOT) -> None:
    print("$ " + " ".join(args), flush=True)
    completed = subprocess.run(args, cwd=cwd)
    if completed.returncode != 0:
        raise SystemExit(f"命令失败（{completed.returncode}）：{' '.join(args)}")


def ensure_lock_synced(uv: str) -> None:
    """lock 与 pyproject.toml 不一致时提前失败，避免 uv export --frozen 抛堆栈。"""
    completed = subprocess.run(
        [uv, "lock", "--check"], cwd=ROOT, capture_output=True, text=True
    )
    if completed.returncode == 0:
        return
    detail = (completed.stderr or completed.stdout).strip()
    raise SystemExit(
        "uv.lock 与 pyproject.toml 不一致，请先执行 uv lock 后再打包"
        + (f"\n{detail}" if detail else "")
    )


def assert_dist_free() -> None:
    """构建前确认旧 exe 未被运行中的实例占用，避免 PyInstaller 删除失败。"""
    exe = DIST / EXE_NAME
    if not exe.exists():
        return
    try:
        with exe.open("ab"):
            pass
    except PermissionError:
        raise SystemExit(
            f"{exe} 正在被占用，请先结束 logsop 进程（或关闭对应窗口）后重试"
        )


def stop_process_tree(process: subprocess.Popen) -> None:
    """结束进程树：onefile 模式下真正持有 exe 的是引导器之外的子进程。"""
    if IS_WINDOWS:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            capture_output=True,
        )
    else:
        # 冒烟实例以独立会话启动，按进程组整组结束，避免子进程残留
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGTERM)
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        if IS_WINDOWS:
            process.kill()
        else:
            try:
                os.killpg(os.getpgid(process.pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.wait(timeout=5)


def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")


def uv_executable() -> str:
    """定位 uv：优先 PATH，其次常见安装目录，避免依赖环境变量刷新。"""
    found = shutil.which("uv")
    if found:
        return found
    name = "uv.exe" if IS_WINDOWS else "uv"
    candidates = [
        Path.home() / ".local" / "bin" / name,
        Path.home() / ".cargo" / "bin" / name,
    ]
    if IS_WINDOWS:
        candidates.append(Path.home() / "AppData" / "Roaming" / "uv" / "bin" / name)
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    raise SystemExit("未找到 uv 可执行文件：请安装 uv 或将其所在目录加入 PATH")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--python", default="3.12")
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument(
        "--skip-smoke",
        action="store_true",
        help="跳过 UI 冒烟（--version 与规则校验仍会执行）",
    )
    parser.add_argument(
        "--rules",
        choices=("builtin", "all", "both"),
        default="builtin",
        help="打包规则模式：builtin 只带内置基线（默认），all 带运行目录（含自定义），both 两个包都出",
    )
    options = parser.parse_args()
    modes = ["builtin", "all"] if options.rules == "both" else [options.rules]

    step("清理构建产物")
    assert_dist_free()
    for path in (DIST, WORK, ROOT / "logsop.spec"):
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        elif path.exists():
            path.unlink()

    step("准备构建虚拟环境")
    python = venv_python()
    uv = uv_executable()
    ensure_lock_synced(uv)
    if not python.exists():
        run([uv, "venv", "--python", options.python, str(VENV)])
    # 构建依赖按 uv.lock 精确导出（含 dev 组，供 pytest 使用）
    run(
        [
            uv,
            "export",
            "--frozen",
            "--no-emit-project",
            "--format",
            "requirements.txt",
            "-o",
            str(LOCK_REQ),
        ]
    )
    run([uv, "pip", "install", "--python", str(python), "-r", str(LOCK_REQ)])
    run([uv, "pip", "install", "--python", str(python), "-r", "build/requirements.txt"])

    if not options.skip_tests:
        step("运行测试")
        run([str(python), "-m", "pytest"])

    step("检查默认资源 defaults/")
    defaults = ROOT / "defaults"
    (defaults / "rules").mkdir(parents=True, exist_ok=True)
    config_source = ROOT / "config" / "logsop.config.yaml"
    if config_source.is_file():
        shutil.copy2(config_source, defaults / "config.sample.yaml")

    version = subprocess.run(
        [
            str(python),
            "-c",
            "import sys; sys.path.insert(0, 'bin'); from version import __version__; print(__version__)",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    step(f"版本 {version}")

    version_args: list[str] = []
    if IS_WINDOWS:
        version_rc = ROOT / "build" / "version.rc"
        parts = (version.split(".") + ["0", "0", "0", "0"])[:4]
        version_tuple = ", ".join(parts)
        version_rc.write_text(
            "VSVersionInfo(\n"
            f"  ffi=FixedFileInfo(filevers=({version_tuple}), prodvers=({version_tuple})),\n"
            "  kids=[StringFileInfo([StringTable('040904B0', ["
            "StringStruct('ProductName', 'logsop'), "
            f"StringStruct('FileVersion', '{version}'), "
            f"StringStruct('ProductVersion', '{version}')"
            "])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])]\n"
            ")\n",
            encoding="ascii",
        )
        version_args = ["--version-file", "build/version.rc"]

    add_data = [
        "--add-data",
        f"adapters/web/static{_sep()}adapters/web/static",
        "--add-data",
        f"templates{_sep()}templates",
        "--add-data",
        f"defaults{_sep()}defaults",
    ]
    icon_args: list[str] = []
    icon = ROOT / "build" / ("app.ico" if IS_WINDOWS else "app.png")
    if icon.is_file():
        icon_args = ["--icon", str(icon.relative_to(ROOT))]

    step("PyInstaller onefile")
    run(
        [
            str(python),
            "-m",
            "PyInstaller",
            "bin/logsop.py",
            "--name",
            "logsop",
            "--onefile",
            "--noconfirm",
            "--clean",
            "--console",
            *version_args,
            *icon_args,
            *add_data,
            "--distpath",
            str(DIST),
            "--workpath",
            str(WORK),
        ]
    )

    step("PyInstaller onedir（兜底）")
    run(
        [
            str(python),
            "-m",
            "PyInstaller",
            "bin/logsop.py",
            "--name",
            "logsop",
            "--onedir",
            "--noconfirm",
            "--clean",
            "--console",
            *icon_args,
            *add_data,
            "--distpath",
            str(DIST / "onedir"),
            "--workpath",
            str(WORK / "onedir"),
        ]
    )

    step("冒烟测试")
    executable = DIST / EXE_NAME
    reported = subprocess.run(
        [str(executable), "--version"], capture_output=True, text=True, check=True
    ).stdout.strip()
    if reported != f"logsop {version}":
        raise SystemExit(f"版本冒烟失败：{reported}")
    run([str(executable), "validate", "--rules-dir", "defaults/rules"])
    if "all" in modes:
        run([str(executable), "validate", "--rules-dir", "rules"])
    if options.skip_smoke:
        step("跳过 UI 冒烟")
    else:
        smoke_ui(executable)

    step("打包 zip")
    if "all" in modes:
        if not (ROOT / "rules").is_dir():
            raise SystemExit("未找到 rules/ 运行目录，无法按 --rules all 打包")
        extra = sorted(_rule_file_names(ROOT / "rules") - _rule_file_names(defaults / "rules"))
        detail = f"：{', '.join(extra)}" if extra else ""
        step(f"检测到 {len(extra)} 条用户自定义规则{detail}")

    suffix = "win64" if IS_WINDOWS else "macos" if sys.platform == "darwin" else "linux64"
    archives = [
        _package_archive(version, suffix, mode, executable, defaults) for mode in modes
    ]

    step("生成 sha256")
    lines = [f"{_sha256(archive)}  {archive.name}" for archive in archives]
    lines.append(f"{_sha256(executable)}  {EXE_NAME}")
    (DIST / "sha256.txt").write_text("\n".join(lines) + "\n", encoding="ascii")
    for archive in archives:
        step(f"完成：{archive}")
    return 0


def wait_for_health(port: int, timeout: float = 15.0) -> None:
    """轮询健康检查，服务就绪即返回，比固定 sleep 更快也更稳。"""
    deadline = time.monotonic() + timeout
    last_error = "无响应"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/health", timeout=2
            ) as response:
                if response.status == 200:
                    return
                last_error = f"HTTP {response.status}"
        except OSError as exc:
            last_error = str(exc)
        time.sleep(0.5)
    raise SystemExit(f"UI 冒烟失败：{last_error}")


def smoke_ui(executable: Path, port: int = 18765) -> None:
    """启动打包后的 exe，验证 UI 能真正提供服务后回收进程。"""
    with tempfile.TemporaryDirectory(prefix="logsop-smoke-") as smoke_root:
        smoke_env = dict(os.environ)
        # 冒烟实例的配置/规则写到临时目录，避免污染 dist
        smoke_env["LOGSOP_ROOT"] = smoke_root
        session_kwargs: dict = {}
        if not IS_WINDOWS:
            # POSIX 下让子进程自成进程组，便于整组回收
            session_kwargs["start_new_session"] = True
        server = subprocess.Popen(
            [str(executable), "ui", "--no-browser", "--port", str(port)],
            cwd=ROOT,
            env=smoke_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **session_kwargs,
        )
        try:
            wait_for_health(port)
        finally:
            stop_process_tree(server)


def _rule_file_names(path: Path) -> set[str]:
    if not path.is_dir():
        return set()
    return {item.name for item in path.glob("*.yaml") if item.is_file()}


def _package_archive(
    version: str, suffix: str, mode: str, executable: Path, defaults: Path
) -> Path:
    package = DIST / f"package-{mode}"
    if package.is_dir():
        shutil.rmtree(package, ignore_errors=True)
    package.mkdir(parents=True, exist_ok=True)
    shutil.copy2(executable, package / EXE_NAME)
    shutil.copytree(defaults, package / "defaults", dirs_exist_ok=True)
    if mode == "all":
        shutil.copytree(ROOT / "rules", package / "rules", dirs_exist_ok=True)
    name = f"logsop-{version}-{suffix}" + ("" if mode == "builtin" else "-custom") + ".zip"
    archive = DIST / name
    if archive.exists():
        archive.unlink()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for item in package.rglob("*"):
            if item.is_file():
                bundle.write(item, item.relative_to(package))
    return archive


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sep() -> str:
    return ";" if IS_WINDOWS else ":"


if __name__ == "__main__":
    raise SystemExit(main())
