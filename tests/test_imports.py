# -*- coding: utf-8 -*-
"""Import smoke tests for every package module."""

import importlib
import unittest

MODULES = [
    "auto_paodao.paths",
    "auto_paodao.config",
    "auto_paodao.vision.image_io",
    "auto_paodao.vision.capture",
    "auto_paodao.vision.infer",
    "auto_paodao.vision.image_processing",
    "auto_paodao.vision.ocr",
    "auto_paodao.vision.superpoint",
    "auto_paodao.vision.yolo",
    "auto_paodao.vision.yolo_legacy",
    "auto_paodao.control.windows",
    "auto_paodao.control.mouse",
    "auto_paodao.control.window",
    "auto_paodao.runtime.support",
    "auto_paodao.runtime.combat",
    "auto_paodao.runtime.direction",
    "auto_paodao.runtime.direction_tool",
    "auto_paodao.flows.auto_flow",
    "auto_paodao.flows.auto_pick",
    "auto_paodao.flows.auto_run",
    "auto_paodao.flows.auto_exit",
    "auto_paodao.flows.department",
    "auto_paodao.flows.item_sale",
    "auto_paodao.flows.steam_login",
    "auto_paodao.flows.remote_client",
    "auto_paodao.ui.main_window",
]


class TestImports(unittest.TestCase):
    def test_all_modules_import(self):
        for name in MODULES:
            with self.subTest(module=name):
                importlib.import_module(name)


if __name__ == "__main__":
    unittest.main()
