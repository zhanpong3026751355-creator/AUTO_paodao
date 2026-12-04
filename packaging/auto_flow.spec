# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the one-shot auto flow executable."""

import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

a = Analysis(
    [os.path.join(ROOT, "auto_paodao", "flows", "auto_flow.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[
        (os.path.join(ROOT, "assets", "templates"), "assets/templates"),
        (os.path.join(ROOT, "assets", "spawn_templates"), "assets/spawn_templates"),
        (os.path.join(ROOT, "assets", "point_templates"), "assets/point_templates"),
        (os.path.join(ROOT, "assets", "route_templates"), "assets/route_templates"),
        (os.path.join(ROOT, "data", "delta_directions.txt"), "data"),
        (os.path.join(ROOT, "models", "combat_320.onnx"), "models"),
        (os.path.join(ROOT, "tools", "astar", "astar1.py"), "tools/astar"),
    ],
    hiddenimports=[
        "auto_paodao.paths",
        "auto_paodao.config",
        "auto_paodao.flows.auto_pick",
        "auto_paodao.flows.auto_run",
        "auto_paodao.flows.auto_exit",
        "auto_paodao.flows.department",
        "auto_paodao.flows.item_sale",
        "auto_paodao.flows.steam_login",
        "auto_paodao.flows.remote_client",
        "auto_paodao.vision.capture",
        "auto_paodao.vision.infer",
        "auto_paodao.vision.image_processing",
        "auto_paodao.vision.ocr",
        "auto_paodao.vision.superpoint",
        "auto_paodao.control.windows",
        "auto_paodao.control.mouse",
        "auto_paodao.control.window",
        "auto_paodao.runtime.support",
        "auto_paodao.runtime.combat",
        "auto_paodao.runtime.direction",
        "auto_paodao.runtime.direction_tool",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "torch",
        "torchvision",
        "torchaudio",
        "matplotlib",
        "pandas",
        "scipy",
        "PyQt5",
        "PyQt6",
        "PySide2",
        "PySide6",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='auto_flow',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
