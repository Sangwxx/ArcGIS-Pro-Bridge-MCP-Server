# 贡献指南

感谢你为 ArcGIS Pro Bridge MCP Server 做贡献。

## 开发环境
- 操作系统：Windows
- Python：建议 `3.11+`
- 包管理：`uv`
- ArcPy 相关能力需要本机安装 ArcGIS Pro

## 开发流程
1. Fork 或克隆仓库。
2. 创建功能分支。
3. 安装依赖：

```powershell
uv sync
```

4. 提交前运行本地检查：

```powershell
uv run ruff check .
uv run ruff format --check .
uv run python -m unittest discover -s tests -p "test_*.py"
```

## 提交建议
- 保持变更聚焦，避免混入无关修改。
- 优先补充单元测试。
- 如果修改了 Tool / Resource 的返回结构，请同步更新 README 和示例。

## Pull Request 建议
- 说明变更背景、实现方式和验证结果。
- 如果涉及 ArcGIS Pro 行为差异，请注明测试环境与版本。

## Windows 便携包

在 Windows x64 的 PowerShell 中运行 `.\build-windows.ps1`。脚本使用独立的构建环境，产物为 `dist\ArcGIS-Pro-Bridge-Windows-x64.zip`。发布前请解压到含空格的目录，通过生成的配置验证 `ping` 和 `doctor`。

内置诊断、数据库检查、缓冲区和裁剪共用一个串行 ArcPy 子进程，每次执行后重置环境、清理工作空间缓存，空闲 120 秒后退出。自定义脚本和仅能使用 propy.bat 的环境保持单次进程隔离。超时或失败不会自动重试写操作。

## 桌面联动

目标为 Windows x64 和 ArcGIS Pro 3.0.1。使用 .NET 6 SDK 运行 `.\desktop\build.ps1 -Install`，脚本引用注册表定位的 Pro 程序集，编译、检查格式、打包并注册。省略 -Install 只生成扩展。先构建扩展再运行根目录打包脚本，便携包会附带扩展。

重启 Pro 并激活一个地图视图，将环境变量 PROBRIDGE_TEST_PID 设为该窗口的进程号，再运行单元测试命令。桌面集成用例会核对直接读取和 MCP 返回值。未指定进程号时跳过该用例。

桌面操作集成用例需额外设置 PROBRIDGE_CONTROL_PID，指定专用的 ControlsTest.aprx 窗口，包含 BridgePoints 图层。测试短暂切换图层可见性并恢复，不保存工程。

制图集成测试需要显式指定 PROBRIDGE_PARK_PID。请使用独立的 Park.aprx 演示工程，地图名为“栖湾公园”，图层“沿途站点”需含 Place、Kind、Capacity 字段。该用例修改站点渲染与标注，并在工程内新建布局，不自动保存。
