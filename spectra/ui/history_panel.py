"""历史面板：把撤销 / 重做栈可视化。

为什么值得单独做：v1 只有一个"撤销上一步"的黑盒，用户看不到自己做过哪些处理，
做科研时很容易在错误的状态上继续处理。这里按时间顺序显示整条操作历史，
双击任意一条即可"回退/前进到该步"，配合处理日志形成可追溯链。

v3：Listbox 换成 Canvas 自绘列表——每行「序号 + 操作名 + 状态」，已撤销的条目
整体降到 text_subtle 并在前面画 undo 图标，当前所在位置用 accent 竖条标记。
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable

from . import i18n, icons
from .theme import (
    FONT_AUX,
    FONT_MICRO,
    GAP_SM,
    GAP_XS,
    ThemeBindings,
    ThemeContext,
)
from .widgets import EmptyState, ScrollBar, SectionHeader, ellipsize, round_rect

HISTORY_ROW_HEIGHT = 28


class HistoryPanel(tk.Frame):
    """右栏「历史」页：操作历史列表（已完成 / 已撤销两段，双击跳转）。"""

    HINT = "双击一条历史：回退 / 前进到该步"

    def __init__(
        self,
        parent,
        theme: ThemeContext,
        callbacks: dict[str, Callable] | None = None,
    ):
        p = theme.palette
        super().__init__(parent, bg=p.surface, bd=0, highlightthickness=0)
        self.theme = theme
        self.palette = p
        self._on_jump = (callbacks or {}).get("jump")
        self._items: list[dict] = []
        self._hover = -1
        self._row_h = theme.S(HISTORY_ROW_HEIGHT)
        self._scrollbar_visible = True
        self._bindings = ThemeBindings()

        self._header = SectionHeader(
            self, theme, i18n.t("操作历史"), icon="history", count=0, hairline=False
        )
        self._header.pack(fill="x")
        self._hint = tk.Label(
            self,
            text=self._hint_text(),
            bg=p.surface,
            fg=p.text_muted,
            font=theme.font(FONT_AUX),
            anchor="w",
        )
        self._hint.pack(fill="x", pady=(theme.S(GAP_XS), theme.S(GAP_SM)))
        self._bindings.add(self._hint, bg="surface", fg="text_muted")

        self._list_box = tk.Frame(
            self,
            bg=p.surface_sunken,
            bd=0,
            highlightthickness=theme.hairline,
            highlightbackground=p.border,
        )
        self._list_box.pack(fill="both", expand=True)
        self._canvas = tk.Canvas(
            self._list_box,
            bg=p.surface_sunken,
            bd=0,
            highlightthickness=0,
            takefocus=1,
            yscrollincrement=1,
            height=theme.S(120),
        )
        self._canvas.pack(side="left", fill="both", expand=True)
        self._scrollbar = ScrollBar(
            self._list_box, theme, orient="vertical", background=p.surface_sunken
        )
        self._scrollbar.pack(side="right", fill="y")
        self._scrollbar.attach(self._canvas)

        self._empty = EmptyState(
            self._list_box,
            theme,
            icon="history",
            title=i18n.t("还没有可撤销的操作"),
            hint=i18n.tr(
                "做一次处理后，历史会按时间顺序列在这里",
                "Processing steps will be listed here in order",
            ),
            background=p.surface_sunken,
        )
        self._show_empty(True)

        for sequence, handler in (
            ("<Configure>", self._on_configure),
            ("<Double-Button-1>", self._on_double_click),
            ("<Motion>", self._on_motion),
            ("<Leave>", self._on_leave),
            ("<MouseWheel>", self._on_wheel),
        ):
            self._canvas.bind(sequence, handler)
        self._canvas.bind("<Button-1>", lambda _e: self._canvas.focus_set(), add="+")

    @staticmethod
    def _hint_text() -> str:
        return i18n.tr(
            HistoryPanel.HINT,
            "Double-click a history entry to jump back / forward",
        )

    # ------------------------------------------------------------------ 构建
    def _row_width(self) -> int:
        try:
            width = int(self._canvas.winfo_width())
        except tk.TclError:
            width = 0
        return max(width, self.theme.S(160))

    def _show_empty(self, empty: bool) -> None:
        """空状态浮在列表区上（有历史时藏起来），避免在列表里画一行假数据。"""
        try:
            if empty:
                if not self._empty.winfo_manager():
                    self._empty.place(in_=self._list_box, relx=0, rely=0, relwidth=1, relheight=1)
                self._empty.lift()
            elif self._empty.winfo_manager():
                self._empty.place_forget()
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ 数据
    def set_items(self, items: list[dict]) -> None:
        """items: [{"label": str, "state": "done"|"redo"}]，按时间顺序。"""
        self._items = [item for item in (items or []) if isinstance(item, dict)]
        self._hover = -1
        self._header.set_count(len(self._items) or None)
        try:
            self._hint.configure(
                text=self._hint_text() if self._items else i18n.t("还没有可撤销的操作")
            )
        except tk.TclError:
            pass
        self._show_empty(not self._items)
        self._redraw()
        if self._items:
            try:
                self._canvas.yview_moveto(1.0)
            except tk.TclError:
                pass

    # ------------------------------------------------------------------ 绘制
    def _current_index(self) -> int:
        """当前位置 = 最后一个"已完成"条目（之后的全是已撤销的）。"""
        for index in range(len(self._items) - 1, -1, -1):
            if self._items[index].get("state") == "done":
                return index
        return -1

    def _redraw(self) -> None:
        try:
            self._canvas.delete("all")
        except tk.TclError:
            return
        row_width = self._row_width()
        if not self._items:
            self._canvas.configure(scrollregion=(0, 0, row_width, 1))
            self._sync_scrollbar()
            return
        try:
            view_h = int(self._canvas.winfo_height())
        except tk.TclError:
            view_h = 0
        total_h = self._row_h * len(self._items)
        self._canvas.configure(scrollregion=(0, 0, row_width, max(total_h, view_h)))
        for index, item in enumerate(self._items):
            self._draw_row(index, item, row_width)
        self._sync_scrollbar()

    def _draw_row(self, index: int, item: dict, row_width: int) -> None:
        theme, p = self.theme, self.palette
        tag = "row%d" % index
        y0 = index * self._row_h
        cy = y0 + self._row_h / 2.0
        done = item.get("state") == "done"
        current = done and index == self._current_index()

        if index == self._hover:
            round_rect(
                self._canvas,
                theme.S(1),
                y0 + theme.S(1),
                row_width - theme.S(1),
                y0 + self._row_h - theme.S(1),
                theme.S(6),
                fill=p.hover,
                tags=(tag,),
            )
        # 当前位置：左侧 accent 竖条
        if current:
            bar_h = max(theme.S(10), self._row_h - theme.S(10))
            round_rect(
                self._canvas,
                0,
                cy - bar_h / 2.0,
                theme.S(3),
                cy + bar_h / 2.0,
                theme.S(2),
                fill=p.accent,
                tags=(tag,),
            )
        # 序号（mono、muted）
        self._canvas.create_text(
            theme.S(5),
            cy,
            text="%02d" % (index + 1),
            anchor="w",
            fill=p.text_subtle,
            font=theme.font(FONT_MICRO, mono=True),
            tags=(tag,),
        )
        # 已撤销：前面画 undo 图标（整体降到 text_subtle）
        if not done:
            icons.draw_icon(
                self._canvas,
                "undo",
                theme.S(28),
                cy,
                float(theme.S(12)),
                p.text_subtle,
                tags=(tag,),
            )
        text_x = theme.S(44)
        max_width = max(row_width - text_x - theme.S(8), theme.S(30))
        label = ellipsize(theme.font_obj(FONT_AUX), i18n.t(str(item.get("label") or "")), max_width)
        self._canvas.create_text(
            text_x,
            cy,
            text=label,
            anchor="w",
            fill=p.text if done else p.text_subtle,
            font=theme.font(FONT_AUX, bold=current),
            tags=(tag,),
        )

    def _redraw_rows(self, indices) -> None:
        row_width = self._row_width()
        for index in sorted(indices):
            try:
                self._canvas.delete("row%d" % index)
            except tk.TclError:
                return
            if 0 <= index < len(self._items):
                self._draw_row(index, self._items[index], row_width)

    def _sync_scrollbar(self) -> None:
        try:
            view_h = int(self._canvas.winfo_height())
        except tk.TclError:
            return
        need = bool(self._items) and self._row_h * len(self._items) > max(view_h, 1) + 1
        if need == self._scrollbar_visible:
            return
        self._scrollbar_visible = need
        try:
            if need:
                self._scrollbar.pack(side="right", fill="y")
            else:
                self._scrollbar.pack_forget()
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ 交互
    def _row_at(self, event) -> int | None:
        try:
            y = self._canvas.canvasy(event.y)
        except tk.TclError:
            return None
        index = int(y // self._row_h)
        if 0 <= index < len(self._items):
            return index
        return None

    def _on_double_click(self, _event=None) -> None:
        index = self._row_at(_event) if _event is not None else None
        if index is not None and self._on_jump is not None:
            self._on_jump(index)

    def _on_motion(self, event) -> None:
        index = self._row_at(event)
        if index == self._hover:
            return
        previous = self._hover
        self._hover = index if index is not None else -1
        changed = {i for i in (previous, self._hover) if i >= 0}
        if changed:
            self._redraw_rows(changed)
        try:
            self._canvas.configure(cursor="hand2" if index is not None else "")
        except tk.TclError:
            pass

    def _on_leave(self, _event=None) -> None:
        previous = self._hover
        self._hover = -1
        if previous >= 0:
            self._redraw_rows({previous})

    def _on_wheel(self, event) -> None:
        try:
            delta = int(getattr(event, "delta", 0))
        except (TypeError, ValueError):
            return
        if delta == 0:
            return
        try:
            self._canvas.yview_scroll(-3 if delta > 0 else 3, "units")
        except tk.TclError:
            pass

    def _on_configure(self, _event=None) -> None:
        self._redraw()

    # ------------------------------------------------------------------ 主题
    def on_theme(self, theme: ThemeContext) -> None:
        """主题切换：重配颜色 / 行高后整表重绘（历史内容保留）。"""
        self.theme = theme
        self.palette = p = theme.palette
        self._row_h = theme.S(HISTORY_ROW_HEIGHT)
        try:
            self.configure(bg=p.surface)
            self._list_box.configure(
                bg=p.surface_sunken,
                highlightthickness=theme.hairline,
                highlightbackground=p.border,
            )
            self._canvas.configure(bg=p.surface_sunken)
            self._hint.configure(font=theme.font(FONT_AUX))
        except tk.TclError:
            pass
        self._bindings.apply(p)
        self._header.on_theme(theme)
        self._empty.on_theme(theme)
        self._scrollbar.on_theme(theme)
        self._redraw()
