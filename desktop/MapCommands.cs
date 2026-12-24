using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading;
using ArcGIS.Core.CIM;
using ArcGIS.Core.Data;
using ArcGIS.Desktop.Core;
using ArcGIS.Desktop.Mapping;

namespace ProBridge;

[System.Runtime.Versioning.SupportedOSPlatform("windows8.1")]
internal static class MapCommands
{
    public static string MapId(Project project, Map map) => $"{project.Path}|{map.URI}";

    private static string Required(JsonElement request, string key)
    {
        if (!request.TryGetProperty(key, out var value) || string.IsNullOrWhiteSpace(value.GetString()))
            throw new ArgumentException($"缺少 {key}。");
        return value.GetString()!;
    }

    public static object Execute(JsonElement request, CancellationToken stop)
    {
        stop.ThrowIfCancellationRequested();
        var action = Required(request, "action");
        if (action == "read")
            return LiveModule.Capture();

        var view = MapView.Active;
        var map = view?.Map;
        var project = Project.Current;
        if (map == null || project == null || Required(request, "map_id") != MapId(project, map))
            throw new InvalidOperationException("活动地图已变化，请重新读取后操作。");

        if (action == "layout")
            return MapLayout.Create(view!, request, stop);

        if (action == "add_layer")
        {
            var path = LocalDataset(Required(request, "path"));
            var added = LayerFactory.Instance.CreateLayer(new Uri(path), map, 0, "");
            if (added == null)
                throw new InvalidOperationException("无法加载指定数据。");
            return new { status = "success", action, layer_id = added.URI, name = added.Name };
        }

        var id = Required(request, "layer_id");
        var layer = map.GetLayersAsFlattenedList().SingleOrDefault(item => item.URI == id)
            ?? throw new InvalidOperationException("找不到指定图层，请重新读取地图。");

        switch (action)
        {
            case "style":
                return LayerStyle.Apply(layer, request);
            case "visibility":
                layer.SetVisibility(request.GetProperty("visible").GetBoolean());
                return new { status = "success", action, visible = layer.IsVisible };
            case "zoom_layer":
            case "zoom_selection":
                bool selectedOnly = action == "zoom_selection";
                if (selectedOnly && !map.GetSelection().ToDictionary().ContainsKey(layer))
                    throw new InvalidOperationException("图层没有选中要素。");
                if (!view!.ZoomTo(layer, selectedOnly, TimeSpan.Zero, true))
                    throw new InvalidOperationException("无法缩放到目标范围。");
                return new { status = "success", action };
            case "clear_selection":
            case "select":
                if (layer is not BasicFeatureLayer feature)
                    throw new ArgumentException("只能在要素图层上改变选择。");
                if (action == "clear_selection")
                {
                    feature.ClearSelection();
                    return new { status = "success", action, count = 0 };
                }
                var ids = request.GetProperty("object_ids").EnumerateArray()
                    .Select(value => value.GetInt64()).Distinct().ToList();
                if (ids.Count is < 1 or > 100 || ids.Any(id => id < 0))
                    throw new ArgumentException("请提供 1 至 100 个非负对象 ID。");
                var filter = new QueryFilter { ObjectIDs = ids };
                using (var rows = feature.Search(filter))
                {
                    int count = 0;
                    while (rows.MoveNext())
                    {
                        using var row = rows.Current;
                        count++;
                    }
                    if (count != ids.Count)
                        throw new ArgumentException("部分对象 ID 不可用，已保留原有选择。");
                }
                stop.ThrowIfCancellationRequested();
                using (var selection = feature.Select(filter, SelectionCombinationMethod.New))
                    return new { status = "success", action, count = selection.GetCount() };
            case "color":
                if (layer is not FeatureLayer fl || fl.GetRenderer() is not CIMSimpleRenderer renderer)
                    throw new ArgumentException("只支持单一符号要素图层，保留分类和分级渲染。");
                var rgb = Required(request, "color");
                if (rgb.Length != 7 || rgb[0] != '#' || !rgb.Skip(1).All(Uri.IsHexDigit))
                    throw new ArgumentException("颜色格式为 #RRGGBB。");
                int Channel(int index) => Convert.ToInt32(rgb.Substring(index, 2), 16);
                var symbol = renderer.Symbol.Symbol;
                var alpha = symbol.GetColor()?.Alpha ?? 100;
                symbol.SetColor(ColorFactory.Instance.CreateRGBColor(Channel(1), Channel(3), Channel(5), alpha));
                fl.SetRenderer(renderer);
                var updated = (CIMSimpleRenderer)fl.GetRenderer();
                return new { status = "success", action, values = updated.Symbol.Symbol.GetColor()?.Values };
            default:
                throw new ArgumentException("不支持该操作。");
        }
    }

    private static string LocalDataset(string path)
    {
        if (!Path.IsPathFullyQualified(path) || path.Length < 3 || path[1] != ':' ||
            path.Substring(2).Contains(':') || new DriveInfo(path.Substring(0, 1)).DriveType != DriveType.Fixed)
            throw new ArgumentException("请使用本机固定磁盘上的绝对路径。");
        var full = Path.GetFullPath(path);
        var extension = Path.GetExtension(full).ToLowerInvariant();
        if ((extension is ".shp" or ".tif" or ".tiff") && File.Exists(full))
            return full;
        var parent = Path.GetDirectoryName(full);
        if (extension.Length == 0 && parent != null && parent.EndsWith(".gdb", StringComparison.OrdinalIgnoreCase)
            && Directory.Exists(parent) && !string.IsNullOrWhiteSpace(Path.GetFileName(full)))
            return full;
        throw new ArgumentException("支持本机 SHP、TIFF 或 .gdb 根目录下的数据集。");
    }
}
