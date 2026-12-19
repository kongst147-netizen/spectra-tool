<p align="center">
  <img src="assets/app_256.png" width="96" alt="SpectraTool 应用图标">
</p>

# SpectraTool 光谱处理工具

SpectraTool 是用于叠加、处理和测量吸收及发射光谱的 Windows 桌面应用。界面支持中英文和明暗主题。

- 读取 TXT、CSV、XLSX 和 XLSM，支持多工作表及不同波长网格的多条曲线。
- 按波长或首峰（多尺度二阶导 / 红边高斯精修 / 经典）归一化、扣基线与参比背景、缩放、平移，支持移动平均、中值和 Savitzky–Golay 平滑，以及一阶和二阶微分。
- 从图上选取区间测量积分面积和半高全宽，查看处理历史并撤销或重做。
- 保存 Pipeline 和处理日志，导出可在独立 Python 环境运行的复现脚本。
- 将曲线复制到 Excel 或 Origin，导出当前视图图片、数据、测量结果和 Word 报告。
- 内置零依赖 MCP Server、CLI（`ctl` / `batch`）与工作流 Skill，支持 AI Agent 操控实时桌面界面、在关键节点停顿审阅并导出处理流程包。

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

## 接入 AI Agent 工作流（MCP / Skill / CLI）

### 1. 配置 MCP（推荐）

在支持 stdio MCP 的客户端（如 Antigravity、Claude Code、Cursor、Codex）中添加：

```json
{
  "mcpServers": {
    "spectra-tool": {
      "command": "D:\\path\\to\\spectra-tool\\.venv\\Scripts\\python.exe",
      "args": ["-m", "spectra.mcp_server"]
    }
  }
}
```

若已执行 `pip install -e .`，也可以直接将 `"command"` 设为 `"spectra-mcp"`（省略 `"args"`）。

### 2. 加载工作流 Skill（可选）

将 [skills/spectra-workflow/SKILL.md](skills/spectra-workflow/SKILL.md) 放入 Agent 的技能目录，或在首次对话时让 Agent 先阅读该文件。默认遵循标准人机协同流程：打开并置顶 GUI → 扣长波背景 → 停顿审阅 → 同步界面手动修改 → 首峰归一化 → 在原目录导出 `*_pipeline.json`、`*_repro.py` 与 `*_processed.csv`（`*_plot.png` 与 `*_template.json` 按需开启）。

### 3. 直接对 Agent 这样说

- **刚下载、还没配置 MCP**：
  > 请先阅读 `D:\path\to\spectra-tool\docs\工作流集成方案.md` 和 `skills/spectra-workflow/SKILL.md`，帮我接入 `spectra-tool`（MCP 或 `python -m spectra ctl`），然后打开 `D:\data\sample.xlsx`，先扣长波背景并停下来让我看软件界面，确认后再做首峰归一化并导出流程文件。
- **已配置好 MCP 和 Skill**：
  > 打开 `D:\data\sample.xlsx`，先检查长波平坦区和 800 nm 突跃，扣除背景后停下来给我看界面；同意后再按第一激子峰归一化并导出结果（如需同时出图可说明“顺便导出图片”）。
- **在软件窗口手动微调后继续**：
  > 我在软件里手动调整好了，同步一下当前界面状态，继续做首峰归一化并导出。
- **复用旧流程处理新批次**：
  > 用 `D:\data\sample_template.json` 处理 `D:\data\new1.txt`、`D:\data\new2.txt` 并导出结果。

### 4. 免配 MCP 的 CLI 方式

```powershell
# 遥控活窗口（未启动会自动拉起并置顶）
& $py -m spectra ctl open D:\data\sample.xlsx
& $py -m spectra ctl inspect
& $py -m spectra ctl baseline --wave 800
& $py -m spectra ctl first-peak
& $py -m spectra ctl export

# 无头批量套用流程日志或模板
& $py -m spectra batch --pipeline D:\data\sample_template.json D:\data\new1.txt D:\data\new2.txt --out D:\data\out
```

完整架构、14 个 MCP 工具清单与避坑说明见 [docs/工作流集成方案.md](docs/工作流集成方案.md) 与 [skills/spectra-workflow/SKILL.md](skills/spectra-workflow/SKILL.md)。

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
