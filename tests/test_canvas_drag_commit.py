"""拖动过程中改坐标范围（Fit / 滚轮 / 框选）：先提交拖动，避免位移错乱。"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
from spectra.ui.canvas_interaction import InteractionMixin
from spectra.ui.canvas_render import RenderMixin
from spectra.ui.canvas_style import Tool


class _Canvas:
    def __init__(self):
        self.draws = 0

    def draw_idle(self):
        self.draws += 1


class _Ax:
    def __init__(self, log=None):
        self._xlim = (0.0, 10.0)
        self._ylim = (0.0, 1.0)
        self._log = log if log is not None else []

    def get_ylim(self):
        return self._ylim

    def get_xlim(self):
        return self._xlim

    def set_xlim(self, lo, hi):
        self._log.append("set_xlim")
        self._xlim = (float(lo), float(hi))

    def set_ylim(self, lo, hi):
        self._log.append("set_ylim")
        self._ylim = (float(lo), float(hi))


class _Stub(RenderMixin, InteractionMixin):
    def __init__(self, drag=None, log=None):
        self._drag = dict(drag or {})
        self._log = log if log is not None else []
        self.finished = []
        self.ax = _Ax(self._log)
        self.canvas = _Canvas()
        self._spectra = [SimpleNamespace(id="a", visible=True)]
        self._full = {"a": (np.array([0.0, 10.0]), np.array([0.0, 1.0]))}
        self._y_log = False
        self._view_locked = False
        self._area_range = None
        self._fwhm_marks = []
        self._bg = "cached"

    def _finish_drag(self, event=None):
        self._log.append("commit")
        self.finished.append(event)
        self._drag = {}

    def _emit_view_changed(self):
        self._log.append("view_changed")


def test_commit_pending_drag_commits_exactly_once():
    stub = _Stub(drag={"tool": Tool.DRAG_SHIFT})
    assert stub.commit_pending_drag() is True
    assert stub.finished == [None]
    assert stub.commit_pending_drag() is False
    assert len(stub.finished) == 1


def test_commit_pending_drag_noop_without_active_drag():
    stub = _Stub()
    assert stub.commit_pending_drag() is False
    assert stub.finished == []
    assert stub._log == []


def test_autoscale_commits_drag_before_changing_range():
    stub = _Stub(drag={"tool": Tool.DRAG_SCALE})
    stub.autoscale()
    # 必须先提交拖动，再改坐标范围（顺序错会让位移按新量程换算）
    assert stub._log[:3] == ["commit", "set_xlim", "set_ylim"]
    assert stub.finished == [None]


def test_set_xlim_commits_drag_first():
    stub = _Stub(drag={"tool": Tool.DRAG_SHIFT})
    stub.set_xlim(2.0, 8.0)
    assert stub._log[:2] == ["commit", "set_xlim"]
    assert stub.ax.get_xlim() == (2.0, 8.0)


def test_set_ylim_commits_drag_first():
    stub = _Stub(drag={"tool": Tool.DRAG_SHIFT})
    stub.set_ylim(0.2, 0.8)
    assert stub._log[:2] == ["commit", "set_ylim"]
    assert stub.ax.get_ylim() == (0.2, 0.8)


def test_apply_zoom_commits_drag_first():
    stub = _Stub(drag={"tool": Tool.DRAG_SHIFT})
    stub.apply_zoom(2.0, 8.0, 0.1, 0.9)
    assert stub._log[0] == "commit"
    assert stub.ax.get_xlim() == (2.0, 8.0)
