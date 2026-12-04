import ctypes
import random
import time

import win32api
import win32con
import win32gui
import win32process

# Comment rewritten in English for encoding safety.
TIMEOUT_TOTAL = 1200        # Comment rewritten in English for encoding safety.
TIMEOUT_STEP = 1            # Comment rewritten in English for encoding safety.
MIN_WINDOW_WIDTH = 800      # Comment rewritten in English for encoding safety.
MIN_WINDOW_HEIGHT = 600     # Comment rewritten in English for encoding safety.
ACTIVATE_RETRY_TIMES = 3    # Comment rewritten in English for encoding safety.


def get_all_windows_info():
    """Print all visible window info for title debugging."""

    def enum_windows_proc(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return True

        title = win32gui.GetWindowText(hwnd)
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        width = right - left
        height = bottom - top
        if title and width > 0 and height > 0:
            print(f"句柄: {hwnd} | 标题: {title} | 大小: {width}x{height}")
        return True

    print("=== 所有可见窗口列表 ===")
    win32gui.EnumWindows(enum_windows_proc, None)
    print("========================")


def is_valid_window(hwnd, allow_minimized=False):
    """Validate whether a window handle is valid."""
    if not hwnd:
        return False

    try:
        if not win32gui.IsWindow(hwnd):
            return False
        if not win32gui.IsWindowVisible(hwnd):
            return False
        if not allow_minimized and win32gui.IsIconic(hwnd):
            return False

        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        if right - left <= 0 or bottom - top <= 0:
            return False
        return True
    except Exception:
        return False


def find_game_window(title_keywords):
    """Find the game window by title keywords.
    :param title_keywords: List of title keywords, for example ["Delta Force", "Game Name"]
    :return: Matched window handle, or None if not found"""
    matched_windows = []

    def enum_windows_proc(hwnd, _):
        if not is_valid_window(hwnd, allow_minimized=True):
            return True

        title = win32gui.GetWindowText(hwnd)
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        width = right - left
        height = bottom - top

        for keyword in title_keywords:
            if keyword.lower() in title.lower():
                if width >= MIN_WINDOW_WIDTH and height >= MIN_WINDOW_HEIGHT:
                    matched_windows.append((width * height, hwnd, title))
                break
        return True

    win32gui.EnumWindows(enum_windows_proc, None)

    if not matched_windows:
        return None

    # Comment rewritten in English for encoding safety.
    matched_windows.sort(key=lambda item: item[0], reverse=True)
    return matched_windows[0][1]


def activate_window(hwnd):
    """Activate the window with retries.
    Key point: avoid direct SetFocus calls (often denied across processes)."""
    if not is_valid_window(hwnd, allow_minimized=True):
        return False

    user32 = ctypes.windll.user32

    for retry in range(ACTIVATE_RETRY_TIMES):
        try:
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            else:
                win32gui.ShowWindow(hwnd, win32con.SW_SHOW)

            current_tid = win32api.GetCurrentThreadId()
            target_tid, _ = win32process.GetWindowThreadProcessId(hwnd)

            fg_hwnd = win32gui.GetForegroundWindow()
            fg_tid = 0
            if fg_hwnd:
                fg_tid, _ = win32process.GetWindowThreadProcessId(fg_hwnd)

            attached_tids = []
            try:
                if fg_tid and fg_tid != current_tid:
                    if user32.AttachThreadInput(current_tid, fg_tid, True):
                        attached_tids.append(fg_tid)

                if target_tid and target_tid != current_tid:
                    if user32.AttachThreadInput(current_tid, target_tid, True):
                        attached_tids.append(target_tid)

                win32gui.BringWindowToTop(hwnd)
                win32gui.SetForegroundWindow(hwnd)
                win32gui.SetWindowPos(
                    hwnd,
                    win32con.HWND_TOP,
                    0,
                    0,
                    0,
                    0,
                    win32con.SWP_NOMOVE | win32con.SWP_NOSIZE,
                )
            finally:
                for tid in reversed(attached_tids):
                    user32.AttachThreadInput(current_tid, tid, False)

            time.sleep(0.2 + random.uniform(0.1, 0.3))
            if win32gui.GetForegroundWindow() == hwnd:
                return True

            print(f"第{retry + 1}次激活失败，重试中...")
            time.sleep(0.3)

        except Exception as exc:
            print(f"激活异常: {exc}，重试中...")
            if "拒绝访问" in str(exc) or "(5," in str(exc):
                print("提示: 目标窗口权限更高时，请用管理员权限运行脚本。")
            time.sleep(0.3)

    return False


def wait_for_game_window(title_keywords, timeout=TIMEOUT_TOTAL):
    """Wait for and activate the game window; return (None, None) on timeout."""
    start_time = time.time()

    while time.time() - start_time < timeout:
        hwnd = find_game_window(title_keywords)
        if not hwnd:
            time.sleep(TIMEOUT_STEP)
            continue

        if activate_window(hwnd):
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            width = right - left
            height = bottom - top
            title = win32gui.GetWindowText(hwnd)

            print(f"成功激活游戏窗口: {title}")
            print(f"窗口坐标: left={left}, top={top}, width={width}, height={height}")
            return hwnd, (left, top, width, height)

        time.sleep(TIMEOUT_STEP)

    print("超时未找到或激活游戏窗口")
    return None, None


def send_mouse_click(hwnd, x, y, button="left", double_click=False):
    """Send mouse click messages to a window (coordinates are client-area relative)."""
    if not is_valid_window(hwnd, allow_minimized=False):
        print("窗口无效，无法发送点击")
        return False

    x = int(x) + random.randint(-2, 2)
    y = int(y) + random.randint(-2, 2)

    if button == "left":
        down_msg = win32con.WM_LBUTTONDOWN
        up_msg = win32con.WM_LBUTTONUP
        wparam = win32con.MK_LBUTTON
    elif button == "right":
        down_msg = win32con.WM_RBUTTONDOWN
        up_msg = win32con.WM_RBUTTONUP
        wparam = win32con.MK_RBUTTON
    else:
        return False

    lparam = win32api.MAKELONG(x, y)

    win32gui.SendMessage(hwnd, down_msg, wparam, lparam)
    time.sleep(random.uniform(0.05, 0.15))
    win32gui.SendMessage(hwnd, up_msg, 0, lparam)

    if double_click:
        time.sleep(random.uniform(0.1, 0.2))
        win32gui.SendMessage(hwnd, down_msg, wparam, lparam)
        time.sleep(random.uniform(0.05, 0.15))
        win32gui.SendMessage(hwnd, up_msg, 0, lparam)

    time.sleep(random.uniform(0.1, 0.3))
    return True


def send_key_press(hwnd, key_code):
    """Send a key press to a window."""
    if not is_valid_window(hwnd, allow_minimized=False):
        print("窗口无效，无法发送按键")
        return False

    win32gui.SendMessage(hwnd, win32con.WM_KEYDOWN, key_code, 0)
    time.sleep(random.uniform(0.05, 0.1))
    win32gui.SendMessage(hwnd, win32con.WM_KEYUP, key_code, 0)
    time.sleep(random.uniform(0.1, 0.2))
    return True


if __name__ == "__main__":
    # Comment rewritten in English for encoding safety.
    # get_all_windows_info()

    # Comment rewritten in English for encoding safety.
    GAME_TITLE_KEYWORDS = ["三角洲行动", "Delta Force"]

    # Comment rewritten in English for encoding safety.
    hwnd, window_rect = wait_for_game_window(GAME_TITLE_KEYWORDS)
    if not hwnd:
        raise SystemExit(1)

    # Comment rewritten in English for encoding safety.
    _, _, width, height = window_rect
    send_mouse_click(hwnd, width // 2, height // 2, button="left")

    print("脚本启动完成")
