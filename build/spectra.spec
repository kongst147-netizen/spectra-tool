# -*- mode: python ; coding: utf-8 -*-
"""SpectraTool · PyInstaller 打包配置（onedir / windowed）。

设计取舍：
- onedir 而不是 onefile：onefile 每次启动都要把 ~80 MB 解压到临时目录，冷启动 4-8 s；
  onedir 首次 1.5-3 s，后续与普通程序无异，且体积不变。分发时打 zip 即可。
- console=False（windowed）：双击 exe 不弹黑色控制台；代价是没有 stderr，
  所以崩溃信息由 app.py 的 sys.excepthook 写 %APPDATA%/SpectraTool/crash.log。
- upx=False：UPX 压缩容易被杀毒软件启发式误报，5-10 MB 的收益不值得；
  真要压体积应改用 Inno Setup 的安装包压缩。
- 排除 originpro：它依赖本机安装的 Origin COM 服务，打进包里也连不上；
  源码里的 try/except ImportError 会自动回退到 CSV + 剪贴板路径。

用法（在仓库根目录）：
    python -m PyInstaller --noconfirm --clean --distpath dist --workpath build/_work build/spectra.spec
产物：dist/SpectraTool/SpectraTool.exe（整个目录一起分发）。
"""

import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

# SPECPATH 由 PyInstaller 注入，是本 spec 所在目录（build/）；仓库根在它上一级。
SPEC_DIR = SPECPATH
REPO_ROOT = os.path.dirname(SPEC_DIR)

APP_ENTRY = os.path.join(REPO_ROOT, "spectra", "app.py")
if not os.path.isfile(APP_ENTRY):
    # 包结构还没就绪时给出明确提示，而不是让 PyInstaller 产出一个缺模块的 exe。
    # 包建好后本 spec 不需要改任何一行。
    raise SystemExit(
        "打包中止：未找到 spectra/app.py。\n"
        "请先完成 v2 包结构（spectra/app.py、spectra/ui/main_window.py 等），"
        "然后直接重跑 build/build.ps1。"
    )

ICON_PATH = os.path.join(REPO_ROOT, "assets", "app.ico")
VERSION_FILE = os.path.join(SPEC_DIR, "version_info.txt")

# ------------------------------------------------------------------ datas
datas = []
# matplotlib 的 mpl-data（字体、样式表、rcParams 默认值）不在代码里，
# 漏掉会表现为"exe 启动后找不到字体/样式"或首绘图报错。
datas += collect_data_files("matplotlib")
# python-docx 的 docx/templates/*.docx 等模板是运行期按路径读取的数据文件，
# 不 collect 的话导出 Word 时会抛 PackageNotFoundError。
datas += collect_data_files("docx")
# Keep the package metadata and original license files with frozen dependencies.
datas += copy_metadata("matplotlib", recursive=True)
datas += copy_metadata("python-docx", recursive=True)
datas += copy_metadata("PyInstaller")
datas += copy_metadata("pyinstaller-hooks-contrib")
python_license = os.path.join(sys.base_prefix, "LICENSE.txt")
if os.path.isfile(python_license):
    datas.append((python_license, "licenses/CPython"))
# 生成自包含复现脚本时要读取这两份源码，不能只依赖冻结字节码。
datas += [
    (os.path.join(REPO_ROOT, "spectra", "core", "operations.py"), "spectra/core"),
    (os.path.join(REPO_ROOT, "spectra", "core", "io", "standalone.py"), "spectra/core/io"),
]
# 应用自身的资源（图标等）。运行期通过 sys._MEIPASS/assets 访问。
ASSETS_SRC = os.path.join(REPO_ROOT, "assets")
if os.path.isdir(ASSETS_SRC):
    datas.append((ASSETS_SRC, "assets"))

# ---------------------------------------------------------- hiddenimports
hiddenimports = [
    # matplotlib 的后端是运行期按名字加载的，静态分析看不到
    "matplotlib.backends.backend_tkagg",
    "matplotlib.backends.backend_agg",
    "matplotlib.backends._backend_tk",
    # python-docx 的 oxml 子模块大量动态导入；显式收集避免 Word 导出时才缺模块
    "docx",
]
hiddenimports += collect_submodules("docx")
# tkinter 各对话框在 v1 里是 from tkinter import filedialog 形式，PyInstaller 能分析到，
# 这里再显式列出，避免未来改成字符串式导入后悄悄丢模块。
hiddenimports += [
    "tkinter",
    "tkinter.ttk",
    "tkinter.filedialog",
    "tkinter.messagebox",
    "tkinter.simpledialog",
    "tkinter.font",
    "PIL.ImageTk",
    "PIL.ImageDraw",
]

