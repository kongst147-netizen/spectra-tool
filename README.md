<p align="center">
  <img src="assets/app_256.png" width="96" alt="SpectraTool 应用图标">
</p>

# SpectraTool 光谱处理工具

SpectraTool 是用于叠加、处理和测量吸收及发射光谱的 Windows 桌面应用。界面支持中英文和明暗主题。

- 读取 TXT、CSV、XLSX 和 XLSM，支持多工作表及不同波长网格的多条曲线。
- 按波长或首峰归一化、扣基线、缩放、平移，支持移动平均、中值和 Savitzky–Golay 平滑，以及一阶和二阶微分。
- 从图上选取区间测量积分面积和半高全宽，查看处理历史并撤销或重做。
- 保存 Pipeline 和处理日志，导出可在独立 Python 环境运行的复现脚本。
- 将曲线复制到 Excel 或 Origin，导出当前视图图片、数据、测量结果和 Word 报告。

## 安装和启动

使用 Windows x64 和带 Tcl/Tk 的 64 位 CPython。新环境推荐 Python 3.13，项目仍兼容 Python 3.9 和 3.10。
官方 Windows 安装程序的 Tcl/Tk 组件应保持勾选。[Python 版本维护状态](https://devguide.python.org/versions/)

在仓库根目录打开 PowerShell。以下命令直接使用虚拟环境的解释器，无需激活虚拟环境。

```powershell
py -3.13 -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install --upgrade pip
& $py -m pip install .
& $py -m spectra --version
& $py -m spectra
```

可以运行 `& $py -m tkinter` 检查 Tcl/Tk，成功时会出现 Tk 测试窗口。也可以双击 `启动.cmd`，或把光谱文件拖到该脚本上。脚本优先使用 `SPECTRA_PY` 指定的解释器，其次使用仓库内的 `.venv`，最后使用 PATH 上的 `python.exe`。

## 用合成光谱试用

```powershell
& $py examples\make_demo.py
& $py -m spectra demo\sample_a.txt demo\sample_b.csv
```

1. 在左栏选中一条曲线。打开 **Tools → Normalize at wavelength**（工具 → 按波长归一化），在图上选择约 480 nm，所选波长处的强度变为 1。
2. 按 **Ctrl+Z** 撤销，再按 **Ctrl+Y** 重做。在图上右键选择 **Save current view as image…**，把当前视图保存为 PNG。
3. 通过 **File → Save Pipeline…** 将处理步骤保存为 JSON。可在 **Log** 菜单重放并导出复现结果。

`examples/make_demo.py` 从公式生成两条高斯光谱，供演示和测试使用。将实验输入和输出存到本机 `data/` 或 `local/`，日志、Pipeline 和数据目录标注会记录输入路径。

## 可选系统组件

源码版可在同一个 Python 环境中安装 `originpro`，将曲线导入本机 Windows Origin。缺少 Origin COM 服务或连接失败时，应用会回退到 CSV 和文本剪贴板。[OriginLab 外部 Python 文档](https://docs.originlab.com/externalpython/)

图像剪贴板使用 Windows API。应用配置和崩溃日志保存在 `%APPDATA%\SpectraTool\`。源码运行时的 matplotlib 字体缓存也在该目录，打包版使用 `%LOCALAPPDATA%\SpectraTool\cache\matplotlib\`。中文图中文字需要系统有可用的中文字体，例如 Microsoft YaHei。

## 开发和测试

在仓库根目录运行。自动检查脚本使用 PowerShell 7。

```powershell
& $py -m pip install -e ".[dev]"
pwsh -NoProfile -File tools\check.ps1 -Python $py
```

运行 `& $py tools\ui_smoke_v3.py` 可用合成数据检查界面的加载、处理和导出。

## 构建 Windows 程序

在装有 Tcl/Tk 的 Python x64 虚拟环境里运行以下命令。使用 pip 安装的依赖构建。

```powershell
& $py -m pip install ".[build]"
pwsh -NoProfile -File build\build.ps1 -Python $py -Zip
& .\dist\SpectraTool\SpectraTool.exe
```

PyInstaller 生成 `dist/SpectraTool/` 目录。复制或解压时保留整个目录，入口是 `SpectraTool.exe`。加 `-Zip` 会同时生成按版本命名的 ZIP。如果构建环境拦截 PyInstaller 子进程的管道句柄并报告 `OSError: [Errno 22]`，可以用 `-NoIsolation` 重试。

## 许可证

项目源码及自绘应用图标采用 MIT 许可证，版权归 HB Zhang。[LICENSE](LICENSE)

依赖及其字体和模板沿用各自的许可证。[第三方说明](THIRD_PARTY_NOTICES.md)
