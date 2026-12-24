import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import AnyUrl
from test_arcgis_mcp_server import create_sample_aprx

import arcgis_mcp_server as server
from arcgis_runtime_utils import build_execution_hint, collect_runtime_context


class RuntimeTests(unittest.TestCase):
    def test_explicit_python_skips_registry(self):
        self.addCleanup(server.clear_discovery_cache)
        server.clear_discovery_cache()
        with (
            patch.dict(os.environ, {"ARCGIS_PRO_PYTHON": sys.executable}),
            patch.object(server, "_iter_registry_install_dirs") as registry,
        ):
            info = server.discover_arcgis_pro_python()
            self.assertEqual(info.source, "env:ARCGIS_PRO_PYTHON")
            registry.assert_not_called()

    def test_directory_is_not_an_interpreter(self):
        self.addCleanup(server.clear_discovery_cache)
        server.clear_discovery_cache()
        with (
            patch.dict(os.environ, {"ARCGIS_PRO_PYTHON": str(Path.cwd())}),
            patch.object(server, "_iter_install_dirs", return_value=[]),
            self.assertRaises(server.ArcGISDiscoveryError),
        ):
            server.discover_arcgis_pro_python()

    def test_timeout_is_json_serializable(self):
        error = subprocess.TimeoutExpired("python", 1, output="处理中".encode(), stderr=b"\xff")
        with patch.object(subprocess, "Popen") as popen:
            process = popen.return_value.__enter__.return_value
            process.communicate.side_effect = [error, ("", "")]
            result = server.run_in_arcgis_env("pass", python_executable=sys.executable)
        self.assertEqual(result.stdout, "处理中")
        self.assertEqual(result.stderr, "\ufffd")
        self.assertEqual(
            json.loads(json.dumps(server.result_to_dict(result)))["error"]["type"], "TimeoutExpired"
        )

    def test_debug_context_hides_client_and_package_manager_values(self):
        context = collect_runtime_context({"UV_INDEX_URL": "private", "TRAE_TOKEN": "private"})
        self.assertEqual(context["interesting_env"], {"UV_INDEX_URL": "***", "TRAE_TOKEN": "***"})

    def test_missing_arcpy_hint(self):
        self.assertIn(
            "ArcGIS Pro", build_execution_hint("", {"message": "No module named 'arcpy'"})
        )


class ProtocolTests(unittest.TestCase):
    def test_stdio_tool_and_resource(self):
        asyncio.run(self.check_stdio())

    async def check_stdio(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder) / "城市 工程.aprx"
            create_sample_aprx(project)
            params = StdioServerParameters(
                command=sys.executable, args=[str(Path(server.__file__).resolve())], cwd=folder
            )
            async with (
                asyncio.timeout(45),
                stdio_client(params) as (read, write),
                ClientSession(read, write) as client,
            ):
                await client.initialize()
                names = {tool.name for tool in (await client.list_tools()).tools}
                self.assertIn("doctor", names)
                self.assertNotIn("generate_sync_plan", names)
                ping = await client.call_tool("ping", {})
                self.assertEqual(ping.structuredContent["status"], "ok")
                events = []

                async def progress(value, total, message):
                    events.append((value, message))

                layers = await client.call_tool(
                    "list_gis_layers", {"project_path": str(project)}, progress_callback=progress
                )
                self.assertEqual(events[0][0], 0)
                self.assertIn("success", events[-1][1])
                self.assertFalse(layers.isError)
                payload = layers.structuredContent
                self.assertEqual(payload["data"]["maps"][0]["layers"][0]["name"], "道路")
                self.assertNotIn("data", payload["execution"])
                resource = await client.read_resource(AnyUrl(payload["resource_uri"]))
                self.assertEqual(json.loads(resource.contents[0].text)["data"], payload["data"])
