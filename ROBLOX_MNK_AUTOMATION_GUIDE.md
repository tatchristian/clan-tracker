# Windows Mouse & Keyboard (MnK) Automation Guide for Roblox

Zero-dependency Python (`ctypes` + Win32 API) patterns verified to work reliably with the Roblox Windows desktop client.

---

## 1. Why Naive Automation Fails in Roblox
1. **Background `PostMessage` clicks are ignored** — Roblox expects real OS-level cursor and keyboard input (`SendInput`), not window messages.
2. **`SetForegroundWindow` fails from background threads** — Windows blocks stealing focus unless you attach to the current foreground thread first (`AttachThreadInput`).
3. **`SetCursorPos` alone does not update Roblox's UI cursor** — Teleporting the cursor leaves Roblox's internal mouse tracker stale until a relative `MOUSEEVENTF_MOVE` event fires.
4. **`KEYEVENTF_UNICODE` is often ignored by Roblox `TextBox`** — Roblox expects real virtual-key (`wVk`) + hardware scan codes (`MapVirtualKeyW`).
5. **DPI scaling breaks coordinates** — Without Per-Monitor DPI Awareness (`SetProcessDpiAwareness(2)`), screen capture and `SetCursorPos` disagree on scaled displays or multi-monitor setups.

---

## 2. DPI Awareness & Win32 `SendInput` Structs (64-bit Python)
Always declare DPI awareness at module import before reading any window rect:

```python
import ctypes
import ctypes.wintypes as wintypes

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-Monitor DPI Aware v2
except Exception:
    user32.SetProcessDPIAware()
```

Exact 64-bit `INPUT` union (`sizeof(INPUT) == 40`):

```python
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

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
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]

def _send_inputs(inputs: list[INPUT]) -> None:
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
```

---

## 3. Finding & Focusing the Roblox Window
Prefer an exact `"Roblox"` window title over browser tabs whose titles also contain `"Roblox"`, and use `AttachThreadInput` so `SetForegroundWindow` succeeds even when triggered from a background thread (e.g. a local web server):

```python
def focus_window(hwnd: int) -> None:
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    fg = user32.GetForegroundWindow()
    if fg and fg != hwnd:
        fg_tid = user32.GetWindowThreadProcessId(fg, None)
        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        if fg_tid and fg_tid != cur_tid:
            user32.AttachThreadInput(cur_tid, fg_tid, True)
            user32.SetForegroundWindow(hwnd)
            user32.BringWindowToTop(hwnd)
            user32.AttachThreadInput(cur_tid, fg_tid, False)
            time.sleep(0.35)
            return
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.35)
```

Use `GetClientRect` + `ClientToScreen` to convert normalized `(0.0–1.0)` UI coordinates into physical screen pixels (works across any resolution or monitor):

```python
def get_client_rect(hwnd: int) -> tuple[int, int, int, int]:
    rect = RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    top_left = POINT(rect.left, rect.top)
    user32.ClientToScreen(hwnd, ctypes.byref(top_left))
    return (top_left.x, top_left.y, rect.right - rect.left, rect.bottom - rect.top)
```

---

## 4. Real-Cursor Mouse Move & Click
Move the OS cursor, send a `(+1, 0)` then `(-1, 0)` relative `MOUSEEVENTF_MOVE` nudge so Roblox's UI cursor syncs, wait for hover state, and hold `LEFTDOWN` briefly (`0.06s–0.10s`) so Roblox's render loop registers the click:

```python
def move_and_click(screen_x: int, screen_y: int, hover_delay: float = 0.07) -> None:
    user32.SetCursorPos(int(screen_x), int(screen_y))
    time.sleep(0.03)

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
```

---

## 5. Keyboard Input (`Ctrl+A`, `Backspace`, Typing, `Tab`)
Translate each character with `VkKeyScanW` + `MapVirtualKeyW` so Roblox receives hardware scan codes (handling `Shift` automatically), with `KEYEVENTF_UNICODE` only as a fallback:

```python
VK_TAB, VK_SHIFT, VK_CONTROL, VK_BACK, VK_A = 0x09, 0x10, 0x11, 0x08, 0x41

def _key_input(vk: int, scan: int = 0, flags: int = 0) -> INPUT:
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.union.ki = KEYBDINPUT(vk, scan, flags, 0, None)
    return inp

def press_tab() -> None:
    scan = user32.MapVirtualKeyW(VK_TAB, 0)
    _send_inputs([_key_input(VK_TAB, scan, 0), _key_input(VK_TAB, scan, KEYEVENTF_KEYUP)])

def clear_and_type(text: str) -> None:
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
    _send_inputs([_key_input(VK_BACK, bk_scan, 0), _key_input(VK_BACK, bk_scan, KEYEVENTF_KEYUP)])
    time.sleep(0.08)

    shift_scan = user32.MapVirtualKeyW(VK_SHIFT, 0)
    for ch in text:
        vk_state = user32.VkKeyScanW(ord(ch))
        if vk_state == -1:
            code = ord(ch)
            _send_inputs([_key_input(0, code, KEYEVENTF_UNICODE), _key_input(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)])
        else:
            vk = vk_state & 0xFF
            shift_state = (vk_state >> 8) & 0xFF
            scan = user32.MapVirtualKeyW(vk, 0)
            seq = []
            if shift_state & 1:
                seq.append(_key_input(VK_SHIFT, shift_scan, 0))
            seq.append(_key_input(vk, scan, 0))
            seq.append(_key_input(vk, scan, KEYEVENTF_KEYUP))
            if shift_state & 1:
                seq.append(_key_input(VK_SHIFT, shift_scan, KEYEVENTF_KEYUP))
            _send_inputs(seq)
        time.sleep(0.005)
```

---

## 6. Fast Loading-Screen Check (`<1ms`)
Avoid wasting OCR/capture cycles during black loading fades by sampling 5 points via `GetDC(0)` + `GetPixel`:

```python
def is_window_black(hwnd: int, threshold: int = 18) -> bool:
    left, top, width, height = get_client_rect(hwnd)
    if width <= 0 or height <= 0:
        return False
    hdc = user32.GetDC(0)
    if not hdc:
        return False
    try:
        for nx, ny in ((0.2, 0.2), (0.8, 0.2), (0.5, 0.5), (0.2, 0.8), (0.8, 0.8)):
            color = gdi32.GetPixel(hdc, int(left + nx * width), int(top + ny * height))
            if color == -1:
                return False
            r, g, b = color & 0xFF, (color >> 8) & 0xFF, (color >> 16) & 0xFF
            if r > threshold or g > threshold or b > threshold:
                return False
        return True
    finally:
        user32.ReleaseDC(0, hdc)
```

## 7. Practical Tips
- **Privilege parity**: Run Python and Roblox at the same Windows privilege level (both normal user); UIPI blocks `SendInput` to an elevated window.
- **Animating UI popups**: Wait `0.12s–0.38s` after clicking a list item before reading/clicking a sliding popup button, and re-read its bounding box right before clicking.
- **Toggle overlays carefully**: Only click toggle icons (like Roblox chat) when OCR confirms the overlay is actually open; use `Tab` (`press_tab()`) to dismiss the top-right playerlist.
