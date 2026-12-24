"""给阻塞的 GIS 工具提供 MCP 进度通知与按请求取消。"""

from __future__ import annotations

import asyncio
import subprocess
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from typing import Any


class Job:
    def __init__(self):
        self.lock = threading.Lock()
        self.cancelled = False
        self.process: subprocess.Popen | None = None
        self.stage = "准备请求"

    def cancel(self):
        with self.lock:
            self.cancelled = True
            if self.process is not None:
                self.process.kill()


_job: ContextVar[Job | None] = ContextVar("arcgis_job", default=None)


@contextmanager
def track_process(process: subprocess.Popen):
    job = _job.get()
    if job is None:
        yield
        return
    with job.lock:
        if job.cancelled:
            process.kill()
            raise InterruptedError("请求已取消")
        job.process = process
        job.stage = "正在运行 ArcGIS Python"
    try:
        yield
    finally:
        with job.lock:
            job.process = None
            job.stage = "整理结果"


def progress_tool(server):
    """保留原函数供内部调用，仅将异步包装注册为 MCP 工具。"""

    def register(fn):
        @wraps(fn)
        async def invoke(**kwargs: Any):
            context = server.get_context()
            start = time.monotonic()
            job = Job()
            await context.report_progress(0, message=f"{fn.__name__} 开始")
            token = _job.set(job)
            try:
                task = asyncio.create_task(asyncio.to_thread(fn, **kwargs))
                while not task.done():
                    await asyncio.wait({task}, timeout=5)
                    if not task.done():
                        elapsed = time.monotonic() - start
                        await context.report_progress(
                            elapsed, message=f"{job.stage}，已用 {elapsed:.0f} 秒"
                        )
                result = task.result()
            except asyncio.CancelledError:
                job.cancel()
                raise
            finally:
                _job.reset(token)
            elapsed = time.monotonic() - start
            await context.report_progress(
                elapsed,
                message=f"{fn.__name__} 结束，状态 {result['status']}，耗时 {elapsed:.2f} 秒",
            )
            return result

        server.tool()(invoke)
        return fn

    return register
