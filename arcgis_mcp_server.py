from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import redirect_stdout
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from arcgis_aprx_archive import (
    can_read_project_archive,
    read_project_context_from_archive,
    read_project_layers_from_archive,
    read_project_summary,
)
from arcgis_desktop import export_map_layout, read_active_map, style_active_layer, update_active_map
from arcgis_mcp_resources import (
    build_gdb_schema_resource_uri,
    build_project_context_resource_uri,
    build_project_layers_resource_uri,
    build_resource_payload,
    build_tool_payload,
    coerce_result_data,
    register_resources,
    result_to_dict,
)
from arcgis_mcp_services import build_doctor_report
from arcgis_progress import progress_tool, track_process
from arcgis_runtime_utils import (
    build_arcgis_subprocess_env,
    build_execution_hint,
    collect_runtime_context,
    create_temp_workspace,
    guess_install_dir_from_python,
    normalize_path,
    remove_tree,
    resolve_temp_root,
    timestamp_utc_iso,
)
from arcgis_script_templates import (
    build_arcpy_runtime_check_code,
    build_buffer_features_code,
    build_clip_features_code,
    build_gdb_schema_code,
    build_project_context_code,
    build_project_layers_code,
)
from arcgis_worker import worker

try:
    import winreg
except ImportError:  # pragma: no cover - 仅在非 Windows 环境触发
    winreg = None


SERVER_NAME = "ArcGIS Pro Bridge MCP Server"
DEFAULT_TIMEOUT_SECONDS = 300
ARCGIS_REGISTRY_PATHS = (
    r"SOFTWARE\ESRI\ArcGISPro",
    r"SOFTWARE\WOW6432Node\ESRI\ArcGISPro",
)
ARCGIS_PYTHON_RELATIVE_PATHS = (
    Path("bin/Python/envs/arcgispro-py3/python.exe"),
    Path("bin/Python/scripts/propy.bat"),
)
# 便携版必须隔离脚本目录，避免 ArcGIS Python 加载打包环境的二进制模块。
RUNNER_DIR = Path(__file__).resolve().parent
if getattr(sys, "frozen", False):
    RUNNER_DIR /= "runner"
RUNNER_PATH = RUNNER_DIR / "arcgis_runner.py"
PAYLOAD_FILENAME = "payload.json"
RESULT_FILENAME = "result.json"

mcp = FastMCP(
    name=SERVER_NAME,
    instructions=(
        "用户询问当前窗口、活动地图或已选要素时，优先使用 read_active_map。"
        "已保存的工程先用 inspect_project_context(summary_only=true)，"
        "核验数据源才用 verify_sources=true。"
        "ArcPy 逻辑统一通过 ArcGIS Pro 自带 Python 子进程执行。"
    ),
    json_response=True,
)


class ArcGISDiscoveryError(RuntimeError):
    """未能发现 ArcGIS Pro 环境时抛出的异常。"""


@dataclass(slots=True)
class ArcGISPythonInfo:
    install_dir: str
    python_executable: str
    source: str


@dataclass(slots=True)
class ArcPyExecutionResult:
    status: str
    exit_code: int
    python_executable: str
    stdout: str
    stderr: str
    data: Any | None = None
    error: dict[str, Any] | None = None
    hint: str | None = None
    workspace: str | None = None
    project_path: str | None = None


def _iter_registry_install_dirs() -> Iterator[tuple[str, str]]:
    if winreg is None:
        return
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            for path in ARCGIS_REGISTRY_PATHS:
                try:
                    with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as key:
                        install_dir, _ = winreg.QueryValueEx(key, "InstallDir")
                except OSError:
                    continue
                if isinstance(install_dir, str) and install_dir.strip():
                    yield f"registry:{path}", normalize_path(os.path.expandvars(install_dir))


def _iter_install_dirs() -> Iterator[tuple[str, str]]:
    if install_dir := os.environ.get("ARCGIS_PRO_INSTALL_DIR"):
        yield "env:ARCGIS_PRO_INSTALL_DIR", normalize_path(install_dir)
    yield from _iter_registry_install_dirs()


