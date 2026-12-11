# -*- mode: python ; coding: utf-8 -*-

import os
import sys

ROOT_DIR = os.path.abspath(globals().get('SPECPATH') or os.getcwd())
SRC_DIR = os.path.join(ROOT_DIR, 'src')
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from version import APP_NAME, DIST_DIR_NAME


a = Analysis(
    [os.path.join(SRC_DIR, 'main.py')],
    pathex=[SRC_DIR],
    binaries=[],
    datas=[
        (os.path.join(SRC_DIR, 'aria2-1.37.0-win-64bit'), 'aria2-1.37.0-win-64bit'),
        (os.path.join(ROOT_DIR, 'app.ico'), '.'),
        (os.path.join(ROOT_DIR, 'scripts', 'boot_task.ps1'), '.'),
        (os.path.join(SRC_DIR, 'web'), 'web'),
    ],
    hiddenimports=['downloader'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)

# PyInstaller 按依赖关系顺带收集、程序实际用不到的文件。路径是打包后的相对路径（小写）
UNUSED_FILE_PREFIXES = (
    # 软件 OpenGL 兜底：纯 Widgets 界面不走 OpenGL
    'pyside6/opengl32sw.dll',
    # QML：只被虚拟键盘插件带进来
    'pyside6/qt6quick',
    'pyside6/qt6qml',
    'pyside6/qt6virtualkeyboard',
    'pyside6/plugins/platforminputcontexts/',
    # PDF 图片格式插件
    'pyside6/qt6pdf',
    'pyside6/plugins/imageformats/qpdf',
    # Qt 自带文案的翻译：程序没有加载 QTranslator，界面文案由 i18n.py 提供
    'pyside6/translations/',
)


def without_unused(toc):
    return [entry for entry in toc if not entry[0].replace('\\', '/').lower().startswith(UNUSED_FILE_PREFIXES)]


a.binaries = without_unused(a.binaries)
a.datas = without_unused(a.datas)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['app.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name=DIST_DIR_NAME,
)
