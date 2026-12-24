"""读取和控制本机当前用户的 ArcGIS Pro 活动地图，不启动 ArcPy。"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from typing import Any, Literal

if sys.platform == "win32":
    import pywintypes
    import win32con
    import win32file
    import win32pipe

PIPE_ROOT = "\\\\.\\pipe\\"
PREFIX = "Sangwxx.ProBridge.v"
Action = Literal[
    "visibility", "zoom_layer", "zoom_selection", "select", "clear_selection", "color", "add_layer"
]


def _instances() -> dict[int, int]:
    if sys.platform != "win32":
        return {}
    result = {}
    for name in os.listdir(PIPE_ROOT):
        if name.startswith(PREFIX):
            version, _, pid = name[len(PREFIX) :].partition(".")
            if version in ("1", "2", "3", "4") and pid.isdecimal():
                result[int(pid)] = int(version)
    return result


def _exchange(pid: int, version: int, request: dict[str, Any]) -> dict[str, Any]:
    path = f"{PIPE_ROOT}{PREFIX}{version}.{pid}"
    packet = json.dumps(request, ensure_ascii=False).encode() + b"\n"
    if len(packet) > 8192:
        raise ValueError("命令超过 8192 字节，请缩短请求。")
    access = win32con.GENERIC_READ
    if version >= 2:
        access |= win32con.GENERIC_WRITE
    win32pipe.WaitNamedPipe(path, 1500)
    handle = win32file.CreateFile(
        path,
        access,
        0,
        None,
        win32con.OPEN_EXISTING,
        win32con.SECURITY_SQOS_PRESENT,  # 模拟级别为零，禁止服务端借用客户端身份。
        None,
    )
    try:
        if win32pipe.GetNamedPipeServerProcessId(handle) != pid:
            raise OSError("桌面进程与管道编号不一致。")
        if version >= 2:
            win32file.WriteFile(handle, packet)
        deadline = time.monotonic() + (185 if request["action"] == "layout" else 31)
        buffer = bytearray()
        while time.monotonic() < deadline:
            _, available, _ = win32pipe.PeekNamedPipe(handle, 0)
            if not available:
                time.sleep(0.02)
                continue
            buffer.extend(win32file.ReadFile(handle, min(available, 65536))[1])
            if len(buffer) > 16 * 1024 * 1024:
                raise ValueError("桌面快照超过 16 MiB。")
            if buffer.endswith(b"\n"):
                return json.loads(buffer)
        raise TimeoutError("ArcGIS Pro 未及时响应，请结束当前操作后重试。")
    finally:
        handle.Close()


def _request(process_id: int | None, request: dict[str, Any]) -> dict[str, Any]:
    try:
        versions = _instances()
        # 相邻请求之间扩展会重建管道，只重查进程，不重复发送地图操作。
        if process_id is not None and process_id > 0:
            for delay in (0.025, 0.05, 0.1, 0.2):
                if process_id in versions:
                    break
                time.sleep(delay)
                versions = _instances()
        ids = sorted(versions)
    except OSError as exc:
        return {"status": "unavailable", "message": str(exc)}
    if not ids or (process_id is not None and process_id not in ids):
        return {
            "status": "unavailable",
            "process_ids": ids,
            "message": "请安装 ProBridge.esriAddInX 并重启 ArcGIS Pro，打开工程和地图视图。",
        }
    if process_id is None and len(ids) > 1:
        return {
            "status": "choose_instance",
            "process_ids": ids,
            "plugin_versions": versions,
            "message": "请用 process_id 分别读取并按工程名确认窗口。版本 1 仅支持读取。",
        }
    pid = process_id if process_id is not None else ids[0]
    version = versions[pid]
    if request["action"] in ("layout", "style") and version < 3:
        return {
            "status": "unavailable",
            "message": "制图需要 3.0 版桌面插件，请保存当前工作后重启 Pro。",
        }
    if (
        version == 3
        and request["action"] == "layout"
        and any(request[key] != default for key, default in _LAYOUT_DEFAULTS.items())
    ):
        return {
            "status": "unavailable",
            "message": "自定义布局需要安装 4.0 版插件，保存工作并重启 Pro。",
        }
    if version == 1 and request["action"] != "read":
        return {
            "status": "unavailable",
            "message": "此窗口加载的是只读插件，请安装新版并重启 Pro。",
        }
    try:
        result = _exchange(pid, version, request)
    except (OSError, ValueError, pywintypes.error) as exc:
        return {
            "status": "error",
            "process_id": pid,
            "message": str(exc) + " 请重新读取地图确认状态，不要自动重复操作。",
        }
    result["process_id"] = pid
    result["plugin_version"] = version
    if request["action"] == "read":
        result["read_mode"] = "live_desktop"
    if result["status"] == "no_active_map":
        result["message"] = "请切换到需要读取的地图视图。"
    if result["status"] == "no_project":
        result["message"] = "请在 ArcGIS Pro 中打开工程。"
    return result


def read_active_map(process_id: int | None = None) -> dict[str, Any]:
    """读取活动地图和选择集，每层最多 100 个对象 ID。操作前先读取窗口、地图和图层标识。"""
    return _request(process_id, {"action": "read"})


def update_active_map(
    process_id: int,
    map_id: str,
    action: Action,
    layer_id: str | None = None,
    visible: bool | None = None,
    object_ids: list[int] | None = None,
    color: str | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    """用 read_active_map 返回的标识控制地图，不保存工程。add_layer 用本地 path，
    其他操作必填 layer_id。visibility 传 visible，select 用 1–100 个 object_ids
    替换该层选择，color 用 #RRGGBB 修改单一符号。"""
    args = {
        "layer_id": layer_id,
        "visible": visible,
        "object_ids": object_ids,
        "color": color,
        "path": path,
    }
    required = {
        "visibility": {"layer_id", "visible"},
        "zoom_layer": {"layer_id"},
        "zoom_selection": {"layer_id"},
        "select": {"layer_id", "object_ids"},
        "clear_selection": {"layer_id"},
        "color": {"layer_id", "color"},
        "add_layer": {"path"},
    }
    supplied = {key: value for key, value in args.items() if value is not None}
    if process_id <= 0 or not map_id.strip() or supplied.keys() != required.get(action):
        return {
            "status": "error",
            "message": f"请核对参数，{action} 需要 {sorted(required.get(action, []))}。",
        }
    if object_ids is not None and (not 1 <= len(object_ids) <= 100 or min(object_ids) < 0):
        return {"status": "error", "message": "请提供 1 至 100 个非负对象 ID。"}
    return _request(process_id, {"action": action, "map_id": map_id, **supplied})


