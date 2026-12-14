"""Windows real-cursor input, window focus, and screenshot helpers (stdlib + PowerShell)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import subprocess
import time
from pathlib import Path

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

# Ensure pixel coordinates match physical screen coordinates on scaled displays.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

VK_TAB = 0x09
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_BACK = 0x08
VK_A = 0x41
VK_F11 = 0x7A

SW_MAXIMIZE = 3
SW_RESTORE = 9
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
MONITOR_DEFAULTTONEAREST = 2


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def _send_inputs(inputs: list[INPUT]) -> None:
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def find_window(title_substring: str = "Roblox") -> int | None:
    """Return the HWND of the visible Roblox client window, or None if not found."""
    matches: list[tuple[int, str]] = []
    needle = title_substring.lower()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def enum_cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
        if needle in title.lower():
            matches.append((hwnd, title))
        return True

    user32.EnumWindows(enum_cb, 0)
    if not matches:
        return None
    # Prefer exact "Roblox" window title over browser tabs containing "Roblox".
    for hwnd, title in matches:
        if title.strip().lower() == needle:
            return hwnd
    return matches[0][0]


def focus_window(hwnd: int) -> None:
    """Restore and reliably bring target window to foreground even from a background thread."""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    fg = user32.GetForegroundWindow()
    if fg and fg != hwnd:
        fg_tid = user32.GetWindowThreadProcessId(fg, None)
        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        if fg_tid and fg_tid != cur_tid:
            user32.AttachThreadInput(cur_tid, fg_tid, True)
            user32.SetForegroundWindow(hwnd)
            user32.BringWindowToTop(hwnd)
            user32.AttachThreadInput(cur_tid, fg_tid, False)
        else:
            user32.SetForegroundWindow(hwnd)
    else:
        user32.SetForegroundWindow(hwnd)
    time.sleep(0.35)


def get_client_rect(hwnd: int) -> tuple[int, int, int, int]:
    """Return (left, top, width, height) of the window's client area in screen pixels."""
    rect = RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    top_left = POINT(rect.left, rect.top)
    user32.ClientToScreen(hwnd, ctypes.byref(top_left))
    width = rect.right - rect.left
    height = rect.bottom - rect.top
    return (top_left.x, top_left.y, width, height)


def move_and_click(screen_x: int, screen_y: int, hover_delay: float = 0.07) -> None:
    """Move the real OS cursor, nudge relative mouse for Roblox UI sync, and left-click."""
    user32.SetCursorPos(int(screen_x), int(screen_y))
    time.sleep(0.03)
    # Relative move wakes Roblox's UI cursor tracking after SetCursorPos.
    nudge1 = INPUT(type=INPUT_MOUSE)
    nudge1.union.mi = MOUSEINPUT(1, 0, 0, MOUSEEVENTF_MOVE, 0, None)
    nudge2 = INPUT(type=INPUT_MOUSE)
    nudge2.union.mi = MOUSEINPUT(-1, 0, 0, MOUSEEVENTF_MOVE, 0, None)
    _send_inputs([nudge1, nudge2])
    time.sleep(hover_delay)

    down = INPUT(type=INPUT_MOUSE)
    down.union.mi = MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, None)
    up = INPUT(type=INPUT_MOUSE)
    up.union.mi = MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, None)
    _send_inputs([down])
    time.sleep(0.06)
    _send_inputs([up])


def _key_input(vk: int, scan: int = 0, flags: int = 0) -> INPUT:
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.union.ki = KEYBDINPUT(vk, scan, flags, 0, None)
    return inp


def _press_key(vk: int) -> None:
    """Press and release a single virtual key via scan code."""
    scan = user32.MapVirtualKeyW(vk, 0)
    _send_inputs([
        _key_input(vk, scan, 0),
        _key_input(vk, scan, KEYEVENTF_KEYUP),
    ])


def press_tab() -> None:
    """Press and release Tab (toggles Roblox's top-right playerlist/friends panel)."""
    _press_key(VK_TAB)


def clear_and_type(text: str) -> None:
    """Send Ctrl+A, Backspace, then type text via virtual-key + scan codes (Roblox-safe)."""
    ctrl_scan = user32.MapVirtualKeyW(VK_CONTROL, 0)
    a_scan = user32.MapVirtualKeyW(VK_A, 0)
    _send_inputs([
        _key_input(VK_CONTROL, ctrl_scan, 0),
        _key_input(VK_A, a_scan, 0),
        _key_input(VK_A, a_scan, KEYEVENTF_KEYUP),
        _key_input(VK_CONTROL, ctrl_scan, KEYEVENTF_KEYUP),
    ])
    time.sleep(0.06)

    bk_scan = user32.MapVirtualKeyW(VK_BACK, 0)
    _send_inputs([
        _key_input(VK_BACK, bk_scan, 0),
        _key_input(VK_BACK, bk_scan, KEYEVENTF_KEYUP),
    ])
    time.sleep(0.08)

    shift_scan = user32.MapVirtualKeyW(VK_SHIFT, 0)
    for ch in text:
        vk_state = user32.VkKeyScanW(ord(ch))
        if vk_state == -1:
            code = ord(ch)
            _send_inputs([
                _key_input(0, code, KEYEVENTF_UNICODE),
                _key_input(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP),
            ])
        else:
            vk = vk_state & 0xFF
            shift_state = (vk_state >> 8) & 0xFF
            scan = user32.MapVirtualKeyW(vk, 0)
            seq: list[INPUT] = []
            if shift_state & 1:
                seq.append(_key_input(VK_SHIFT, shift_scan, 0))
            seq.append(_key_input(vk, scan, 0))
            seq.append(_key_input(vk, scan, KEYEVENTF_KEYUP))
            if shift_state & 1:
                seq.append(_key_input(VK_SHIFT, shift_scan, KEYEVENTF_KEYUP))
            _send_inputs(seq)
        time.sleep(0.005)


