"""Put text on the Windows clipboard (no extra dependencies)."""
from __future__ import annotations

import ctypes
import sys
from io import StringIO

from rich.console import Console

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


def to_plain(renderable, width: int = 120) -> str:
    """Render any rich renderable / str to plain text."""
    if isinstance(renderable, str):
        return renderable
    buf = StringIO()
    Console(file=buf, width=width, color_system=None, force_terminal=False,
            legacy_windows=False).print(renderable)
    return "\n".join(line.rstrip() for line in buf.getvalue().splitlines()).strip("\n")


def copy(text: str) -> bool:
    if sys.platform != "win32":
        return False
    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
    k32.GlobalAlloc.restype = ctypes.c_void_p
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [ctypes.c_void_p]
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    data = text.replace("\n", "\r\n").encode("utf-16-le") + b"\x00\x00"
    if not u32.OpenClipboard(None):
        return False
    try:
        u32.EmptyClipboard()
        h = k32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        ptr = k32.GlobalLock(h)
        ctypes.memmove(ptr, data, len(data))
        k32.GlobalUnlock(h)
        return bool(u32.SetClipboardData(CF_UNICODETEXT, h))
    finally:
        u32.CloseClipboard()
