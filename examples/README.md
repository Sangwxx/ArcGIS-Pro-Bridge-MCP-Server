# 接入与示例

以下配置供源码用户使用。[便携版快速开始](../README.md#windows-快速开始)适合直接使用。

将配置中的 `<项目目录>` 替换为仓库绝对路径，例如 `D:\\GIS\\ArcGIS-Pro-Bridge-MCP-Server`。

- [Claude Desktop](claude-desktop-mcp-config.json) 通过批处理启动，自动查找常见安装位置的 uv。
- [Cursor / Trae](cursor-mcp-config.json) 直接调用 uv，通过 `--directory` 指定仓库目录。
- [中文提示词](prompt-examples.md) 包含工程查询、数据库检查和缓冲区分析。
- [ArcPy 缓冲区脚本](arcpy-buffer-example.py) 使用前检查输入、输出路径。

## 读取 MCP 资源

支持资源读取的客户端可以打开 `arcgis://resources/catalog` 查看目录，或打开 `arcgis://server/status` 查看解释器发现状态。

读取指定文件时，调用 `build_gis_resource_uri`，传入 `path` 和以下一种 `resource_kind`，再读取返回的 `resource_uri`。

| resource_kind | path |
| --- | --- |
| `project_layers` | 已保存的 .aprx 工程 |
| `project_context` | 已保存的 .aprx 工程 |
| `gdb_schema` | .gdb 目录 |

`detect_arcgis_environment` 只查解释器路径，`health_check` 还会启动 ArcPy。排查客户端环境差异时可调用 `debug_runtime_context`，分享结果前请检查本机路径等信息。

## 快速读取与实时核验

- 只需要已保存的地图、顶层图层名和坐标系代码时，用 `inspect_project_context(project_path=..., summary_only=true)`。每张地图显示前 20 个顶层图层，`omitted` 给出剩余数量。详细列表用 `list_gis_layers`。
- 查看归档元数据无需加载 ArcPy。未核验的失效数量为 `null`。核验数据源时传 `verify_sources=true`，每次独立启动 ArcPy，不读缓存。在线底图可能耗时较长，描述失败不等于连接失效。
- 长任务在支持 MCP 进度通知的客户端中报告开始、每 5 秒的状态和结束时间。客户端发送取消通知后服务会尝试终止对应进程。取消不会回滚已写入的数据。

本机也可直接读摘要，以下两种命令任选一种，无需启动 MCP 服务。

```powershell
# 便携版目录
.\ArcGIS-Pro-Bridge.exe --summary "D:\GIS\City.aprx"

# 源码目录，仅需 Python 标准库
python arcgis_aprx_archive.py "D:\GIS\City.aprx"
```

## 活动地图控制

安装 2.0 扩展后，先调用 read_active_map，取回 process_id、map.map_id 和目标图层的 layer_id。update_active_map 每次只执行一个动作，切换地图后需重新读取标识。

| action | 参数与行为 |
| --- | --- |
| visibility | layer_id、visible，显示或隐藏图层 |
| select | layer_id、object_ids，用 1 至 100 个对象 ID 替换该层选择 |
| clear_selection | layer_id，清除该层选择 |
| zoom_selection / zoom_layer | layer_id，缩放到选中要素或整层 |
| color | layer_id、color，例如 #F04826，仅用于单一符号要素图层 |
| add_layer | path，固定磁盘上 SHP、TIFF 或 .gdb 根目录下数据集的完整路径 |

更改保留在当前窗口，是否保存由用户决定。超时后先核查状态。

## 专题制图与导出

自定义版式需要桌面插件 4.0。先在 ArcGIS Pro 激活二维地图，再用 `read_active_map` 获取进程、地图和目标图层的标识。下列步骤均使用当前视图，不必先保存工程。

| 需求 | 调用参数 |
| --- | --- |
| 查询字段名与类型 | style_active_layer，mode 为 fields |
| 按站点名称标注 | mode 为 labels，field 为 Place。hide_labels 关闭标注 |
| 按容量分级 | mode 为 graduated，field 为 Capacity，classes 为 4。自然断点法支持 2 至 7 级 |
| 按站点类型分类 | mode 为 categories，field 为 Kind，最多 8 类 |
| 新建布局并输出文件 | export_map_layout，指定 title、output_base，可选 subtitle、dpi 和 open_layout |

布局默认沿用导览版 A4 横向、右侧图例。可按需指定以下参数。

| 参数 | 可选值 |
| --- | --- |
| theme | guide 导览、academic 论文、planning 规划、resources 自然资源调查 |
| paper / orientation | A4 或 A3，landscape 横版或 portrait 竖版 |
| legend_position | left 左、right 右。竖版在底部排列图例和指北针 |
| accent_color | 例如 #17486C，控制版面强调色，保留图层配色 |

模板只提供版面样式。正式交付前请核对行业制图规范、比例尺和图例。

分类与分级会替换当前渲染。标注需要单一标注类，会更新其表达式。示例使用虚构的站点名称、类型和容量，实际调用请换成自己的字段。

例如将 output_base 设为 `D:\GIS\ParkGuide`，目录需已存在。服务生成同名 PNG 和 PDF，保留可编辑布局。分辨率默认为 300 DPI，允许 96 至 600 DPI。标题和副标题分别限 24 和 52 个字。open_layout 设为 true 后会打开布局，再次制图前先切回地图选项卡。若图层较多，请检查图例是否容纳所有条目。

## 遇到问题

- **无法连接**　请完整解压并保留 `_internal` 文件夹。重新生成配置，重启客户端后试着调用 `ping`。
- **找不到 ArcGIS Pro**　服务会自动查询当前用户和计算机的注册表。请确认本机能打开 Pro。特殊安装环境可用 `ARCGIS_PRO_PYTHON` 指定解释器或用 `ARCGIS_PRO_INSTALL_DIR` 指定安装目录。
- **诊断返回 warning**　查看 `doctor` 中失败的检查项，确认 Pro 已登录且许可可用。

## 从源码运行

在仓库根目录打开 PowerShell，运行以下命令。第二行会打印当前电脑对应的客户端配置。

```powershell
uv sync --locked --no-dev --python 3.12
uv run --locked --no-dev arcgis_mcp_server.py --config
```
