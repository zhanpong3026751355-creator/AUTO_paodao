# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['被控.py'],
    pathex=[],
    binaries=[],
    datas=[('PNG', 'png'), ('spawn_templates', 'spawn_templates'), ('point_png', 'point_png'), ('route_templates', 'route_templates'), ('Visual-Astar-Pathfinding-Tool-main\\astar1.py', 'Visual-Astar-Pathfinding-Tool-main'), ('三角洲方向.txt', '.'), ('320.onnx', '.'), ('capture.py', '.'), ('infer.py', '.')],
    hiddenimports=['steam_login', 'auto_flow', 'auto_pick', 'auto_run', 'auto_exit', 'bumen', 'autonav_config', 'capture', 'combat_runtime', 'infer', 'image_processing', 'runtime_support', 'windows_ops', 'window_automation'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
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
    name='被控',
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
