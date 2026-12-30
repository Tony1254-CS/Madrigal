# -*- mode: python ; coding: utf-8 -*-


from PyInstaller.utils.hooks import collect_all

cert_datas, cert_bins, cert_hidden = collect_all('certifi')
pw_datas, pw_bins, pw_hidden = collect_all('playwright')

a = Analysis(
    ['desktop.py'],
    pathex=[],
    binaries=cert_bins + pw_bins,
    datas=[('../ui.html', '.'), ('../app.py', '.')] + cert_datas + pw_datas,
    hiddenimports=[
        'webview',
        'webview.platforms.edgechromium',
        'PIL',
        'PIL.Image',
        'certifi',
        'playwright',
        'playwright.sync_api',
    ] + cert_hidden + pw_hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Madrigal',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['madrigal.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='Madrigal',
)