def _iter_python_candidates() -> Iterator[ArcGISPythonInfo]:
    if explicit := os.environ.get("ARCGIS_PRO_PYTHON"):
        python = normalize_path(explicit)
        yield ArcGISPythonInfo(
            guess_install_dir_from_python(python), python, "env:ARCGIS_PRO_PYTHON"
        )

    seen: set[Path] = set()
    for source, install_dir in _iter_install_dirs():
        root = Path(install_dir)
        if root in seen:
            continue
        seen.add(root)
        for relative_path in ARCGIS_PYTHON_RELATIVE_PATHS:
            yield ArcGISPythonInfo(install_dir, normalize_path(root / relative_path), source)


def clear_discovery_cache() -> None:
    discover_arcgis_pro_python.cache_clear()


@lru_cache(maxsize=1)
def discover_arcgis_pro_python() -> ArcGISPythonInfo:
    """自动发现 ArcGIS Pro 自带 Python 解释器。"""
    for candidate in _iter_python_candidates():
        if Path(candidate.python_executable).is_file():
            return candidate

    raise ArcGISDiscoveryError(
        "未找到 ArcGIS Pro Python 解释器。请确认已安装 ArcGIS Pro，"
        "或通过 ARCGIS_PRO_PYTHON / ARCGIS_PRO_INSTALL_DIR 提供路径。"
    )


def _decode_output(value: str | bytes | None) -> str:
    # 超时异常中的输出即使在文本模式下也可能是字节串。
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value or ""


def run_in_arcgis_env(
    code: str,
    *,
    workspace: str | None = None,
    project_path: str | None = None,
    open_current_project: bool = False,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    python_executable: str | None = None,
    require_arcpy: bool = True,
    reuse_worker: bool = False,
) -> ArcPyExecutionResult:
    """在 ArcGIS Pro Python 环境中执行代码，并回收结构化结果。"""
    resolved_python = python_executable
    if resolved_python is None:
        resolved_python = discover_arcgis_pro_python().python_executable

    temp_root = resolve_temp_root()
    temp_path = create_temp_workspace("arcgis-mcp-", temp_root)
    try:
        payload_path = temp_path / PAYLOAD_FILENAME
        result_path = temp_path / RESULT_FILENAME
        local_appdata_path = temp_path / "localappdata"

        payload = {
            "code": code,
            "workspace": workspace,
            "project_path": project_path,
            "open_current_project": open_current_project,
            "require_arcpy": require_arcpy,
        }
        payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

        try:
            if reuse_worker and Path(resolved_python).suffix.lower() != ".bat":
                result_payload = worker.run(
                    resolved_python, RUNNER_PATH, payload_path, result_path, timeout_seconds
                )
                exit_code = int(result_payload["status"] != "success")
            else:
                with subprocess.Popen(  # noqa: S603
                    [resolved_python, str(RUNNER_PATH), str(payload_path), str(result_path)],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    stdin=subprocess.DEVNULL,
                    cwd=str(temp_path),
                    env=build_arcgis_subprocess_env(local_appdata_root=local_appdata_path),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                ) as process:
                    try:
                        with track_process(process):
                            stdout, stderr = process.communicate(timeout=timeout_seconds)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.communicate()
                        raise
                    exit_code = process.returncode
                if result_path.exists():
                    result_payload = json.loads(result_path.read_text(encoding="utf-8"))
                else:
                    result_payload = {
                        "status": "error",
                        "stdout": stdout,
                        "stderr": stderr,
                        "data": None,
                        "error": {
                            "type": "RunnerExecutionError",
                            "message": "ArcGIS Python 子进程未生成结果文件。",
                        },
                        "workspace": workspace,
                        "project_path": project_path,
                    }
        except subprocess.TimeoutExpired as exc:
            return ArcPyExecutionResult(
                status="error",
                exit_code=-1,
                python_executable=normalize_path(resolved_python),
                stdout=_decode_output(exc.stdout),
                stderr=_decode_output(exc.stderr),
                data=None,
                error={
                    "type": "TimeoutExpired",
                    "message": f"ArcGIS Python 子进程执行超时，超过 {timeout_seconds} 秒。",
                },
                hint="请缩小处理范围、优化脚本，或适当提高 timeout_seconds 后重试。",
                workspace=workspace,
                project_path=project_path,
            )

        except OSError as exc:
            return ArcPyExecutionResult(
                status="error",
                exit_code=-1,
                python_executable=resolved_python,
                stdout="",
                stderr=str(exc),
                error={"type": type(exc).__name__, "message": str(exc)},
                workspace=workspace,
                project_path=project_path,
            )

    finally:
        remove_tree(temp_path)

    hint = build_execution_hint(result_payload.get("stderr", ""), result_payload.get("error"))
    return ArcPyExecutionResult(
        status=result_payload.get("status", "error"),
        exit_code=exit_code,
        python_executable=normalize_path(resolved_python),
        stdout=result_payload.get("stdout", ""),
        stderr=result_payload.get("stderr", ""),
        data=result_payload.get("data"),
        error=result_payload.get("error"),
        hint=hint,
        workspace=workspace,
        project_path=project_path,
    )


