# -*- coding: utf-8 -*-
"""Tests for the package layout and resource naming conventions."""

import os
import re
import unittest
from pathlib import Path

from auto_paodao import paths
from auto_paodao.flows import department

ROOT = Path(paths.PROJECT_ROOT)
PACKAGE = ROOT / "auto_paodao"

LEGACY_ROOT_FILES = [
    "auto_flow.py",
    "auto_pick.py",
    "auto_run.py",
    "auto_exit.py",
    "bumen.py",
    "steam_login.py",
    "paddle_ocr_binary.py",
    "autonav_config.py",
    "image_processing.py",
    "combat_runtime.py",
    "runtime_support.py",
    "windows_ops.py",
    "window_automation.py",
    "被控.py",
    "主UI.py",
    "物品出售.py",
]

EXPECTED_MODULES = [
    "auto_paodao/paths.py",
    "auto_paodao/config.py",
    "auto_paodao/ui/main_window.py",
    "auto_paodao/flows/auto_flow.py",
    "auto_paodao/flows/auto_pick.py",
    "auto_paodao/flows/auto_run.py",
    "auto_paodao/flows/auto_exit.py",
    "auto_paodao/flows/department.py",
    "auto_paodao/flows/item_sale.py",
    "auto_paodao/flows/steam_login.py",
    "auto_paodao/flows/remote_client.py",
    "auto_paodao/vision/capture.py",
    "auto_paodao/vision/infer.py",
    "auto_paodao/vision/image_processing.py",
    "auto_paodao/vision/ocr.py",
    "auto_paodao/vision/superpoint.py",
    "auto_paodao/vision/yolo.py",
    "auto_paodao/vision/yolo_legacy.py",
    "auto_paodao/control/windows.py",
    "auto_paodao/control/mouse.py",
    "auto_paodao/control/window.py",
    "auto_paodao/runtime/support.py",
    "auto_paodao/runtime/combat.py",
    "auto_paodao/runtime/direction.py",
    "auto_paodao/runtime/direction_tool.py",
]


class TestLayout(unittest.TestCase):
    def test_legacy_flat_modules_removed(self):
        for name in LEGACY_ROOT_FILES:
            self.assertFalse((ROOT / name).exists(), f"legacy file still present: {name}")

    def test_expected_modules_exist(self):
        for rel in EXPECTED_MODULES:
            self.assertTrue((ROOT / rel).is_file(), f"missing module: {rel}")

    def test_package_directories_exist(self):
        for rel in ("auto_paodao/flows", "auto_paodao/vision", "auto_paodao/control",
                    "auto_paodao/runtime", "auto_paodao/ui", "assets/templates",
                    "assets/spawn_templates", "assets/point_templates",
                    "assets/route_templates", "data", "models", "tools/astar",
                    "packaging", "tests"):
            self.assertTrue((ROOT / rel).is_dir(), f"missing directory: {rel}")

    def test_entry_points(self):
        self.assertTrue((ROOT / "main.py").is_file())
        self.assertTrue((ROOT / "auto_paodao" / "__main__.py").is_file())


class TestTemplateReferences(unittest.TestCase):
    KNOWN_OPTIONAL_MISSING = {"star_game.png"}

    def test_template_path_literals_exist(self):
        pattern = re.compile(r'(?<!_)template_path\("([^"]+)"\)')
        missing = []
        for py_file in PACKAGE.rglob("*.py"):
            text = py_file.read_text(encoding="utf-8")
            for match in pattern.finditer(text):
                name = match.group(1)
                if name in self.KNOWN_OPTIONAL_MISSING:
                    continue
                if not os.path.exists(os.path.join(paths.TEMPLATES_DIR, name)):
                    missing.append(f"{py_file.name}: {name}")
        self.assertEqual(missing, [], f"missing template files: {missing}")

    def test_department_aliases_exist(self):
        for display_name, file_stem in department.TEMPLATE_FILE_ALIASES.items():
            expected = Path(paths.TEMPLATES_DIR) / f"{file_stem}.png"
            self.assertTrue(expected.is_file(), f"missing template for {display_name}: {expected}")

    def test_department_stage_templates_exist(self):
        for item in department.ENTRY_STAGES:
            self.assertTrue(os.path.exists(item["path"]), item["path"])
        for flow in department.TASK_FLOWS:
            self.assertTrue(os.path.exists(flow["selector"]["path"]), flow["selector"]["path"])
            for step in flow["steps"]:
                self.assertTrue(os.path.exists(step["path"]), step["path"])
            for step in flow.get("in_progress_steps", []):
                self.assertTrue(os.path.exists(step["path"]), step["path"])


if __name__ == "__main__":
    unittest.main()