def is_window_black(hwnd: int, threshold: int = 18) -> bool:
    """Fast (<1ms) check whether the Roblox client area is currently a black loading screen."""
    left, top, width, height = get_client_rect(hwnd)
    if width <= 0 or height <= 0:
        return False
    hdc = user32.GetDC(0)
    if not hdc:
        return False
    try:
        points = ((0.2, 0.2), (0.8, 0.2), (0.5, 0.5), (0.2, 0.8), (0.8, 0.8))
        for nx, ny in points:
            color = gdi32.GetPixel(hdc, int(left + nx * width), int(top + ny * height))
            if color == -1:
                return False
            r = color & 0xFF
            g = (color >> 8) & 0xFF
            b = (color >> 16) & 0xFF
            if r > threshold or g > threshold or b > threshold:
                return False
        return True
    finally:
        user32.ReleaseDC(0, hdc)


def capture_window_png(
    hwnd: int,
    out_path: Path,
    crop_box: tuple[float, float, float, float] | None = None,
) -> Path:
    """Capture the window client area (or normalized crop_box) to a PNG file."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    left, top, width, height = get_client_rect(hwnd)
    if width <= 0 or height <= 0:
        raise RuntimeError(f"Invalid Roblox client dimensions: {width}x{height}")

    if crop_box is not None:
        cx, cy, cw, ch = crop_box
        left = int(left + cx * width)
        top = int(top + cy * height)
        width = max(1, int(cw * width))
        height = max(1, int(ch * height))

    escaped = str(out_path).replace("'", "''")
    ps_script = (
        "Add-Type -AssemblyName System.Drawing; "
        f"$bmp = New-Object System.Drawing.Bitmap({width}, {height}); "
        "$g = [System.Drawing.Graphics]::FromImage($bmp); "
        f"$g.CopyFromScreen({left}, {top}, 0, 0, $bmp.Size); "
        f"$bmp.Save('{escaped}', [System.Drawing.Imaging.ImageFormat]::Png); "
        "$g.Dispose(); $bmp.Dispose()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
        check=True,
        capture_output=True,
        text=True,
    )
    return out_path


def _get_monitor_rects(hwnd: int) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int]]:
    """Return (monitor_rect, work_rect) as (left, top, right, bottom) for hwnd's display."""
    hmon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    if not hmon or not user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
        w = user32.GetSystemMetrics(0)
        h = user32.GetSystemMetrics(1)
        return ((0, 0, w, h), (0, 0, w, h))
    m = info.rcMonitor
    wk = info.rcWork
    return (
        (m.left, m.top, m.right, m.bottom),
        (wk.left, wk.top, wk.right, wk.bottom),
    )


def compute_16_9_rect(work_rect: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """Compute a centered 16:9 (x, y, width, height) inside the monitor work area."""
    w_left, w_top, w_right, w_bottom = work_rect
    work_w = max(1, w_right - w_left)
    work_h = max(1, w_bottom - w_top)
    target_h = int(work_h * 0.90)
    target_w = min(work_w, int(round(target_h * 16 / 9)))
    if target_w == work_w:
        target_h = min(work_h, int(round(target_w * 9 / 16)))
    x = w_left + (work_w - target_w) // 2
    y = w_top + (work_h - target_h) // 2
    return (x, y, target_w, target_h)


def ensure_16_9_window(hwnd: int, max_aspect: float = 1.9) -> dict[str, object] | None:
    """If hwnd is wider than max_aspect (e.g. ultrawide), resize it to 16:9 and return restore state."""
    _left, _top, width, height = get_client_rect(hwnd)
    if height <= 0 or (width / height) <= max_aspect:
        return None

    win_rect = RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(win_rect))
    orig_rect = (
        win_rect.left,
        win_rect.top,
        win_rect.right - win_rect.left,
        win_rect.bottom - win_rect.top,
    )
    was_maximized = bool(user32.IsZoomed(hwnd))
    mon_rect, work_rect = _get_monitor_rects(hwnd)
    was_fullscreen = (
        not was_maximized
        and win_rect.left <= mon_rect[0]
        and win_rect.top <= mon_rect[1]
        and win_rect.right >= mon_rect[2]
        and win_rect.bottom >= mon_rect[3]
    )

    if was_fullscreen:
        _press_key(VK_F11)
        time.sleep(0.45)
    elif was_maximized:
        user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(0.25)

    x, y, tw, th = compute_16_9_rect(work_rect)
    user32.SetWindowPos(hwnd, 0, x, y, tw, th, SWP_NOZORDER | SWP_NOACTIVATE)
    time.sleep(0.35)
    return {
        "orig_rect": orig_rect,
        "was_maximized": was_maximized,
        "was_fullscreen": was_fullscreen,
    }


def restore_window(hwnd: int, saved_state: dict[str, object] | None) -> None:
    """Restore hwnd to its original size/maximized/fullscreen state after capture."""
    if not saved_state:
        return
    if saved_state.get("was_fullscreen"):
        focus_window(hwnd)
        _press_key(VK_F11)
        time.sleep(0.35)
    elif saved_state.get("was_maximized"):
        user32.ShowWindow(hwnd, SW_MAXIMIZE)
    else:
        ox, oy, ow, oh = saved_state["orig_rect"]  # type: ignore[misc]
        user32.SetWindowPos(hwnd, 0, ox, oy, ow, oh, SWP_NOZORDER | SWP_NOACTIVATE)
