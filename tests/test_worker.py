import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import arcgis_mcp_server as server
from arcgis_worker import ArcPyWorker


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        server.clear_discovery_cache()
        self.addCleanup(server.clear_discovery_cache)

    def test_registry_without_manual_configuration(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(os.environ, {}, clear=True),
            patch.object(server, "winreg") as registry,
        ):
            path = Path(folder) / server.ARCGIS_PYTHON_RELATIVE_PATHS[0]
            path.parent.mkdir(parents=True)
            path.touch()
            registry.OpenKey.side_effect = [OSError(), MagicMock()]
            registry.QueryValueEx.return_value = (folder, 1)
            info = server.discover_arcgis_pro_python()
            self.assertEqual(info.python_executable, str(path.resolve()))
            self.assertTrue(info.source.startswith("registry:"))
            self.assertEqual(server.discover_arcgis_pro_python(), info)
            self.assertEqual(registry.OpenKey.call_count, 2)

    def test_no_guessed_install_dir(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(server, "winreg", None),
            patch.object(Path, "is_file", return_value=True),
            self.assertRaises(server.ArcGISDiscoveryError),
        ):
            server.discover_arcgis_pro_python()

    def test_generated_config(self):
        result = subprocess.run(  # noqa: S603
            [sys.executable, server.__file__, "--config"], check=True, capture_output=True
        )
        entry = json.loads(result.stdout)["mcpServers"]["arcgis-pro-bridge"]
        self.assertEqual(
            entry, {"command": sys.executable, "args": [str(Path(server.__file__).resolve())]}
        )


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.worker = ArcPyWorker()
        self.addCleanup(self.worker.close)
        patcher = patch.object(server, "worker", self.worker)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_script(self, code, timeout=10):
        return server.run_in_arcgis_env(
            code,
            python_executable=sys.executable,
            require_arcpy=False,
            reuse_worker=True,
            timeout_seconds=timeout,
        )

    def test_namespace_and_process_reuse(self):
        first = self.run_script("import os; x=1; set_result(os.getpid())")
        second = self.run_script("import os; set_result([os.getpid(), 'x' in globals()])")
        self.assertEqual(second.data, [first.data, False])
        self.assertNotEqual(first.data, os.getpid())

    def test_timeout_restarts_without_replaying(self):
        result = self.run_script("import time; time.sleep(20)", 0.1)
        self.assertEqual(result.error["type"], "TimeoutExpired")
        self.assertEqual(self.run_script("set_result(42)").data, 42)

    def test_error_releases_worker(self):
        result = self.run_script("raise ValueError('出错')")
        self.assertEqual(result.error["type"], "ValueError")
        self.assertIsNone(self.worker._process)
        self.assertEqual(self.run_script("set_result('成功')").data, "成功")

    def test_idle_releases_worker(self):
        # 直接等待回收完成，避免短计时器在测试获取引用之前已经释放。
        done = threading.Event()
        expire = self.worker._expire

        def mark_expired():
            expire()
            done.set()

        self.worker.idle_seconds = 0.1
        with patch.object(self.worker, "_expire", mark_expired):
            self.assertEqual(self.run_script("set_result(1)").data, 1)
            self.assertTrue(done.wait(timeout=5))
        self.assertIsNone(self.worker._process)
        self.assertIsNone(self.worker._root)

    def test_custom_code_keeps_one_shot_isolation(self):
        with patch.object(
            server, "run_in_arcgis_env", side_effect=server.ArcGISDiscoveryError
        ) as run:
            server.execute_arcpy_code("pass")
            self.assertFalse(run.call_args.kwargs.get("reuse_worker", False))
