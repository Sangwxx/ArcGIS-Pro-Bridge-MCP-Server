"""制图测试。实机用例仅操作显式指定的演示工程。"""

import asyncio
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from arcgis_desktop import export_map_layout, style_active_layer


class CartographyTests(unittest.TestCase):
    def test_reject_invalid_layout_settings_before_connecting(self):
        for title, dpi in [("", 300), ("x" * 25, 300), ("图", 95), ("图", 601)]:
            with self.subTest(title=title, dpi=dpi):
                self.assertEqual(
                    export_map_layout(1, "map", title, "out", dpi=dpi)["status"], "error"
                )

    def test_reject_invalid_layout_options(self):
        for key, value in [
            ("theme", "other"),
            ("paper", "A0"),
            ("orientation", "flat"),
            ("legend_position", "top"),
            ("accent_color", "#BAD"),
            ("accent_color", "123456"),
        ]:
            with self.subTest(key=key, value=value):
                result = export_map_layout(1, "m", "图", "out", **{key: value})
                self.assertEqual(result["status"], "error")

    def test_require_label_field(self):
        self.assertEqual(style_active_layer(1, "map", "layer", "labels")["status"], "error")

    def test_reject_invalid_class_count(self):
        for n in [1, 8]:
            result = style_active_layer(1, "map", "layer", "graduated", "Capacity", n)
            self.assertEqual(result["status"], "error")

    @unittest.skipUnless(os.getenv("PROBRIDGE_PARK_PID"), "需提供专用栖湾公园演示工程")
    def test_live_cartography(self):
        asyncio.run(self.verify(int(os.environ["PROBRIDGE_PARK_PID"])))

    async def verify(self, pid):
        program = Path(__file__).resolve().parents[1] / "arcgis_mcp_server.py"
        server = StdioServerParameters(command=sys.executable, args=[str(program)])
        with tempfile.TemporaryDirectory() as folder:
            async with (
                asyncio.timeout(200),
                stdio_client(server) as (reader, writer),
                ClientSession(reader, writer) as client,
            ):
                await client.initialize()

                async def call(tool, **kwargs):
                    response = await client.call_tool(tool, dict(process_id=pid, **kwargs))
                    self.assertFalse(response.isError, response)
                    return response.structuredContent

                data = await call("read_active_map")
                self.assertEqual(data["project"]["name"], "Park.aprx")
                m = data["map"]
                self.assertEqual(m["name"], "栖湾公园")
                station = next(layer for layer in m["layers"] if layer["name"] == "沿途站点")
                target = dict(map_id=m["map_id"], layer_id=station["layer_id"])

                async def style(mode, **kwargs):
                    return await call("style_active_layer", **target, mode=mode, **kwargs)

                fields = await style("fields")
                self.assertIn("Place", {f["name"] for f in fields["fields"]})
                self.assertEqual((await style("graduated", field="Place"))["status"], "error")
                self.assertEqual(
                    len((await style("graduated", field="Capacity", classes=4))["labels"]), 4
                )
                self.assertFalse((await style("hide_labels"))["visible"])
                self.assertTrue((await style("labels", field="Place"))["visible"])
                self.assertEqual(
                    set((await style("categories", field="Kind"))["labels"]), {"观景台", "驿站"}
                )
                base = Path(folder) / "测试导览"
                args = dict(map_id=m["map_id"], title="布局检查", output_base=str(base), dpi=96)
                first = await call("export_map_layout", **args)
                self.assertEqual(first["status"], "success", first)
                self.assertTrue({"图例", "指北针", "比例尺", "主图"}.issubset(first["elements"]))
                for ext, magic in (("png", b"\x89PNG"), ("pdf", b"%PDF")):
                    self.assertTrue(base.with_suffix("." + ext).read_bytes().startswith(magic))
                self.assertEqual((await call("export_map_layout", **args))["status"], "error")

                for theme, paper, orientation, w, h in [
                    ("academic", "A4", "landscape", 297, 210),
                    ("planning", "A3", "landscape", 420, 297),
                    ("resources", "A4", "portrait", 210, 297),
                ]:
                    path = Path(folder) / theme
                    result = await call(
                        "export_map_layout",
                        map_id=m["map_id"],
                        title="图" * 24,
                        subtitle="例" * 52,
                        output_base=str(path),
                        dpi=96,
                        theme=theme,
                        paper=paper,
                        orientation=orientation,
                        legend_position="left",
                        accent_color="#17486C",
                    )
                    self.assertEqual(result["status"], "success", result)
                    self.assertEqual((result["width_mm"], result["height_mm"]), (w, h))
                    self.assertEqual(result["theme"], theme)
                    self.assertEqual(result["accent_color"], "#17486C")
                    self.assertEqual(result["legend_position"], "left")
                    pixels = struct.unpack(">II", path.with_suffix(".png").read_bytes()[16:24])
                    for actual, mm in zip(pixels, (w, h), strict=True):
                        self.assertAlmostEqual(actual, mm * 96 / 25.4, delta=1)
                    self.assertTrue(path.with_suffix(".pdf").read_bytes().startswith(b"%PDF"))
