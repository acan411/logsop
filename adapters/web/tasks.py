"""Web 扫描任务管理：内存态、单任务。"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable

logger = logging.getLogger("logsop")


@dataclass
class TaskState:
    id: str
    status: str = "queued"
    total: int = 0
    scanned: int = 0
    current: str = ""
    findings: int = 0
    severity: str | None = None
    scope: str = ""
    message: str = ""
    reports: dict[str, str] = field(default_factory=dict)


class TaskManager:
    def __init__(self) -> None:
        self._tasks: dict[str, TaskState] = {}
        self._lock = threading.Lock()
        self._active: str | None = None

    def submit(self, runner: Callable[[TaskState], None], *, scope: str = "") -> str | None:
        with self._lock:
            if self._active:
                active = self._tasks.get(self._active)
                if active is not None and active.status in ("queued", "running"):
                    return None
            task_id = uuid.uuid4().hex[:12]
            state = TaskState(id=task_id, scope=scope)
            self._tasks[task_id] = state
            self._active = task_id

        logger.info("任务提交 task=%s scope=%s", task_id, scope)
        thread = threading.Thread(target=self._run, args=(task_id, runner), daemon=True)
        thread.start()
        return task_id

    def get(self, task_id: str) -> TaskState | None:
        return self._tasks.get(task_id)

    def snapshot(self, task_id: str) -> dict | None:
        state = self._tasks.get(task_id)
        if state is None:
            return None
        return {
            "id": state.id,
            "status": state.status,
            "total": state.total,
            "scanned": state.scanned,
            "current": state.current,
            "findings": state.findings,
            "severity": state.severity,
            "scope": state.scope,
            "message": state.message,
            "reports": dict(state.reports),
        }

    def _run(self, task_id: str, runner: Callable[[TaskState], None]) -> None:
        state = self._tasks[task_id]
        state.status = "running"
        started = time.perf_counter()
        logger.info("任务开始 task=%s", task_id)
        try:
            runner(state)
            state.status = "done"
            logger.info(
                "任务完成 task=%s 文件=%d 问题=%d 最高=%s 耗时=%.2fs",
                task_id,
                state.scanned,
                state.findings,
                state.severity or "-",
                time.perf_counter() - started,
            )
        except Exception as exc:  # noqa: BLE001 - 任务失败需回传给前端
            state.status = "failed"
            state.message = str(exc)
            logger.exception("任务失败 task=%s", task_id)
        finally:
            with self._lock:
                if self._active == task_id:
                    self._active = None
