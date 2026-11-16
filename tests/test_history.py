"""历史面板（P1-4）：撤销/重做栈的可视化与跳转语义。"""

import numpy as np
import pytest
from spectra.config import AppConfig
from spectra.ui.controller import AppController


@pytest.fixture()
def controller(samples_dir):
    ctrl = AppController(AppConfig())
    ctrl.open_paths([samples_dir / "sample_a.txt"])
    ctrl.select_all()
    ctrl.set_vline(520.0)
    return ctrl


def _build(ctrl):
    assert ctrl.apply_normalize()
    assert ctrl.apply_scale(2.0)
    assert ctrl.apply_offset(0.5)
    return {sp.name: np.array(sp.values, copy=True) for sp in ctrl.state.spectra}


def test_history_items_in_chronological_order(controller):
    _build(controller)
    items = controller.history_items()
    assert [i["label"] for i in items] == ["按波长归一化", "按波长缩放", "上下平移"]
    assert all(i["state"] == "done" for i in items)


def test_undo_marks_entries_as_redo(controller):
    _build(controller)
    controller.undo()
    items = controller.history_items()
    assert [i["state"] for i in items] == ["done", "done", "redo"]
    controller.undo()
    items = controller.history_items()
    assert [i["state"] for i in items] == ["done", "redo", "redo"]


def test_jump_back_and_forward_restores_exact_values(controller):
    final = _build(controller)

    # 双击第 2 步 = "回退到该步之前"（撤销它和它之后的步骤）→ 撤销 2 次
    assert controller.jump_history(1) is True
    items = controller.history_items()
    assert [i["state"] for i in items] == ["done", "redo", "redo"]
    # 此时数据 == 只做了归一化之后的状态
    after_norm = {sp.name: np.array(sp.values, copy=True) for sp in controller.state.spectra}
    assert not np.allclose(after_norm["sample_a"], final["sample_a"])

    # 再前进到最后一步：双击列表里最后一个 redo 项
    last = len(items) - 1
    assert controller.jump_history(last) is True
    assert controller.history_items() == [
        {"label": "按波长归一化", "state": "done"},
        {"label": "按波长缩放", "state": "done"},
        {"label": "上下平移", "state": "done"},
    ]
    for sp in controller.state.spectra:
        assert np.allclose(sp.values, final[sp.name], rtol=0, atol=0)


def test_jump_logs_only_one_entry(controller):
    _build(controller)
    before = len(controller.log.entries)
    controller.jump_history(1)  # 连续撤销 2 次
    after = len(controller.log.entries)
    assert after - before == 1, "批量跳转只应产生一条日志"


def test_jump_out_of_range_is_noop(controller):
    _build(controller)
    assert controller.jump_history(-1) is False
    assert controller.jump_history(99) is False
