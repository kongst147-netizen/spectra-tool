"""自绘菜单栏与弹出菜单（v3）。

为什么要自己画：Windows 上 Tk 的菜单栏是原生控件，bg/fg 完全不起作用 ——
暗色主题下顶部那条永远是白的（这是 v2 暗色界面最刺眼的一处）；原生下拉菜单
同样无法跟随主题。这里用 Toplevel + 普通控件自己画一级菜单与下拉层：
配色、圆角、图标、勾选、键盘导航全部跟主题一致，菜单项与快捷键含义保持不变。

公开 API：
    MenuEntry          一条菜单项的声明（item / sep / check / radio / sub）
    item/sep/check/radio/submenu  构造 MenuEntry 的便捷函数
    PopupMenu          下拉菜单（自绘 Toplevel，支持子菜单与键盘导航）
    MenuBar            应用栏里的菜单条（一级标签，点击/Alt+F 展开）
    show_context_menu  右键菜单便捷入口
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from . import icons
from .theme import FONT_AUX, FONT_MICRO, ThemeContext

ROW_HEIGHT = 30
SEPARATOR_HEIGHT = 9
MIN_WIDTH = 176


@dataclass
class MenuEntry:
    """一条菜单项。kind: item | sep | check | radio | sub"""

    kind: str = "item"
    label: str = ""
    command: Callable[[], None] | None = None
    accelerator: str = ""
    icon: str | None = None
    enabled: bool = True
    danger: bool = False
    checked: Callable[[], bool] | None = None
    children: Sequence[MenuEntry] = field(default_factory=tuple)


def item(
    label: str,
    command: Callable[[], None] | None = None,
    *,
    accelerator: str = "",
    icon: str | None = None,
    danger: bool = False,
    enabled: bool = True,
) -> MenuEntry:
    return MenuEntry("item", label, command, accelerator, icon, enabled, danger)


def sep() -> MenuEntry:
    return MenuEntry("sep")


def check(
    label: str,
    command: Callable[[], None] | None = None,
    *,
    checked: Callable[[], bool] | None = None,
    icon: str | None = None,
    accelerator: str = "",
) -> MenuEntry:
    return MenuEntry("check", label, command, accelerator, icon, True, False, checked)


def radio(
    label: str,
    command: Callable[[], None] | None = None,
    *,
    checked: Callable[[], bool] | None = None,
    accelerator: str = "",
) -> MenuEntry:
    return MenuEntry("radio", label, command, accelerator, None, True, False, checked)


def submenu(label: str, children: Sequence[MenuEntry], *, icon: str | None = None) -> MenuEntry:
    return MenuEntry("sub", label, None, "", icon, True, False, None, tuple(children))


def _row_width(font, accelerator_font, entry: MenuEntry) -> int:
    width = font.measure(entry.label or "")
    if entry.accelerator:
        width += accelerator_font.measure(entry.accelerator) + 28
    if entry.kind == "sub":
        width += 18
    return width


class PopupMenu:
    """自绘下拉菜单：一个 overrideredirect 的 Toplevel，内部按行铺开。"""

    def __init__(
        self,
        master: tk.Misc,
        theme: ThemeContext,
        entries: Sequence[MenuEntry],
        *,
        on_close: Callable[[], None] | None = None,
        parent: PopupMenu | None = None,
    ):
        self.master = master
        self.theme = theme
        self.entries = list(entries)
        self.palette = theme.palette
        self._on_close = on_close
        self._parent = parent
        self._child: PopupMenu | None = None
        self._win: tk.Toplevel | None = None
        self._rows: list[tuple[int, tk.Frame, MenuEntry]] = []
        self._hover_row: int = -1
        self._close_job: str | None = None
        self._open_job: str | None = None
        self._width = 0
        self._height = 0

    # ---------------------------------------------------------------- 布局计算
    def _measure(self) -> tuple[int, int]:
        theme = self.theme
        font = theme.font_obj(FONT_AUX)
        accel_font = theme.font_obj(FONT_MICRO, mono=True)
        natural = MIN_WIDTH
        for entry in self.entries:
            natural = max(natural, _row_width(font, accel_font, entry))
        width = theme.S(96) + natural
        width = max(width, theme.S(MIN_WIDTH))
        height = 0
        for entry in self.entries:
            height += theme.S(SEPARATOR_HEIGHT if entry.kind == "sep" else ROW_HEIGHT)
        height += theme.S(10)
        return int(width), int(height)

    # ---------------------------------------------------------------- 显示
    def show(self, x_root: int, y_root: int) -> None:
        self._build()
        self._place(x_root, y_root)

    def _build(self) -> None:
        theme = self.theme
        p = self.palette
        self._width, self._height = self._measure()
        win = tk.Toplevel(self.master)
        win.overrideredirect(True)
        win.configure(bg=p.border_strong)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass
        shell = tk.Frame(win, bg=p.border_strong, bd=0, highlightthickness=0)
        shell.pack(fill="both", expand=True, padx=theme.hairline, pady=theme.hairline)
        panel = tk.Frame(shell, bg=p.overlay_bg)
        panel.pack(fill="both", expand=True)
        self._rows = []
        for index, entry in enumerate(self.entries):
            if entry.kind == "sep":
                holder = tk.Frame(panel, bg=p.overlay_bg, height=theme.S(SEPARATOR_HEIGHT))
                holder.pack(fill="x")
                holder.pack_propagate(False)
                tk.Frame(holder, bg=p.border, height=theme.hairline).pack(
                    fill="x", padx=theme.S(10)
                )
                continue
            row = self._build_row(panel, entry, index)
            row.pack(fill="x", padx=theme.S(5))
            self._rows.append((index, row, entry))
        self._win = win
        win.bind("<Escape>", lambda _e: self._close_chain())
        win.bind("<FocusOut>", lambda _e: self._schedule_close(120))
        panel.bind("<Button-1>", lambda _e: self._close_chain())
        self._bind_global_close()

    def _build_row(self, parent, entry: MenuEntry, index: int) -> tk.Frame:
        theme = self.theme
        p = self.palette
        row = tk.Frame(parent, bg=p.overlay_bg, height=theme.S(ROW_HEIGHT))
        row.pack_propagate(False)
        row._hover = False  # type: ignore[attr-defined]

        checked = False
        if entry.checked is not None:
            try:
                checked = bool(entry.checked())
            except Exception:
                checked = False

        icon_holder = tk.Canvas(
            row,
            width=theme.S(28),
            height=theme.S(ROW_HEIGHT),
            bg=p.overlay_bg,
            bd=0,
            highlightthickness=0,
        )
        icon_holder.pack(side="left")
        color = p.danger if entry.danger else p.text_muted
        if checked and entry.kind == "radio":
            size = float(theme.S(7))
            icon_holder.create_oval(
                theme.S(28) / 2.0 - size / 2.0,
                theme.S(ROW_HEIGHT) / 2.0 - size / 2.0,
                theme.S(28) / 2.0 + size / 2.0,
                theme.S(ROW_HEIGHT) / 2.0 + size / 2.0,
                fill=p.accent,
                outline="",
            )
        elif checked:
            icons.draw_icon(
                icon_holder,
                "check",
                theme.S(28) / 2.0,
                theme.S(ROW_HEIGHT) / 2.0,
                float(theme.S(15)),
                p.accent,
            )
        elif entry.icon:
            icons.draw_icon(
                icon_holder,
                entry.icon,
                theme.S(28) / 2.0,
                theme.S(ROW_HEIGHT) / 2.0,
                float(theme.S(15)),
                color if entry.enabled else p.text_subtle,
            )

        label_color = p.text
        if entry.danger:
            label_color = p.danger
        if not entry.enabled:
            label_color = p.text_subtle
        label = tk.Label(
            row,
            text=entry.label,
            bg=p.overlay_bg,
            fg=label_color,
            font=theme.font(FONT_AUX),
            anchor="w",
        )
        label.pack(side="left")

        trailing = tk.Frame(row, bg=p.overlay_bg)
        trailing.pack(side="right", padx=(theme.S(8), theme.S(10)))
        if entry.accelerator:
            tk.Label(
                trailing,
                text=entry.accelerator,
                bg=p.overlay_bg,
                fg=p.text_subtle,
                font=theme.font(FONT_MICRO, mono=True),
            ).pack(side="right")
        if entry.kind == "sub":
            arrow = tk.Canvas(
                trailing,
                width=theme.S(14),
                height=theme.S(ROW_HEIGHT),
                bg=p.overlay_bg,
                bd=0,
                highlightthickness=0,
            )
            arrow.pack(side="right", padx=(theme.S(4), 0))
            icons.draw_icon(
                arrow,
                "chevron-right",
                theme.S(14) / 2.0,
                theme.S(ROW_HEIGHT) / 2.0,
                float(theme.S(12)),
                p.text_muted,
            )

        widgets = (row, label, trailing)
        for widget in widgets:
            widget.bind("<Enter>", lambda _e, i=index: self._on_row_enter(i), add="+")
            widget.bind("<Leave>", lambda _e, i=index: self._on_row_leave(i), add="+")
        row.bind("<Button-1>", lambda _e, e=entry: self._on_row_click(e), add="+")
        icon_holder.bind("<Button-1>", lambda _e, e=entry: self._on_row_click(e), add="+")
        label.bind("<Button-1>", lambda _e, e=entry: self._on_row_click(e), add="+")
        for child in row.winfo_children():
            child.bind("<Enter>", lambda _e, i=index: self._on_row_enter(i), add="+")
        return row

    def _place(self, x_root: int, y_root: int) -> None:
        if self._win is None:
            return
        try:
            self._win.update_idletasks()
            screen_w = self._win.winfo_screenwidth()
            screen_h = self._win.winfo_screenheight()
            width = max(self._win.winfo_reqwidth(), self._width)
            height = max(self._win.winfo_reqheight(), self._height)
            x = int(x_root)
            y = int(y_root)
            if x + width > screen_w - 4:
                x = max(screen_w - width - 4, 4)
            if y + height > screen_h - 4:
                y = max(y_root - height, 4)
            self._win.geometry("%dx%d+%d+%d" % (width, height, x, y))
            self._win.deiconify()
            self._win.lift()
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- 行交互
    def _paint_row(self, index: int, hover: bool) -> None:
        p = self.palette
        for row_index, row, entry in self._rows:
            if row_index != index:
                continue
            if entry.kind == "sep":
                return
            bg = p.hover if hover else p.overlay_bg
            if entry.danger and hover:
                bg = p.danger_soft
            if not entry.enabled:
                bg = p.overlay_bg
            try:
                row.configure(bg=bg)
                for child in row.winfo_children():
                    if isinstance(child, tk.Canvas):
                        child.configure(bg=bg)
                    elif isinstance(child, tk.Frame):
                        child.configure(bg=bg)
                        for sub in child.winfo_children():
                            if isinstance(sub, tk.Label):
                                sub.configure(bg=bg)
                            elif isinstance(sub, tk.Canvas):
                                sub.configure(bg=bg)
                    elif isinstance(child, tk.Label):
                        child.configure(bg=bg)
            except tk.TclError:
                pass

    def _entry_at(self, index: int) -> MenuEntry | None:
        for row_index, _row, entry in self._rows:
            if row_index == index:
                return entry
        return None

    def _on_row_enter(self, index: int) -> None:
        self._cancel_close()
        self._hover_row = index
        for row_index, _row, _entry in self._rows:
            self._paint_row(row_index, row_index == index)
        entry = self._entry_at(index)
        if entry is not None and entry.kind == "sub" and entry.enabled:
            self._schedule_submenu(index, entry)

    def _on_row_leave(self, index: int) -> None:
        if self._hover_row != index:
            return
        self._paint_row(index, False)
        self._schedule_submenu_close()

    def _schedule_submenu(self, index: int, entry: MenuEntry) -> None:
        self._cancel_submenu()
        try:
            self._open_job = self._win.after(
                90, lambda: self._open_submenu(index, entry)  # type: ignore[union-attr]
            )
        except tk.TclError:
            self._open_job = None

    def _open_submenu(self, index: int, entry: MenuEntry) -> None:
        self._open_job = None
        self._close_child()
        if self._win is None:
            return
        for row_index, row, _entry in self._rows:
            if row_index == index:
                try:
                    x = self._win.winfo_rootx() + self._win.winfo_width() - self.theme.S(6)
                    y = row.winfo_rooty() - self.theme.hairline
                except tk.TclError:
                    return
                child = PopupMenu(
                    self.master, self.theme, entry.children, on_close=None, parent=self
                )
                child._build()
                child._place(x, y)
                self._child = child
                return

    def _close_child(self) -> None:
        self._cancel_submenu()
        if self._child is not None:
            self._child.destroy()
            self._child = None

    def _cancel_submenu(self) -> None:
        if self._open_job is not None:
            try:
                if self._win is not None:
                    self._win.after_cancel(self._open_job)
            except tk.TclError:
                pass
            self._open_job = None

    def _schedule_submenu_close(self) -> None:
        if self._child is None:
            return
        try:
            if self._child._win is not None:
                self._child._win.after(260, self._child.destroy)  # type: ignore[union-attr]
        except tk.TclError:
            pass

    def _on_row_click(self, entry: MenuEntry) -> None:
        if entry.kind == "sep" or not entry.enabled:
            return
        if entry.kind == "sub":
            return
        command = entry.command
        self._close_chain()
        if command is not None:
            try:
                command()
            except Exception:  # 菜单回调异常交给全局兜底，别把菜单层打崩
                raise

    # ---------------------------------------------------------------- 键盘
    def _move(self, delta: int) -> None:
        indices = [row_index for row_index, _r, e in self._rows if e.kind != "sep" and e.enabled]
        if not indices:
            return
        if self._hover_row in indices:
            position = indices.index(self._hover_row)
            position = (position + delta) % len(indices)
        else:
            position = 0 if delta > 0 else len(indices) - 1
        self._on_row_enter(indices[position])

    def _activate_hovered(self) -> None:
        entry = self._entry_at(self._hover_row)
        if entry is not None:
            self._on_row_click(entry)

    # ---------------------------------------------------------------- 关闭
    def _bind_global_close(self) -> None:
        if self._win is None:
            return
        try:
            self._win.bind("<Down>", lambda _e: (self._move(1), "break")[1])
            self._win.bind("<Up>", lambda _e: (self._move(-1), "break")[1])
            self._win.bind("<Return>", lambda _e: (self._activate_hovered(), "break")[1])
            self._win.bind("<Right>", lambda _e: self._open_submenu_at_hover())
            self._win.focus_set()
        except tk.TclError:
            pass

    def _open_submenu_at_hover(self) -> None:
        entry = self._entry_at(self._hover_row)
        if entry is not None and entry.kind == "sub":
            self._open_submenu(self._hover_row, entry)

    def _cancel_close(self) -> None:
        if self._close_job is not None:
            try:
                if self._win is not None:
                    self._win.after_cancel(self._close_job)
            except tk.TclError:
                pass
            self._close_job = None

    def _schedule_close(self, delay: int) -> None:
        self._cancel_close()
        try:
            if self._win is not None:
                self._close_job = self._win.after(delay, self._close_chain)
        except tk.TclError:
            self._close_job = None

    def _close_chain(self) -> None:
        parent = self._parent
        self.destroy()
        if parent is not None:
            parent._close_child()  # noqa: SLF001 - 同一模块内的树形关闭
            parent._schedule_close(140)  # noqa: SLF001

    def destroy(self) -> None:
        self._cancel_close()
        self._cancel_submenu()
        if self._child is not None:
            self._child.destroy()
            self._child = None
        if self._win is not None:
            try:
                self._win.destroy()
            except tk.TclError:
                pass
            self._win = None
        if self._on_close is not None:
            try:
                self._on_close()
            except Exception:
                pass


class MenuBar(tk.Frame):
    """应用栏里的自绘菜单条：一级标签 + 点击/悬停展开下拉。"""

    def __init__(self, parent, theme: ThemeContext, *, background: str | None = None):
        p = theme.palette
        self.theme = theme
        self.palette = p
        self._bg = background or p.header_bg
        super().__init__(parent, bg=self._bg)
        self._menus: list[
            tuple[str, str, Callable[[], Sequence[MenuEntry]], tk.Frame, tk.Label]
        ] = []
        self._open_menu: PopupMenu | None = None
        self._open_index: int | None = None
        self._font = theme.font_obj(FONT_AUX)

    # ---------------------------------------------------------------- 构建
    def add_menu(
        self,
        label: str,
        entries: Callable[[], Sequence[MenuEntry]],
        *,
        mnemonic: str = "",
    ) -> tk.Frame:
        holder = tk.Frame(self, bg=self._bg)
        holder.pack(side="left")
        text = tk.Label(
            holder,
            text=label,
            bg=self._bg,
            fg=self.palette.text_muted,
            font=self.theme.font(FONT_AUX),
            padx=self.theme.S(9),
            pady=self.theme.S(4),
            cursor="hand2",
        )
        text.pack()
        index = len(self._menus)
        self._menus.append((label, mnemonic, entries, holder, text))
        text.bind("<Button-1>", lambda _e, i=index: self._toggle(i), add="+")
        text.bind("<Enter>", lambda _e, i=index: self._hover(i), add="+")
        return holder

    # ---------------------------------------------------------------- 交互
    def _is_open(self) -> bool:
        return self._open_menu is not None

    def _toggle(self, index: int) -> None:
        if self._open_index == index and self._open_menu is not None:
            self._close()
            return
        self._open(index)

    def _hover(self, index: int) -> None:
        if self._is_open() and self._open_index != index:
            self._open(index)

    def _open(self, index: int) -> None:
        self._close()
        if index < 0 or index >= len(self._menus):
            return
        label, _mnemonic, builder, holder, _text = self._menus[index]
        try:
            entries = builder()
        except Exception:
            return
        menu = PopupMenu(self.winfo_toplevel(), self.theme, entries, on_close=self._on_popup_closed)
        menu._build()
        try:
            x = holder.winfo_rootx()
            y = holder.winfo_rooty() + holder.winfo_height() + self.theme.S(2)
        except tk.TclError:
            return
        menu._place(x, y)
        self._open_menu = menu
        self._open_index = index
        self._paint_states()

    def _close(self) -> None:
        if self._open_menu is not None:
            menu = self._open_menu
            self._open_menu = None
            self._open_index = None
            menu.destroy()
        self._paint_states()

    def _on_popup_closed(self) -> None:
        self._open_menu = None
        self._open_index = None
        self._paint_states()

    def _paint_states(self) -> None:
        p = self.palette
        for index, (_label, _mnemonic, _builder, holder, text) in enumerate(self._menus):
            active = index == self._open_index
            bg = p.surface_alt if active else self._bg
            try:
                holder.configure(bg=bg)
                text.configure(bg=bg, fg=p.text if active else p.text_muted)
            except tk.TclError:
                pass

    def bind_mnemonics(self, root: tk.Misc) -> None:
        """Alt+F / Alt+E … 展开对应菜单（原生菜单栏的键盘入口不能丢）。"""
        for index, (_label, mnemonic, _builder, _holder, _text) in enumerate(self._menus):
            if not mnemonic:
                continue
            try:
                root.bind_all(
                    "<Alt-KeyPress-%s>" % mnemonic.lower(),
                    lambda _e, i=index: (self._open(i), "break")[1],
                    add="+",
                )
            except tk.TclError:
                continue

    def on_theme(self, theme: ThemeContext) -> None:
        self.theme = theme
        self.palette = theme.palette
        self._bg = theme.palette.header_bg
        self._font = theme.font_obj(FONT_AUX)
        try:
            self.configure(bg=self._bg)
            for _label, _mnemonic, _builder, holder, text in self._menus:
                holder.configure(bg=self._bg)
                text.configure(bg=self._bg, fg=theme.palette.text_muted)
        except tk.TclError:
            pass


def show_context_menu(
    master: tk.Misc,
    theme: ThemeContext,
    entries: Sequence[MenuEntry],
    x_root: int,
    y_root: int,
) -> PopupMenu:
    """右键菜单：位置已经算好，直接铺开。"""
    menu = PopupMenu(master, theme, entries)
    menu._build()
    menu._place(int(x_root), int(y_root))
    return menu
