# -*- mode: python ; coding: utf-8 -*-

import os

version_file = os.environ.get("SLURM_PULSE_VERSION_FILE") or None

a = Analysis(
    ["gui_main.py"],
    pathex=["src"],
    binaries=[],
    datas=[("src/slurm_pulse/assets/logo.png", "slurm_pulse/assets")],
    hiddenimports=[
        # GUI entry points are imported lazily by the CLI; list them explicitly
        # so the packaged app always contains the tray, pages and assets.
        "slurm_pulse.tray",
        "slurm_pulse.ui",
        "slurm_pulse.ui_theme",
        "slurm_pulse.diagnostics",
        "slurm_pulse.demo",
        # Windows credential store used by keyring.
        "keyring.backends.Windows",
        "win32ctypes.core",
        "win32ctypes.pywin32.win32cred",
        # Optional paramiko crypto backends for key-based authentication.
        "bcrypt",
        "nacl",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="slurm-pulse",
    icon="assets/slurm-pulse-logo.ico",
    version=version_file,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # Do not UPX-compress: some corporate antivirus products treat packed
    # PyInstaller executables as suspicious.
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="slurm-pulse",
)
