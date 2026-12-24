# 中文提示词

把路径换成本机文件后，在客户端中发送。

## 查看工程

> 用 `inspect_project_context` 读取 `D:\GIS\City.aprx`，按布局列出每个地图框绑定的地图。

> 用 `list_gis_layers` 读取同一工程，设置 `include_fields=true`，列出道路图层中保存的字段名和别名。

## 检查数据库

> 用 `inspect_gdb` 检查 `D:\GIS\City.gdb`，按要素类列出几何类型和空间参考，标出空间参考未知的项。

## 分析数据

> 用 `buffer_features` 为 `D:\GIS\City.gdb\roads` 生成 50 米缓冲区，输出到 `D:\GIS\City.gdb\roads_50m`。先列出参数，等我确认后再运行，禁止覆盖已有数据。

> 用 `clip_features` 按 `D:\GIS\City.gdb\boundary` 裁剪刚才的缓冲区，输出到 `D:\GIS\City.gdb\roads_50m_clip`。先让我确认输出路径，完成后报告要素数量。
