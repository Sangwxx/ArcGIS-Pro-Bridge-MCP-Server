"""桌面测试只连接真实 Pro 实例。未指定进程时跳过依赖桌面的用例。"""

import asyncio
import os
import sys
import unittest
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from arcgis_desktop import read_active_map, update_active_map


class DesktopTests(unittest.TestCase):
    def test_invalid_pid_never_falls_back_to_active_window(self):
        self.assertEqual(read_active_map(-1)["status"], "unavailable")

    @unittest.skipUnless(os.getenv("PROBRIDGE_TEST_PID"), "需指定真实 ArcGIS Pro 进程")
    def test_live_map(self):
        pid = int(os.environ["PROBRIDGE_TEST_PID"])
        data = read_active_map(pid)
        self.assertEqual(data["status"], "success", data)
        self.assertEqual(data["process_id"], pid)
        self.assertEqual(data["map"]["layer_count"], len(data["map"]["layers"]))
        for selection in data["map"]["selection"]:
            self.assertEqual(len(selection["object_ids"]), min(100, selection["count"]))
        asyncio.run(self.check_stdio(pid, data))

    async def check_stdio(self, pid, expected):
        program = Path(__file__).resolve().parents[1] / "arcgis_mcp_server.py"
        params = StdioServerParameters(command=sys.executable, args=[str(program)])
        async with (
            asyncio.timeout(45),
            stdio_client(params) as (read, write),
            ClientSession(read, write) as client,
        ):
            await client.initialize()
            result = await client.call_tool("read_active_map", {"process_id": pid})
            self.assertFalse(result.isError)
            self.assertEqual(result.structuredContent["read_mode"], "live_desktop")
            for field in ("name", "wkid", "selection_count", "selection"):
                self.assertEqual(result.structuredContent["map"][field], expected["map"][field])

    def test_invalid_parameters_are_rejected_before_io(self):
        for args in (
            {"action": "visibility", "layer_id": "x"},
            {"action": "clear_selection", "layer_id": "x", "visible": False},
            {"action": "select", "layer_id": "x", "object_ids": []},
            {"action": "select", "layer_id": "x", "object_ids": [-1]},
            {"action": "select", "layer_id": "x", "object_ids": list(range(101))},
            {"action": "add_layer", "layer_id": "x", "path": "data.shp"},
        ):
            with self.subTest(args=args):
                self.assertEqual(update_active_map(1, "map", **args)["status"], "error")

    @unittest.skipUnless(os.getenv("PROBRIDGE_CONTROL_PID"), "需显式指定可更改的测试窗口")
    def test_control_roundtrip(self):
        pid = int(os.environ["PROBRIDGE_CONTROL_PID"])
        asyncio.run(self.check_visible(pid))

    async def check_visible(self, pid):
        program = Path(__file__).resolve().parents[1] / "arcgis_mcp_server.py"
        params = StdioServerParameters(command=sys.executable, args=[str(program)])
        async with (
            asyncio.timeout(60),
            stdio_client(params) as (read, write),
            ClientSession(read, write) as client,
        ):
            await client.initialize()
            state = read_active_map(pid)
            self.assertEqual(state["project"]["name"], "ControlsTest.aprx")
            m = state["map"]
            layer = next(item for item in m["layers"] if item["name"] == "BridgePoints")

            def visible():
                return next(
                    item["visible"]
                    for item in read_active_map(pid)["map"]["layers"]
                    if item["layer_id"] == layer["layer_id"]
                )

            args = dict(
                process_id=pid,
                map_id=m["map_id"],
                layer_id=layer["layer_id"],
                action="visibility",
                visible=not layer["visible"],
            )
            stale = await client.call_tool("update_active_map", {**args, "map_id": "stale"})
            self.assertEqual(stale.structuredContent["status"], "error")
            self.assertEqual(visible(), layer["visible"])
            try:
                changed = await client.call_tool("update_active_map", args)
                self.assertEqual(changed.structuredContent["status"], "success")
                self.assertNotEqual(visible(), layer["visible"])
            finally:
                await client.call_tool("update_active_map", {**args, "visible": layer["visible"]})
            self.assertEqual(visible(), layer["visible"])
