"""Web 应用工厂与启动入口。"""

from __future__ import annotations

import logging
import secrets
import socket
import time
import webbrowser
from pathlib import Path

from flask import Flask, g, jsonify, request

from application.config import AppConfig
from bin.version import __version__

from ..logging_setup import setup_logging
from .tasks import TaskManager

_PUBLIC_PATHS = {"/api/health"}


def create_app(config: AppConfig, *, token: str | None = None) -> Flask:
    app = Flask(__name__, static_folder="static", static_url_path="/static")
    app.config["LOGSOP"] = {
        "root": Path(config.root),
        "config": config,
        "token": token or secrets.token_urlsafe(24),
        "tasks": TaskManager(),
        "version": __version__,
    }

    from .api import bp

    app.register_blueprint(bp)

    setup_logging(
        Path(config.root),
        level=config.log.level,
        max_bytes=config.log.max_bytes,
        backups=config.log.backups,
    )
    logger = logging.getLogger("logsop")

    @app.before_request
    def _start_timer():
        g._started_at = time.perf_counter()

    @app.before_request
    def _check_token():
        if not request.path.startswith("/api/") or request.path in _PUBLIC_PATHS:
            return None
        provided = request.headers.get("X-Logsop-Token") or request.args.get("token")
        if provided != app.config["LOGSOP"]["token"]:
            return jsonify({"error": "无效的访问令牌"}), 401
        return None

    @app.after_request
    def _log_request(response):
        started = getattr(g, "_started_at", None)
        elapsed = (time.perf_counter() - started) * 1000 if started else 0.0
        level = logging.WARNING if response.status_code >= 400 else logging.INFO
        logger.log(
            level,
            "HTTP %s %s -> %s %.1fms",
            request.method,
            request.path,
            response.status_code,
            elapsed,
        )
        return response

    @app.get("/")
    def index():
        html = (Path(__file__).parent / "static" / "index.html").read_text(encoding="utf-8")
        return html.replace("__LOGSOP_TOKEN__", app.config["LOGSOP"]["token"])

    return app


def run_ui(
    config: AppConfig,
    *,
    host: str | None = None,
    port: int | None = None,
    no_browser: bool = False,
) -> None:
    host = host or config.web.host or "127.0.0.1"
    port = config.web.port if port is None else port
    app = create_app(config)
    if not port:
        port = _free_port(host)

    url = f"http://{host}:{port}/"
    print(f"logsop Web UI 已启动：{url}")
    print("按 Ctrl+C 停止服务。")
    if not no_browser:
        webbrowser.open(url)
    app.run(host=host, port=port, debug=False, use_reloader=False)


def _free_port(host: str) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return sock.getsockname()[1]
