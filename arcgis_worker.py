"""串行复用受信任的内置工具进程。自定义脚本始终单独启动。"""

from __future__ import annotations

import atexit
import json
import subprocess
import threading
import time
from pathlib import Path

from arcgis_progress import track_process
from arcgis_runtime_utils import (
    build_arcgis_subprocess_env,
    create_temp_workspace,
    remove_tree,
    resolve_temp_root,
)


class ArcPyWorker:
    def __init__(self, idle_seconds: float = 120):
        self.idle_seconds = idle_seconds
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._root: Path | None = None
        self._timer: threading.Timer | None = None

    def _stop(self) -> None:
        if self._timer:
            self._timer.cancel()
            self._timer = None
        if self._process:
            process = self._process
            self._process = None
            if process.poll() is None:
                process.kill()
            process.wait()
            process.stdin.close()
        if self._root:
            remove_tree(self._root)
            self._root = None

    def close(self) -> None:
        with self._lock:
            self._stop()

    def _expire(self) -> None:
        with self._lock:
            if self._timer is threading.current_thread():
                self._stop()

    def _start(self, python: str, runner: Path) -> subprocess.Popen:
        self._root = create_temp_workspace("arcgis-worker-", resolve_temp_root())
        self._process = subprocess.Popen(  # noqa: S603
            [python, str(runner), "--worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=self._root,
            env=build_arcgis_subprocess_env(local_appdata_root=self._root / "localappdata"),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return self._process

    def run(self, python: str, runner: Path, payload: Path, result: Path, timeout: float):
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            try:
                proc = self._process
                if not proc or proc.poll() is not None or proc.args[0] != python:
                    self._stop()
                    proc = self._start(python, runner)

                with track_process(proc):
                    # 管道只发送请求路径，结果原子写入，避免 ArcPy 的控制台输出干扰协议。
                    request = json.dumps([str(payload), str(result)]) + "\n"
                    proc.stdin.write(request.encode("ascii"))
                    proc.stdin.flush()
                    deadline = time.monotonic() + timeout
                    delay = 0.002
                    while not result.exists():
                        if proc.poll() is not None:
                            raise BrokenPipeError(f"ArcPy 进程退出，退出码 {proc.returncode}")
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise subprocess.TimeoutExpired(proc.args, timeout)
                        time.sleep(min(delay, remaining))
                        delay = min(delay * 2, 0.05)
                response = json.loads(result.read_text(encoding="utf-8"))
                if response["status"] != "success":
                    self._stop()
                    return response
                self._timer = threading.Timer(self.idle_seconds, self._expire)
                self._timer.daemon = True
                self._timer.start()
                return response
            except BaseException:
                # 对写操作不能自动重试，避免执行两次。
                self._stop()
                raise


worker = ArcPyWorker()
atexit.register(worker.close)
