# -*- coding: utf-8 -*-
"""Tests for central path resolution and required data files."""

import os
import unittest

from auto_paodao import config, paths


class TestPaths(unittest.TestCase):
    def test_project_root(self):
        self.assertTrue(os.path.isdir(paths.PROJECT_ROOT))
        self.assertTrue(os.path.isdir(os.path.join(paths.PROJECT_ROOT, "auto_paodao")))
        self.assertTrue(os.path.isdir(os.path.join(paths.PROJECT_ROOT, "assets")))

    def test_resource_root(self):
        self.assertTrue(os.path.isdir(paths.RESOURCE_ROOT))
        self.assertEqual(paths.RESOURCE_ROOT, paths.PROJECT_ROOT)

    def test_asset_directories(self):
        for directory in (paths.ASSETS_DIR, paths.TEMPLATES_DIR, paths.SPAWN_TEMPLATES_DIR,
                          paths.POINT_TEMPLATES_DIR, paths.ROUTE_TEMPLATES_DIR):
            self.assertTrue(os.path.isdir(directory), directory)

    def test_config_templates_exist(self):
        self.assertTrue(os.path.isfile(config.BLOOD_TEMPLATE_PATH))
        self.assertTrue(os.path.isfile(config.VISUAL_ASTAR_ROUTE_SOURCE))
        self.assertTrue(os.path.isfile(config.VISUAL_ASTAR_ROUTE_BINARY))
        self.assertTrue(os.path.isfile(config.SPAWN_LEFT_POINT_PATH))
        self.assertTrue(os.path.isfile(config.SPAWN_RIGHT_POINT_PATH))
        self.assertTrue(os.path.isdir(config.SPAWN_TEMPLATE_DIR))

    def test_direction_data_exists(self):
        for candidate in config.DIRTPL_TXT_CANDIDATES:
            path = candidate if os.path.isabs(candidate) else os.path.join(paths.RESOURCE_ROOT, candidate)
            self.assertTrue(os.path.isfile(path), path)

    def test_models_exist(self):
        self.assertTrue(os.path.isfile(os.path.join(paths.MODELS_DIR, "combat_320.onnx")))
        self.assertTrue(os.path.isfile(os.path.join(paths.MODELS_DIR, "superpoint.onnx")))
        self.assertTrue(os.path.isfile(os.path.join(paths.MODELS_DIR, "superpoint_lightglue.onnx")))
        resolved = config.AUTO_COMBAT_MODEL_PATH
        if not os.path.isabs(resolved):
            resolved = os.path.join(paths.RESOURCE_ROOT, resolved)
        self.assertTrue(os.path.isfile(resolved), resolved)

    def test_astar_tool_exists(self):
        self.assertTrue(os.path.isfile(os.path.join(paths.TOOLS_DIR, "astar", "astar1.py")))

    def test_runtime_dir_is_writable_path(self):
        created = paths.ensure_runtime_dir()
        self.assertTrue(os.path.isdir(created))


if __name__ == "__main__":
    unittest.main()
