"""pytest 公共夹具与合成样本。"""

import pytest
from examples.make_demo import write_demo


@pytest.fixture(autouse=True, scope="session")
def _pin_ui_language():
    """测试固定用中文文案。

    界面默认语言是英文（可以切中文），而不少测试断言的是中文状态/日志文本；
    这里在测试会话开始时把语言钉到 zh，保证断言与语言设置无关、结果可复现。
    """
    try:
        from spectra.ui import i18n

        i18n.set_language("zh")
    except Exception:  # GUI 依赖缺失时不影响纯 core 测试
        pass
    yield
    try:
        from spectra.ui import i18n

        i18n.set_language("en")
    except Exception:
        pass


@pytest.fixture(scope="session")
def samples_dir(tmp_path_factory):
    directory = tmp_path_factory.mktemp("spectra-samples")
    write_demo(directory)
    return directory


@pytest.fixture(scope="session")
def tk_root():
    """整个 pytest 会话共享一个隐藏 Tk 根窗口。

    Windows Tcl/Tk 在同一进程内反复创建并销毁多个 tk.Tk() 会偶发报
    ttk/treeview.tcl 读取失败；统一复用单个隐藏 root 可彻底消除抖动。
    """
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"没有可用的图形环境：{exc}")
    root.withdraw()
    yield root
    try:
        root.destroy()
    except tk.TclError:
        pass
