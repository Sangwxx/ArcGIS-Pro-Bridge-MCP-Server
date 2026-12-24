import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from test_arcgis_mcp_server import create_sample_aprx

import arcgis_aprx_archive as archive
import arcgis_mcp_server as server
from arcgis_progress import progress_tool, track_process


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "道路.aprx"
        create_sample_aprx(self.path)
        archive._cache.clear()
        self.addCleanup(archive._cache.clear)

    def test_summary_cache_isolated_invalidated_and_never_uses_arcpy(self):
        with (
            patch.object(server, "run_in_arcgis_env") as run,
            patch.object(
                archive.AprxArchiveReader,
                "summary",
                autospec=True,
                side_effect=archive.AprxArchiveReader.summary,
            ) as read,
        ):
            data = server.inspect_project_context(str(self.path), summary_only=True)["data"]
            self.assertEqual(data["maps"][0]["wkid"], 4490)
            data["maps"].clear()
            second = archive.read_project_summary(str(self.path))
            self.assertEqual(second["maps"][0]["layers"], ["道路"])
            self.assertEqual(read.call_count, 1)
            stamp = self.path.stat().st_mtime_ns + 2_000_000_000
            os.utime(self.path, ns=(stamp, stamp))
            archive.read_project_summary(str(self.path))
            self.assertEqual(read.call_count, 2)
            self.path.unlink()
            with self.assertRaises(FileNotFoundError):
                archive.read_project_summary(str(self.path))
            run.assert_not_called()

    def test_summary_caps_layer_names(self):
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr(
                "Index.json", json.dumps({"Nodes": [{"NodeType": "Map", "FileName": "m.json"}]})
            )
            z.writestr("GISProject.json", "{}")
            z.writestr("m.json", json.dumps({"layers": ["l.json"] * 21}))
            z.writestr("l.json", '{"name":"x"}')
        m = archive.read_project_summary(str(self.path))["maps"][0]
        self.assertEqual((m["layer_count"], len(m["layers"]), m["omitted"]), (21, 20, 1))

    def test_detail_flags_and_verification_are_independent(self):
        path = str(self.path)
        self.assertIsNone(
            server.inspect_project_context(path)["data"]["project"]["broken_layer_count"]
        )
        for fields in (False, True):
            data = server.list_gis_layers(path, include_fields=fields)["data"]
            self.assertEqual(bool(data["maps"][0]["layers"][0]["fields"]), fields)
        with patch.object(
            server,
            "run_in_arcgis_env",
            return_value=server.ArcPyExecutionResult(
                "success", 0, "python", "", "", data={"live": True}
            ),
        ) as run:
            for _ in range(2):
                self.assertTrue(
                    server.inspect_project_context(path, verify_sources=True)["data"]["live"]
                )
            self.assertEqual(run.call_count, 2)
            self.assertEqual(
                server.inspect_project_context(path, summary_only=True, verify_sources=True)[
                    "status"
                ],
                "error",
            )

    def test_cache_respects_budget(self):
        with patch.object(archive, "_MAX_BYTES", 1):
            archive.read_project_summary(str(self.path))
            self.assertFalse(archive._cache)

    def test_standalone_reader_uses_only_standard_library(self):
        output = subprocess.check_output(  # noqa: S603
            [sys.executable, "-I", "-S", "-X", "utf8", archive.__file__, self.path]
        )
        self.assertEqual(json.loads(output), archive.read_project_summary(str(self.path)))


class ProgressTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_terminates_only_tracked_process(self):
        ready = threading.Event()
        stopped = threading.Event()
        app = MagicMock()
        app.get_context.return_value.report_progress = AsyncMock()

        @progress_tool(app)
        def wait_for_result():
            with subprocess.Popen([sys.executable, "-c", "import time;time.sleep(15)"]) as proc:  # noqa: S603
                with track_process(proc):
                    ready.set()
                    proc.wait()
            stopped.set()
            return {"status": "error"}

        invoke = app.tool.return_value.call_args.args[0]
        task = asyncio.create_task(invoke())
        self.assertTrue(await asyncio.to_thread(ready.wait, 5))
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(await asyncio.to_thread(stopped.wait, 5))