def _run_arcpy_runtime_check(
    *,
    timeout_seconds: int = 60,
) -> ArcPyExecutionResult:
    return run_in_arcgis_env(
        build_arcpy_runtime_check_code(), timeout_seconds=timeout_seconds, reuse_worker=True
    )


def _read_project_layers(
    *,
    project_path: str | None = None,
    open_current_project: bool = False,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    include_fields: bool = False,
    include_data_source_details: bool = False,
) -> ArcPyExecutionResult:
    if can_read_project_archive(project_path, open_current_project=open_current_project):
        return ArcPyExecutionResult(
            status="success",
            exit_code=0,
            python_executable=normalize_path(sys.executable),
            stdout="",
            stderr="",
            data=read_project_layers_from_archive(
                project_path,
                include_fields=include_fields,
                include_data_source_details=include_data_source_details,
            ),
            workspace=None,
            project_path=project_path,
        )

    return run_in_arcgis_env(
        build_project_layers_code(
            include_fields=include_fields, include_data_source_details=include_data_source_details
        ),
        project_path=project_path,
        open_current_project=open_current_project,
        timeout_seconds=timeout_seconds,
    )


def _read_gdb_schema(gdb_path: str) -> ArcPyExecutionResult:
    return run_in_arcgis_env(build_gdb_schema_code(gdb_path), workspace=gdb_path, reuse_worker=True)


def _read_project_context(
    *,
    project_path: str | None = None,
    open_current_project: bool = False,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    include_source_details: bool = False,
) -> ArcPyExecutionResult:
    if can_read_project_archive(project_path, open_current_project=open_current_project):
        return ArcPyExecutionResult(
            status="success",
            exit_code=0,
            python_executable=normalize_path(sys.executable),
            stdout="",
            stderr="",
            data=read_project_context_from_archive(
                project_path,
                include_source_details=include_source_details,
            ),
            workspace=None,
            project_path=project_path,
        )

    return run_in_arcgis_env(
        build_project_context_code(include_source_details=include_source_details),
        project_path=project_path,
        open_current_project=open_current_project,
        timeout_seconds=timeout_seconds,
    )


def _build_doctor_report(timeout_seconds: int = 60) -> dict[str, Any]:
    return build_doctor_report(
        server_name=SERVER_NAME,
        discover_arcgis_pro_python=discover_arcgis_pro_python,
        arcgis_discovery_error=ArcGISDiscoveryError,
        run_runtime_check=_run_arcpy_runtime_check,
        timeout_seconds=timeout_seconds,
    )