_LAYOUT_DEFAULTS = dict(
    theme="guide", paper="A4", orientation="landscape", legend_position="right", accent_color=None
)


def export_map_layout(
    process_id: int,
    map_id: str,
    title: str,
    output_base: str,
    subtitle: str = "",
    dpi: int = 300,
    open_layout: bool = False,
    theme: Literal["guide", "academic", "planning", "resources"] = "guide",
    paper: Literal["A4", "A3"] = "A4",
    orientation: Literal["landscape", "portrait"] = "landscape",
    legend_position: Literal["left", "right"] = "right",
    accent_color: str | None = None,
) -> dict[str, Any]:
    """将活动二维地图制成可编辑布局，导出 PNG、PDF。模板依次为导览、论文、规划、自然资源调查。
    accent_color 为版面强调色 #RRGGBB，不改变图层。竖版图例在底部，可选左右。先用 read_active_map
    获取标识。output_base 为已有本地目录下不带扩展名的完整路径，不覆盖文件。
    open_layout=true 时打开布局视图。标题最多 24 字，副标题最多 52 字，分辨率 96–600 DPI。"""
    if process_id <= 0 or not map_id.strip() or not title.strip() or not output_base.strip():
        return {"status": "error", "message": "请指定窗口、活动地图、标题和输出文件名。"}
    if (
        theme not in ("guide", "academic", "planning", "resources")
        or paper not in ("A4", "A3")
        or orientation not in ("portrait", "landscape")
        or legend_position not in ("left", "right")
        or (accent_color is not None and not re.fullmatch("#[0-9a-fA-F]{6}", accent_color))
    ):
        return {"status": "error", "message": "请检查模板、纸张、方向、图例位置及主题色 #RRGGBB。"}
    if len(title) > 24 or len(subtitle) > 52 or not 96 <= dpi <= 600:
        return {"status": "error", "message": "请核对标题长度及分辨率。"}
    return _request(
        process_id,
        dict(
            action="layout",
            map_id=map_id,
            title=title,
            subtitle=subtitle,
            dpi=dpi,
            open_layout=open_layout,
            output_base=output_base,
            theme=theme,
            paper=paper,
            orientation=orientation,
            legend_position=legend_position,
            accent_color=accent_color,
        ),
    )


def style_active_layer(
    process_id: int,
    map_id: str,
    layer_id: str,
    mode: Literal["fields", "labels", "hide_labels", "categories", "graduated"],
    field: str | None = None,
    classes: int = 5,
) -> dict[str, Any]:
    """对活动地图中的要素层制图。fields 查询字段，labels 按字段标注，hide_labels 隐藏标注，
    categories 按字段唯一值分类（最多 8 类），graduated 按数值字段自然断点分 2–7 级。
    渲染操作会替换本层现有样式，不保存工程。"""
    if process_id <= 0 or not map_id.strip() or not layer_id.strip():
        return {"status": "error", "message": "请先读取活动地图和图层标识。"}
    if mode not in ("fields", "hide_labels") and not (field and field.strip()):
        return {"status": "error", "message": "请先用 fields 查询可用字段并指定 field。"}
    if mode == "graduated" and not 2 <= classes <= 7:
        return {"status": "error", "message": "分级数必须为 2 至 7。"}
    return _request(
        process_id,
        dict(
            action="style",
            map_id=map_id,
            layer_id=layer_id,
            mode=mode,
            field=field,
            classes=classes,
        ),
    )