# --------------------------------------------------------------- excludes
# 这些包要么在用户的机器上不存在、要么打进去也没用，排除后能省 30-50 MB。
excludes = [
    "originpro",   # COM 依赖本机 Origin，源码里已有 CSV+剪贴板回退
    # Pillow 的插件默认会被全部收集；本工具只读写 png/jpg/tiff/svg/pdf，
    # AVIF 插件（_avif.pyd + libavif）约 7-8 MB，纯浪费，排掉。
    "PIL.AvifImagePlugin",
    "pandas",      # v1 的 xlsx 解析用标准库，不需要 numpy 之外的表格库
    "PyQt5",
    "PySide6",
    "pytest",      # 开发期工具
    "IPython",
    "scipy",
    "tkinter.test",
]

# ------------------------------------------------------------- binaries
# Anaconda 的 Pillow 是动态链接 conda 版 libjpeg/tiff/freetype/zlib 的，
# 这些 DLL 不在 site-packages 里，PyInstaller 分析 _imaging.pyd 时会报
# "Library not found: freetype.dll / tiff.dll"，打出来的 exe 一 import PIL 就崩
# （报 DLL load failed while importing _imaging）。这里显式从 conda 的 Library\bin 收集。
binaries = []
_CONDA_BIN = os.path.join(sys.base_prefix, "Library", "bin")
_PIL_DLLS = (
    "freetype.dll", "tiff.dll", "libjpeg.dll", "zlib.dll", "libpng16.dll",
    "libwebp.dll", "libwebpdecoder.dll", "libwebpdemux.dll", "libwebpmux.dll",
    "liblzma.dll",
)
if os.path.isdir(_CONDA_BIN):
    for _name in _PIL_DLLS:
        _path = os.path.join(_CONDA_BIN, _name)
        if os.path.isfile(_path):
            binaries.append((_path, "."))

a = Analysis(
    [os.path.join(SPEC_DIR, "entry.py")],
    pathex=[REPO_ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    # 运行时钩子：冻结后把 matplotlib 缓存写到 %LOCALAPPDATA%（见文件内说明）
    runtime_hooks=[os.path.join(SPEC_DIR, "rthook_matplotlib.py")],
    excludes=excludes,
    noarchive=False,
)

# ------------------------------------------------- 体积裁剪：MKL 内核
# Anaconda 的 numpy 依赖 MKL。PyInstaller 会把 Library\bin 下 *所有* MKL 变体都收进来
# （mkl_avx512/mc/mc2/mc3/pgi_thread/tbb_thread/scalapack/blacs/vml_* …），合计 ~600 MB，
# 而运行时 mkl_rt 只会按 CPU 选其中一套。这里只保留最小可用集合：
#   mkl_rt(调度) + mkl_core(核心) + intel_thread/sequential(线程层) + avx2/def(内核) + vml
_MKL_KEEP = (
    "mkl_rt", "mkl_core", "mkl_intel_thread", "mkl_sequential",
    "mkl_def", "mkl_avx2", "mkl_vml_def", "mkl_vml_avx2",
    "libiomp",
)


def _slim_mkl(items):
    kept = []
    for item in items:
        base = os.path.basename(str(item[0])).lower()
        if base.startswith(("mkl_", "libiomp")) and not base.startswith(_MKL_KEEP):
            continue
        kept.append(item)
    return kept


_before = len(a.binaries)
a.binaries = _slim_mkl(a.binaries)
print("[spectra.spec] 体积裁剪：binaries %d -> %d" % (_before, len(a.binaries)))

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SpectraTool",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,          # windowed：双击不弹控制台
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON_PATH,
    # 版本资源：exe 属性页里的文件/产品版本；版本号与 pyproject.toml 一致
    version=VERSION_FILE,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="SpectraTool",
)
