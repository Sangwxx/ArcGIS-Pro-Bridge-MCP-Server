using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading;
using ArcGIS.Core.CIM;
using ArcGIS.Core.Geometry;
using ArcGIS.Desktop.Core;
using ArcGIS.Desktop.Layouts;
using ArcGIS.Desktop.Mapping;

namespace ProBridge;

[System.Runtime.Versioning.SupportedOSPlatform("windows8.1")]
internal static class MapLayout
{
    private static Envelope Box(double x, double y, double right, double top) =>
        EnvelopeBuilderEx.CreateEnvelope(x, y, right, top);

    private static void Text(Layout layout, string id, string value, double x, double y,
        double size, CIMColor ink, bool bold = false, bool center = false)
    {
        var symbol = SymbolFactory.Instance.ConstructTextSymbol(ink, size, "Microsoft YaHei",
            bold ? "Bold" : "Regular");
        symbol.HorizontalAlignment = center ? HorizontalAlignment.Center : HorizontalAlignment.Left;
        ElementFactory.Instance.CreateTextGraphicElement(layout, TextType.PointText,
            MapPointBuilderEx.CreateMapPoint(x, y), symbol, value, id, false);
    }

    private static void Fill(Layout layout, string name, Envelope box, CIMColor color)
    {
        var symbol = SymbolFactory.Instance.ConstructPolygonSymbol(color, SimpleFillStyle.Solid,
            SymbolFactory.Instance.ConstructStroke(color, 0, SimpleLineStyle.Null));
        ElementFactory.Instance.CreateGraphicElement(layout, PolygonBuilderEx.CreatePolygon(box), symbol, name, false);
    }

    private static string Label(JsonElement request, string key, int max)
    {
        var text = request.GetProperty(key).GetString()?.Trim() ?? "";
        if (text.Length > max || text.Any(char.IsControl) || text.Contains('<') || text.Contains('>'))
            throw new ArgumentException($"{key} 仅允许不超过 {max} 字的单行纯文本。");
        return text;
    }

    private static string OutputBase(JsonElement request)
    {
        var file = request.GetProperty("output_base").GetString() ?? "";
        if (!Path.IsPathFullyQualified(file) || file.Length < 4 || file[1] != ':' ||
            file.Substring(2).Contains(':') || new DriveInfo(file.Substring(0, 1)).DriveType != DriveType.Fixed ||
            !Directory.Exists(Path.GetDirectoryName(file)) || string.IsNullOrWhiteSpace(Path.GetFileName(file)) ||
            Path.HasExtension(file))
            throw new ArgumentException("请提供本地已有目录中的文件名，不带扩展名。");
        file = Path.GetFullPath(file);
        if (File.Exists(file + ".png") || File.Exists(file + ".pdf"))
            throw new IOException("导出目标已存在，请使用新名称。");
        return file;
    }

    internal static object Create(MapView view, JsonElement request, CancellationToken stop)
    {
        var title = Label(request, "title", 24);
        var subtitle = Label(request, "subtitle", 52);
        var dpi = request.GetProperty("dpi").GetInt32();
        if (title.Length == 0 || dpi is < 96 or > 600)
            throw new ArgumentException("需要标题和 96 至 600 之间的 DPI。");
        var file = OutputBase(request);
        if (view.Map.MapType != MapType.Map)
            throw new ArgumentException("请激活二维地图。");

        var theme = request.GetProperty("theme").GetString();
        var paper = request.GetProperty("paper").GetString();
        var orientation = request.GetProperty("orientation").GetString();
        var side = request.GetProperty("legend_position").GetString();
        if (paper is not ("A4" or "A3") || orientation is not ("landscape" or "portrait")
            || side is not ("left" or "right"))
            throw new ArgumentException("请检查纸张、方向和图例位置。");
        var hex = theme switch
        {
            "guide" => "#0D7F7A",
            "academic" => "#262626",
            "planning" => "#155289",
            "resources" => "#326145",
            _ => throw new ArgumentException("未知制图模板。")
        };
        hex = request.GetProperty("accent_color").GetString() ?? hex;
        if (hex.Length != 7 || hex[0] != '#' || !hex.Skip(1).All(Uri.IsHexDigit))
            throw new ArgumentException("主题色格式为 #RRGGBB。");
        int rgb = Convert.ToInt32(hex.Substring(1), 16);
        int red = rgb >> 16, green = (rgb >> 8) & 255, blue = rgb & 255;
        var colors = ColorFactory.Instance;
        var accent = colors.CreateRGBColor(red, green, blue);
        var black = colors.CreateRGBColor(30, 33, 35);
        var white = colors.CreateRGBColor(255, 255, 255);
        var contrast = red * 299 + green * 587 + blue * 114 > 145000 ? black : white;
        var portrait = orientation == "portrait";
        double width = portrait ? 210 : 297, height = portrait ? 297 : 210;
        double factor = paper == "A3" ? 297.0 / 210 : 1;
        double pageWidth = Math.Round(width * factor), pageHeight = Math.Round(height * factor);
        // 使用 A4 毫米坐标，按实际纸张等比放大。
        Envelope Rect(double x, double y, double right, double top) =>
            Box(x * factor, y * factor, right * factor, top * factor);

