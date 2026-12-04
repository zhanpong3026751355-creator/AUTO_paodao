# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['auto_flow.py'],
    pathex=[],
    binaries=[],
    datas=[('PNG', 'PNG'), ('spawn_templates', 'spawn_templates'), ('point_png', 'point_png'), ('三角洲方向.txt', '.'), ('320.onnx', '.'), ('autonav_config.py', '.'), ('*.py', '.')],
    hiddenimports=[],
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
