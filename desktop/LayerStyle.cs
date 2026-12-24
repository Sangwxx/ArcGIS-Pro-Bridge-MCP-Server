using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using ArcGIS.Core.CIM;
using ArcGIS.Core.Data;
using ArcGIS.Desktop.Mapping;

namespace ProBridge;

[System.Runtime.Versioning.SupportedOSPlatform("windows8.1")]
internal static class LayerStyle
{
    private static CIMColor Rgb(int value) =>
        ColorFactory.Instance.CreateRGBColor(value >> 16, value >> 8 & 255, value & 255);

    private static readonly int[] Palette =
        { 0x125571, 0xe78332, 0x029780, 0x9764a2, 0xc34650, 0x5894cd, 0xb49435, 0x475365 };

    public static object Apply(Layer layer, JsonElement request)
    {
        if (layer is not FeatureLayer fl)
            throw new ArgumentException("仅支持要素图层。");
        var mode = request.GetProperty("mode").GetString();
        if (mode == "hide_labels")
        {
            fl.SetLabelVisibility(false);
            return new { status = "success", mode, visible = fl.IsLabelVisible };
        }

        var fields = fl.GetFieldDescriptions();
        if (mode == "fields")
            return new { status = "success", fields = fields.Select(f => new { name = f.Name, type = f.Type.ToString() }).ToArray() };
        var name = request.GetProperty("field").GetString();
        var field = fields.SingleOrDefault(f => string.Equals(f.Name, name, StringComparison.OrdinalIgnoreCase))
            ?? throw new ArgumentException("未找到指定字段。请先查询 fields 获取实际字段名。");
        name = field.Name;
        if (mode == "labels")
        {
            // 只使用实际字段名，避免让调用方提交任意标注表达式。
            if (fl.LabelClasses.Count() != 1)
                throw new ArgumentException("需要单个标注类，保留已有的多类标注配置。");
            var label = fl.LabelClasses.Single();
            var symbol = SymbolFactory.Instance.ConstructTextSymbol(Rgb(0x193647), 10, "Microsoft YaHei", "Bold");
            symbol.HaloSymbol = SymbolFactory.Instance.ConstructPolygonSymbol(Rgb(0xffffff),
                SimpleFillStyle.Solid, SymbolFactory.Instance.ConstructStroke(Rgb(0xffffff), 0, SimpleLineStyle.Null));
            symbol.HaloSize = 1.4;
            label.SetExpressionEngine(LabelExpressionEngine.Arcade);
            label.SetExpression("$feature[" + JsonSerializer.Serialize(name) + "]");
            label.SetTextSymbol(symbol);
            label.SetLabelVisibility(true);
            fl.SetLabelVisibility(true);
            return new { status = "success", mode, field = name, visible = fl.IsLabelVisible };
        }

        var template = fl.GetRenderer() switch
        {
            CIMSimpleRenderer single => single.Symbol,
            CIMClassBreaksRenderer gradedStyle => gradedStyle.Breaks?.FirstOrDefault()?.Symbol,
            CIMUniqueValueRenderer unique => unique.Groups?.FirstOrDefault()?.Classes?.FirstOrDefault()?.Symbol,
            _ => null
        };
        if (mode == "categories")
        {
            var definition = new UniqueValueRendererDefinition
            {
                ValueFields = new List<string> { name },
                ValuesLimit = Palette.Length + 1,
                SymbolTemplate = template
            };
            var renderer = (CIMUniqueValueRenderer)fl.CreateRenderer(definition);
            var classes = renderer.Groups.SelectMany(group => group.Classes).ToArray();
            if (classes.Length < 1 || classes.Length > Palette.Length)
                throw new ArgumentException("分类渲染支持 1 至 8 类，请选择类别较少的字段。");
            for (int i = 0; i < classes.Length; i++)
                classes[i].Symbol.Symbol.SetColor(Rgb(Palette[i]));
            renderer.UseDefaultSymbol = false;
            fl.SetRenderer(renderer);
            return new { status = "success", mode, field = name, labels = classes.Select(c => c.Label).ToArray() };
        }
        if (mode != "graduated")
            throw new ArgumentException("不支持的样式。");
        if (field.Type is not (FieldType.Double or FieldType.Single or FieldType.Integer or FieldType.SmallInteger))
            throw new ArgumentException("分级设色需要数值字段。");
        int count = request.GetProperty("classes").GetInt32();
        if (count is < 2 or > 7)
            throw new ArgumentException("分级数必须为 2 至 7。");
        var breaks = new GraduatedColorsRendererDefinition
        {
            ClassificationField = name,
            ClassificationMethod = ClassificationMethod.NaturalBreaks,
            BreakCount = count,
            SymbolTemplate = template
        };
        var graded = (CIMClassBreaksRenderer)fl.CreateRenderer(breaks);
        var items = graded.Breaks;
        if (items.Length < 2)
            throw new ArgumentException("数值差异不足以分级。");
        int[] colors = { 0xe3f4e5, 0xbce4ce, 0x83cbba, 0x4aafa9, 0x228990, 0x14637e, 0x173958 };
        for (int i = 0; i < items.Length; i++)
            items[i].Symbol.Symbol.SetColor(Rgb(colors[(int)Math.Round(6.0 * i / (items.Length - 1))]));
        fl.SetRenderer(graded);
        return new { status = "success", mode, field = name, labels = items.Select(c => c.Label).ToArray() };
    }
}
