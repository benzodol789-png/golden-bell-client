# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['student.py'],
    pathex=[],
    binaries=[],
    datas=[('assets/alert_checkin.mp3', '.'), ('assets/alert_checkin.png', '.'), ('assets/alert_break.png', '.'), ('assets/alert_break_voice.mp3', '.'), ('assets/alert_break_light.mp3', '.'), ('assets/alert_break_heavy.mp3', '.'), ('assets/alert_break_food.mp3', '.'), ('assets/alert_thai.mp3', '.'), ('assets/alert_thai2.mp3', '.'), ('assets/alert_thai3.mp3', '.'), ('assets/logo_small.png', '.'), ('assets/logo.ico', '.')],
    hiddenimports=['pystray._win32'],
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
    name='กระดิ่งทอง-พนักงาน-ทดลองเฉพาะเครื่องนี้',
    icon='assets/logo.ico',
    version='version_student.txt',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