_resource_handlers = register_resources(
    mcp,
    server_name=SERVER_NAME,
    discover_arcgis_pro_python=discover_arcgis_pro_python,
    arcgis_discovery_error=ArcGISDiscoveryError,
    read_project_layers=lambda **kwargs: _read_project_layers(**kwargs),
    read_project_context=lambda **kwargs: _read_project_context(**kwargs),
    read_gdb_schema=lambda gdb_path: _read_gdb_schema(gdb_path),
)
server_status = _resource_handlers["server_status"]
gis_resource_catalog = _resource_handlers["gis_resource_catalog"]
current_project_layers_resource = _resource_handlers["current_project_layers_resource"]
project_layers_resource = _resource_handlers["project_layers_resource"]
current_project_context_resource = _resource_handlers["current_project_context_resource"]
project_context_resource = _resource_handlers["project_context_resource"]
gdb_schema_resource = _resource_handlers["gdb_schema_resource"]


progress_tool(mcp)(read_active_map)
progress_tool(mcp)(update_active_map)
progress_tool(mcp)(style_active_layer)
progress_tool(mcp)(export_map_layout)


@mcp.tool()
def detect_arcgis_environment() -> dict[str, Any]:
    """检测 ArcGIS Pro 安装与 Python 解释器路径。"""
    try:
        return {
            "status": "ready",
            "arcgis": asdict(discover_arcgis_pro_python()),
            "resource_catalog_uri": "arcgis://resources/catalog",
        }
    except ArcGISDiscoveryError as exc:
        return {
            "status": "unavailable",
            "message": str(exc),
        }


@mcp.tool()
def ping() -> dict[str, Any]:
    """返回一个最小可验证结果，用于确认客户端已真正调用 MCP Tool。"""
    return {
        "status": "ok",
        "server": SERVER_NAME,
        "timestamp_utc": timestamp_utc_iso(),
        "message": "如果你看到这条结果，说明这次请求已经真正进入 MCP Tool 调用链路。",
    }


@progress_tool(mcp)
def health_check(timeout_seconds: int = 30) -> dict[str, Any]:
    """返回轻量级健康检查，帮助快速判断 MCP 与 ArcGIS 环境是否可用。"""
    payload: dict[str, Any] = {
        "status": "ready",
        "server": SERVER_NAME,
        "timestamp_utc": timestamp_utc_iso(),
        "mcp": {
            "status": "ok",
            "message": "health_check 已被实际调用，客户端当前正在使用 MCP Tool。",
        },
    }

    try:
        python_info = discover_arcgis_pro_python()
        payload["arcgis_python"] = asdict(python_info)
    except ArcGISDiscoveryError as exc:
        payload["status"] = "unavailable"
        payload["arcgis_python"] = None
        payload["message"] = str(exc)
        payload["next_step"] = (
            "请先确认 ArcGIS Pro 已安装且可正常启动；如果是在 Trae 或 Cursor 中测试，"
            "请明确要求客户端直接调用 MCP Tool，而不是写测试脚本或手动启动 server。"
        )
        return payload

    runtime_result = _run_arcpy_runtime_check(timeout_seconds=timeout_seconds)
    payload["runtime"] = result_to_dict(runtime_result)
    payload["runtime_data"] = coerce_result_data(runtime_result)

    if runtime_result.status != "success":
        payload["status"] = "warning"
        payload["message"] = (
            runtime_result.error.get("message")
            if runtime_result.error
            else "ArcPy 运行时检查未通过。"
        )
        payload["next_step"] = (
            "建议下一步调用 doctor 获取完整诊断，"
            "重点检查许可状态、ArcPy 运行时和客户端是否真的走了 MCP。"
        )
        return payload

    payload["message"] = "MCP 可达，ArcGIS Pro Python 已发现，ArcPy 运行时检查通过。"
    payload["next_step"] = (
        "可以继续调用 inspect_gdb、inspect_project_context、buffer_features 或 clip_features。"
    )
    return payload


@progress_tool(mcp)
def doctor(timeout_seconds: int = 60) -> dict[str, Any]:
    """返回面向 GISer 的完整环境诊断报告。"""
    return _build_doctor_report(timeout_seconds=timeout_seconds)


@mcp.tool()
def debug_runtime_context() -> dict[str, Any]:
    """返回当前 MCP 进程的运行上下文，用于排查 Trae 或沙箱环境差异。"""
    return {
        "status": "ready",
        "server": SERVER_NAME,
        "timestamp_utc": timestamp_utc_iso(),
        "context": collect_runtime_context(),
    }


