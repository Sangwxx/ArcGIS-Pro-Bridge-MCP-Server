"""在独立的 ArcGIS Python 进程中接收请求并写回结果，仅依赖标准库和 ArcPy。"""

from __future__ import annotations

import contextlib
import gc
import io
import json
import os
import sys
import traceback
from pathlib import Path


def execute(payload_path: Path) -> dict:
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    code = payload["code"]
    workspace = payload.get("workspace")
    project_path = payload.get("project_path")
    open_current_project = payload.get("open_current_project", False)
    require_arcpy = payload.get("require_arcpy", True)

    stdout_buffer = io.StringIO()
    stderr_buffer = io.StringIO()
    namespace = {
        "__name__": "__main__",
        "__file__": str(payload_path.with_name("user_code.py")),
    }
    namespace["__arcgis_mcp_result__"] = None

    def set_result(value):
        namespace["__arcgis_mcp_result__"] = value

    namespace["set_result"] = set_result
    error = None
    status = "success"

    try:
        arcpy = None
        if require_arcpy:
            import arcpy  # type: ignore

            namespace["arcpy"] = arcpy
            if workspace:
                arcpy.env.workspace = workspace

            def open_project(path=None):
                target = path or project_path or "CURRENT"
                return arcpy.mp.ArcGISProject(target)

            namespace["open_project"] = open_project

            if project_path:
                namespace["arcgis_project"] = arcpy.mp.ArcGISProject(project_path)
            elif open_current_project:
                namespace["arcgis_project"] = arcpy.mp.ArcGISProject("CURRENT")

        os.environ["ARCGIS_MCP_WORKSPACE"] = workspace or ""
        os.environ["ARCGIS_MCP_PROJECT_PATH"] = project_path or ""

        with (
            contextlib.redirect_stdout(stdout_buffer),
            contextlib.redirect_stderr(stderr_buffer),
        ):
            exec(compile(code, namespace["__file__"], "exec"), namespace)  # noqa: S102
    except Exception as exc:  # noqa: BLE001
        status = "error"
        error = {
            "type": exc.__class__.__name__,
            "message": str(exc),
            "traceback": traceback.format_exc(),
        }

    result = {
        "status": status,
        "stdout": stdout_buffer.getvalue(),
        "stderr": stderr_buffer.getvalue(),
        "data": namespace.get("__arcgis_mcp_result__"),
        "error": error,
        "workspace": workspace,
        "project_path": project_path,
    }
    namespace.clear()
    return result


def run(payload_path: Path, result_path: Path, *, reuse: bool) -> int:
    root = Path.cwd()
    os.chdir(payload_path.parent)
    try:
        result = execute(payload_path)
    finally:
        os.chdir(root)
    if reuse and result["status"] == "success" and "arcpy" in sys.modules:
        import arcpy

        arcpy.ResetEnvironments()
        gc.collect()
        arcpy.management.ClearWorkspaceCache()
    temp = result_path.with_suffix(".tmp")
    temp.write_text(json.dumps(result, ensure_ascii=False, default=str), encoding="utf-8")
    temp.replace(result_path)
    return 0 if result["status"] == "success" else 1


def main() -> int:
    if sys.argv[1] != "--worker":
        return run(Path(sys.argv[1]), Path(sys.argv[2]), reuse=False)
    for line in sys.stdin.buffer:
        payload, result = json.loads(line)
        status = run(Path(payload), Path(result), reuse=True)
        if status:
            return status
    return 0


if __name__ == "__main__":
    sys.exit(main())
