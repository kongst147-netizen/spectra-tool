"""将光谱图写入 Windows 图片剪贴板。"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from io import BytesIO
from typing import BinaryIO

from PIL import Image

_CF_DIB = 8
_GMEM_MOVEABLE = 0x0002


def copy_image_to_clipboard(owner: int, png: BinaryIO) -> None:
    """将 PNG 转为 Windows 可粘贴的位图，保留图表的背景色和分辨率。"""
    if os.name != "nt":
        raise OSError("The image clipboard requires Windows.")
    with Image.open(png) as image, BytesIO() as dib:
        image.convert("RGB").save(dib, format="DIB", dpi=image.info.get("dpi", (96, 96)))
        data = dib.getvalue()

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.OpenClipboard.argtypes = (wintypes.HWND,)
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = ()
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = ()
    user32.CloseClipboard.restype = wintypes.BOOL

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = (wintypes.HGLOBAL,)
    kernel32.GlobalFree.restype = wintypes.HGLOBAL

    handle = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(data))
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            kernel32.GlobalUnlock(handle)

        if not user32.OpenClipboard(owner):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not user32.EmptyClipboard() or not user32.SetClipboardData(_CF_DIB, handle):
                raise ctypes.WinError(ctypes.get_last_error())
            handle = None  # 写入成功后由系统管理位图内存
        finally:
            user32.CloseClipboard()
    finally:
        if handle:
            kernel32.GlobalFree(handle)