        var styles = Project.Current.GetItems<StyleProjectItem>().ToList();
        var arrows = styles.SelectMany(s => s.SearchNorthArrows("")).ToList();
        var scales = styles.SelectMany(s => s.SearchScaleBars("")).ToList();
        var north = arrows.FirstOrDefault(s => s.Name.Contains("North 1")) ?? arrows.FirstOrDefault();
        var scale = scales.FirstOrDefault(s => s.Name.Contains("Alternating")) ?? scales.FirstOrDefault();
        if (north == null || scale == null)
            throw new InvalidOperationException("请为工程添加 ArcGIS 2D 样式以提供指北针和比例尺。");
        stop.ThrowIfCancellationRequested();
        var layout = LayoutFactory.Instance.CreateLayout(pageWidth, pageHeight, LinearUnit.Millimeters);
        var names = Project.Current.GetItems<LayoutProjectItem>().Select(i => i.Name)
            .ToHashSet(StringComparer.OrdinalIgnoreCase);
        var layoutName = title;
        for (int n = 2; names.Contains(layoutName); n++)
            layoutName = $"{title} ({n})";
        layout.SetName(layoutName);
        void Caption(string id, string text, double x, double y, double size, CIMColor color,
            bool bold = false, bool center = false) =>
            Text(layout, id, text, x * factor, y * factor, size * factor, color, bold, center);
        bool academic = theme == "academic", planning = theme == "planning";
        var ink = academic ? black : colors.CreateRGBColor(24, 55, 70);
        var muted = colors.CreateRGBColor(75, 88, 95);
        double top = height - 36;
        if (planning)
            Fill(layout, "标题底色", Rect(12, top + 3, width - 12, height - 7), accent);
        else if (academic)
            Fill(layout, "标题细线", Rect(12, top + 3, width - 12, top + 3.4), accent);
        else
            Fill(layout, "标题色条", Rect(12, top + 8, 13.6, height - 10), accent);
        double titleX = academic ? width / 2 : 18;
        Caption("标题", title, titleX, top + 16, portrait ? 19 : 23, planning ? contrast : ink, true, academic);
        if (subtitle.Length > 0)
            Caption("副标题", subtitle, titleX, top + 8, portrait ? 9 : 10, planning ? contrast : muted, false, academic);
        if (!portrait && !academic)
            Caption("页眉", paper + "   /   " + dpi + " DPI", 251, top + 18, 10, planning ? contrast : ink, true);
        bool left = side == "left";
        double panel = left ? 12 : 232;
        if (!academic)
            Fill(layout, "图例底色", portrait ? Rect(12, 30, 198, 100) : Rect(panel, 30, panel + 53, 174),
                theme == "resources" ? colors.CreateRGBColor(239, 242, 225) :
                colors.CreateRGBColor(232 + red / 12, 232 + green / 12, 232 + blue / 12));
        if (theme == "resources")
            Fill(layout, "页脚色带", Rect(12, 25, width - 12, 26.5), accent);
        var mapBox = portrait ? Rect(12, 104, 198, top) : left ? Rect(69, 30, 285, top) : Rect(12, 30, 228, top);
        var frame = ElementFactory.Instance.CreateMapFrameElement(layout, mapBox, view.Map, "主图", false);
        frame.SetCamera(view.Extent);
        double legendX = portrait ? (left ? 19 : 54) : panel + 7;
        double legendY = portrait ? 85 : 131;
        Caption("图例标题", "图  例", legendX, legendY, 13, ink, true);
        Fill(layout, "分隔线", Rect(legendX, legendY - 5, legendX + (portrait ? 137 : 39), legendY - 4.55), accent);
        var elements = ElementFactory.Instance;
        var legend = elements.CreateMapSurroundElement(layout, Rect(legendX, 34, legendX + (portrait ? 137 : 42), legendY - 10),
            new LegendInfo { MapFrameName = frame.Name }, "图例", false);
        var def = (CIMLegend)legend.GetDefinition();
        def.ShowTitle = false;
        def.ItemGap = 9;
        if (portrait)
        {
            def.FittingStrategy = LegendFittingStrategy.AdjustColumnsAndSize;
            def.BalanceColumns = true;
        }
        foreach (var item in def.Items)
            item.ShowHeading = false;
        legend.SetDefinition(def);
        double arrow = portrait ? (left ? 171 : 26) : panel + 20;
        double arrowY = portrait ? 52 : 142;
        elements.CreateMapSurroundElement(layout, Rect(arrow, arrowY, arrow + 13, arrowY + 26),
            new NorthArrowInfo { MapFrameName = frame.Name, NorthArrowStyleItem = north }, "指北针", false);
        var bar = elements.CreateMapSurroundElement(layout, Rect(12, 12, 78, 20),
            new ScaleBarInfo { MapFrameName = frame.Name, ScaleBarStyleItem = scale }, "比例尺", false);
        var scaleDef = (CIMScaleBar)bar.GetDefinition();
        bool useKm = frame.Camera.Scale >= 100000;
        scaleDef.Units = useKm ? LinearUnit.Kilometers : LinearUnit.Meters;
        scaleDef.UnitLabel = useKm ? "km" : "m";
        // 将刻度收敛到易读的 1、2、2.5、5 倍数。
        double target = frame.Camera.Scale * factor * 0.015 / (useKm ? 1000 : 1);
        double power = Math.Pow(10, Math.Floor(Math.Log10(target)));
        var nice = new[] { 1.0, 2.0, 2.5, 5.0, 10.0 }.LastOrDefault(n => n * power <= target, 1.0);
        scaleDef.FittingStrategy = ScaleBarFittingStrategy.AdjustFrame;
        scaleDef.LabelFrequency = ScaleBarFrequency.Divisions;
        scaleDef.Divisions = 4;
        scaleDef.Division = nice * power;
        bar.SetDefinition(scaleDef);
        Caption("坐标系", $"WKID  {view.Map.SpatialReference.Wkid}", width - 62, 14, 10, muted);
        Caption("比例", "1 : <dyn type=\"mapFrame\" name=\"主图\" property=\"scale\" />", portrait ? 89 : 102, 14, 10, ink, true);
        Export(layout, file, dpi, stop);
        if (request.TryGetProperty("open_layout", out var show) && show.GetBoolean())
            System.Windows.Application.Current.Dispatcher.InvokeAsync(
                () => ArcGIS.Desktop.Framework.FrameworkApplication.Panes.CreateLayoutPaneAsync(layout));
        return new
        {
            status = "success",
            layout = layout.Name,
            png = file + ".png",
            pdf = file + ".pdf",
            dpi,
            theme,
            paper,
            orientation,
            legend_position = side,
            accent_color = hex,
            width_mm = pageWidth,
            height_mm = pageHeight,
            elements = layout.GetElements().Select(e => e.Name).ToArray()
        };
    }

    private static void Export(Layout layout, string file, int dpi, CancellationToken stop)
    {
        var temp = Path.Combine(Path.GetDirectoryName(file)!, Guid.NewGuid().ToString("N"));
        try
        {
            stop.ThrowIfCancellationRequested();
            layout.Export(new PNGFormat { OutputFileName = temp + ".png", Resolution = dpi });
            stop.ThrowIfCancellationRequested();
            layout.Export(new PDFFormat
            {
                OutputFileName = temp + ".pdf",
                Resolution = dpi,
                DoEmbedFonts = true,
                HasGeoRefInfo = true
            });
            stop.ThrowIfCancellationRequested();
            File.Move(temp + ".png", file + ".png");
            File.Move(temp + ".pdf", file + ".pdf");
        }
        finally
        {
            File.Delete(temp + ".png");
            File.Delete(temp + ".pdf");
        }
    }
}
