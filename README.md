# ArcGIS Pro Bridge MCP Server

用自然语言读取 ArcGIS Pro 工程、操作当前地图、分析数据和导出地图。

## Windows 快速开始

需要 64 位 Windows 和已授权的 ArcGIS Pro。[下载 Windows 便携版](https://github.com/Sangwxx/ArcGIS-Pro-Bridge-MCP-Server/releases/latest/download/ArcGIS-Pro-Bridge-Windows-x64.zip)，完整解压到固定目录。便携版自带 Python，自动从注册表查找 Pro。

**Codex 用户**　在 `ArcGIS-Pro-Bridge.exe` 所在目录打开 PowerShell，运行一次。

```powershell
codex mcp add arcgis-pro-bridge -- (Resolve-Path .\ArcGIS-Pro-Bridge.exe).Path
```

**使用 JSON 配置的客户端**　双击 `生成配置.cmd`，将记事本里的配置合并到客户端。已有 `mcpServers` 时只添加 `arcgis-pro-bridge` 这一项。

重启客户端，发送「请调用 arcgis-pro-bridge 的 `doctor` 检查环境」。返回 `ready` 即可使用。移动文件夹后请重新接入。

> `execute_arcpy_code` 能以你的权限运行任意 Python 代码。只连接可信客户端，保留执行确认。[安全说明](SECURITY.md)

## 试着这样问

- **读已保存的工程**　“列出 `D:\GIS\City.aprx` 的地图、图层和坐标系。” 换成你的路径即可。[快速摘要](examples/README.md#快速读取与实时核验)无需启动 ArcPy。
- **操作当前窗口**　“我选中了几个要素？帮我缩放到选择集。” 实时操作和制图需先双击安装包内的 `ProBridge.esriAddInX`，重启 Pro 并打开二维地图。

## 从底图到导览图

> 按 Kind 分类显示沿途站点，用 Place 标注站名。以“栖湾公园步道导览”为标题，导出 A4 横版 PNG 和 PDF。

以下为 ArcGIS Pro 3.0.1 实机截图，使用虚构示例数据。点击过程图查看原图。

| ① 查看底图 | ② 按容量分级 | ③ 按类型分类 |
| --- | --- | --- |
| [![地图与图层面板，步道和站点未显示](examples/cartography/base.png)](examples/cartography/base.png) | [![Capacity 自然断点四级设色，Place 中文标注](examples/cartography/graduated.png)](examples/cartography/graduated.png) | [![Kind 分类，区分驿站和观景台](examples/cartography/categories.png)](examples/cartography/categories.png) |

![ArcGIS Pro 布局视图，左侧可分别编辑标题、主图、图例、比例尺和指北针](examples/cartography/layout.png)

布局保留在工程里，可继续调整。插件不自动保存工程，不覆盖同名文件。[查看制图参数](examples/README.md#专题制图与导出)

### 同一张地图，三种版式

| 论文 · A4 横版 | 规划 · A3 横版 | 自然资源调查 · A4 竖版 |
| --- | --- | --- |
| [![论文版居中标题](examples/cartography/academic.png)](examples/cartography/academic.png) | [![规划版左侧图例](examples/cartography/planning.png)](examples/cartography/planning.png) | [![调查版底部图例](examples/cartography/resources.png)](examples/cartography/resources.png) |

[更多示例](examples/README.md) · [排查问题](examples/README.md#遇到问题) · [源码运行](examples/README.md#从源码运行) · [开发与打包](CONTRIBUTING.md) · [更新记录](CHANGELOG.md) · [MIT 许可](LICENSE)