@progress_tool(mcp)
def execute_arcpy_code(
    code: str,
    workspace: str | None = None,
    project_path: str | None = None,
    open_current_project: bool = False,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """在 ArcGIS Pro Python 环境中执行 ArcPy 代码并返回 stdout、stderr 与异常信息。"""
    try:
        result = run_in_arcgis_env(
            code,
            workspace=workspace,
            project_path=project_path,
            open_current_project=open_current_project,
            timeout_seconds=timeout_seconds,
            require_arcpy=True,
        )
    except ArcGISDiscoveryError as exc:
        return {
            "status": "unavailable",
            "message": str(exc),
        }
    return result_to_dict(result)


@progress_tool(mcp)
def buffer_features(
    in_features: str,
    out_feature_class: str,
    buffer_distance_or_field: str,
    dissolve_option: str = "NONE",
    dissolve_field: str | None = None,
    method: str = "PLANAR",
    workspace: str | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """执行常用 Buffer 分析，返回输出要素摘要和执行信息。"""
    try:
        result = run_in_arcgis_env(
            build_buffer_features_code(
                in_features=in_features,
                out_feature_class=out_feature_class,
                buffer_distance_or_field=buffer_distance_or_field,
                dissolve_option=dissolve_option,
                dissolve_field=dissolve_field,
                method=method,
            ),
            workspace=workspace,
            timeout_seconds=timeout_seconds,
            reuse_worker=True,
        )
    except ArcGISDiscoveryError as exc:
        return {
            "tool": "buffer_features",
            "status": "unavailable",
            "message": str(exc),
        }

    return build_tool_payload(
        result,
        tool_name="buffer_features",
        message="Buffer 执行完成。" if result.status == "success" else None,
        inputs={
            "in_features": in_features,
            "out_feature_class": out_feature_class,
            "buffer_distance_or_field": buffer_distance_or_field,
            "dissolve_option": dissolve_option,
            "dissolve_field": dissolve_field,
            "method": method,
            "workspace": workspace,
            "timeout_seconds": timeout_seconds,
        },
    )


@progress_tool(mcp)
def clip_features(
    in_features: str,
    clip_features_path: str,
    out_feature_class: str,
    cluster_tolerance: str | None = None,
    workspace: str | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """执行常用 Clip 分析，返回输出要素摘要和执行信息。"""
    try:
        result = run_in_arcgis_env(
            build_clip_features_code(
                in_features=in_features,
                clip_features=clip_features_path,
                out_feature_class=out_feature_class,
                cluster_tolerance=cluster_tolerance,
            ),
            workspace=workspace,
            timeout_seconds=timeout_seconds,
            reuse_worker=True,
        )
    except ArcGISDiscoveryError as exc:
        return {
            "tool": "clip_features",
            "status": "unavailable",
            "message": str(exc),
        }

    return build_tool_payload(
        result,
        tool_name="clip_features",
        message="Clip 执行完成。" if result.status == "success" else None,
        inputs={
            "in_features": in_features,
            "clip_features": clip_features_path,
            "out_feature_class": out_feature_class,
            "cluster_tolerance": cluster_tolerance,
            "workspace": workspace,
            "timeout_seconds": timeout_seconds,
        },
    )


@mcp.tool()
def build_gis_resource_uri(
    resource_kind: str,
    path: str | None = None,
    open_current_project: bool = False,
) -> dict[str, Any]:
    """根据资源类型与本地路径生成可读取的 ArcGIS Resource URI。"""
    if resource_kind == "project_layers":
        return {
            "status": "ready",
            "resource_kind": resource_kind,
            "resource_uri": build_project_layers_resource_uri(
                path,
                open_current_project=open_current_project,
            ),
        }

    if resource_kind == "project_context":
        return {
            "status": "ready",
            "resource_kind": resource_kind,
            "resource_uri": build_project_context_resource_uri(
                path,
                open_current_project=open_current_project,
            ),
        }

    if resource_kind == "gdb_schema":
        if not path:
            return {
                "status": "error",
                "message": "gdb_schema 资源必须提供 gdb 路径。",
            }
        return {
            "status": "ready",
            "resource_kind": resource_kind,
            "resource_uri": build_gdb_schema_resource_uri(path),
        }

    return {
        "status": "error",
        "message": (
            "不支持的 resource_kind，可选值为 project_layers、project_context 或 gdb_schema。"
        ),
    }


@progress_tool(mcp)
def list_gis_layers(
    project_path: str | None = None,
    open_current_project: bool = False,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    include_fields: bool = False,
    include_data_source_details: bool = False,
) -> dict[str, Any]:
    """列出工程中的地图、图层、字段与空间参考，并返回对应 Resource URI。"""
    result = _read_project_layers(
        project_path=project_path,
        open_current_project=open_current_project,
        timeout_seconds=timeout_seconds,
        include_fields=include_fields,
        include_data_source_details=include_data_source_details,
    )
    return build_resource_payload(
        result,
        resource_uri=build_project_layers_resource_uri(
            project_path,
            open_current_project=open_current_project,
        ),
        resource_kind="project_layers",
    )


@progress_tool(mcp)
def inspect_project_context(
    project_path: str | None = None,
    open_current_project: bool = False,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    include_source_details: bool = False,
    summary_only: bool = False,
    verify_sources: bool = False,
) -> dict[str, Any]:
    """已保存工程优先用 summary_only=true。核验数据源时用 verify_sources=true 调用 ArcPy。"""
    if summary_only:
        if not project_path or open_current_project or verify_sources or include_source_details:
            return {
                "status": "error",
                "message": "摘要只接受已保存的工程路径，不支持连接详情或实时验证。",
            }
        return {"status": "success", "data": read_project_summary(project_path)}
    if verify_sources:
        result = run_in_arcgis_env(
            build_project_context_code(include_source_details=True),
            project_path=project_path,
            open_current_project=open_current_project,
            timeout_seconds=timeout_seconds,
        )
    else:
        result = _read_project_context(
            project_path=project_path,
            open_current_project=open_current_project,
            timeout_seconds=timeout_seconds,
            include_source_details=include_source_details,
        )
    return build_resource_payload(
        result,
        resource_uri=build_project_context_resource_uri(
            project_path,
            open_current_project=open_current_project,
        ),
        resource_kind="project_context",
    )


@progress_tool(mcp)
def inspect_gdb(gdb_path: str) -> dict[str, Any]:
    """检查 GDB 的要素类、字段与空间参考，并返回对应 Resource URI。"""
    result = _read_gdb_schema(gdb_path)
    return build_resource_payload(
        result,
        resource_uri=build_gdb_schema_resource_uri(gdb_path),
        resource_kind="gdb_schema",
    )


def main() -> None:
    """服务启动入口。"""
    if len(sys.argv) == 3 and sys.argv[1] == "--summary":
        sys.stdout.buffer.write(
            json.dumps(read_project_summary(sys.argv[2]), ensure_ascii=False).encode("utf-8")
        )
        return
    if sys.argv[1:] == ["--config"]:
        command = {"command": sys.executable}
        if not getattr(sys, "frozen", False):
            command["args"] = [str(Path(__file__).resolve())]
        config = {"mcpServers": {"arcgis-pro-bridge": command}}
        sys.stdout.buffer.write(json.dumps(config, ensure_ascii=False, indent=2).encode("utf-8"))
        return
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        # 避免打包程序的 DLL 搜索目录影响独立的 ArcGIS Python。
        import ctypes

        ctypes.windll.kernel32.SetDllDirectoryW(None)
        # MCP 关闭包装流时保留原始输出句柄，供便携版启动器退出时刷新。
        with os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8") as output:
            with redirect_stdout(output):
                mcp.run()
        return
    if sys.platform != "win32":
        print("警告：ArcGIS Pro MCP Server 设计目标平台为 Windows。", file=sys.stderr)
    mcp.run()


if __name__ == "__main__":
    main()
