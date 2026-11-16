# SpectraTool 开发说明

- `spectra/core/` 负责数值分析、数据读取、命令、日志和复现。它可以独立使用，禁止导入 Tkinter 或 matplotlib。
- `spectra/ui/` 包含 Tkinter 界面、画布和 `AppController`。通过 `spectra/core/commands.py` 执行可撤销的数据处理，以同步日志和复现步骤。
- `spectra/core/io/standalone.py` 和 `spectra/core/operations.py` 会嵌入复现脚本。保持自包含，避免添加 `from __future__` 或包内导入。
- 保持 Python 3.9、3.10 和 3.13 兼容。提交前按 [README](README.md) 安装依赖并运行 `tools/check.ps1`。测试使用合成数据，创建 Tk 窗口时调用 `withdraw()`。
- 版本号同步更新 `pyproject.toml`、`spectra/__init__.py` 和 `build/version_info.txt`。实验文件及其衍生输出保存在 `data/` 或 `local/`。
