import os
import random
import threading
import time

import cv2
from auto_paodao.vision.image_io import imread, imwrite
import numpy as np
import pyautogui
import win32api
import win32con
import win32gui
from PIL import ImageGrab

from auto_paodao import paths
from auto_paodao.control.window import (
    get_all_windows_info,
    is_valid_window,
    wait_for_game_window,
)


# ========== Global config ==========
PROJECT_DIR = paths.PROJECT_ROOT
PLAY_MODE_SIGNAL_FILE = paths.PLAY_MODE_SIGNAL_FILE

GAME_WINDOW_KEYWORDS = [
    "\u4e09\u89d2\u6d32\u884c\u52a8",
    "Delta Force",
]
GAME_WINDOW_LOOKUP_TIMEOUT = 45
GAME_WINDOW_LAYOUT_WIDTH = 1600
GAME_WINDOW_LAYOUT_HEIGHT = 900
MATCH_THRESHOLD = 0.72
CHECK_INTERVAL = 0.5

# Mouse behavior
LOOK_TIME = (0.2, 0.6)
CLICK_DELAY = (0.1, 0.3)

# Startup/UI templates
MAIN_MENU_TEMPLATE = paths.template_path("ui_main_menu.png")
START_GAME_TEMPLATE = paths.template_path("start_game.png")
START_GAME_TEMPLATE_FALLBACK = paths.template_path("star_game.png")
PLAY_MODE_TEMPLATE = paths.template_path("ui_play_mode.png")
BEIZHAN_TEMPLATE = paths.template_path("prepare_loadout.png")
START_FLOW_TIMEOUT = 45
STARTUP_STEP_DELAY = 1.5
POST_TAB_CLICK_TEMPLATES = [
    BEIZHAN_TEMPLATE,
    paths.template_path("map_select.png"),
    paths.template_path("start_action.png"),
    paths.template_path("confirm_loadout.png"),
    paths.template_path("continue_button.png"),
    PLAY_MODE_TEMPLATE,
]

# Battle HUD detect
BATTLE_HUD_THRESHOLD = 0.70
BATTLE_HUD_TIMEOUT = 120
BATTLE_HUD_CONFIRM_HITS = 6
BATTLE_HUD_CONFIRM_INTERVAL = 0.5
BATTLE_HUD_REGION_SIZE = (300, 100)
BATTLE_HUD_MAX_LOCATION_DRIFT = 8
BATTLE_HUD_READY_GRACE_SECONDS = 5.0
BATTLE_READY_BLOCKING_TEMPLATES = [
    MAIN_MENU_TEMPLATE,
    START_GAME_TEMPLATE,
    START_GAME_TEMPLATE_FALLBACK,
    *POST_TAB_CLICK_TEMPLATES,
]
BATTLE_LOADED_TEMPLATE = paths.template_path("ui_battle_hud.png")

# Global hooks before each UI detect
START_GAME_ICON_TEMPLATE = START_GAME_TEMPLATE
START_GAME_ICON_THRESHOLD = MATCH_THRESHOLD
START_GAME_TAB_COOLDOWN = 1.0
_START_GAME_ICON_MISSING_WARNED = False
_LAST_START_GAME_TAB_AT = 0.0
GLOBAL_SPACE_PRESS_INTERVAL = 1.0
GLOBAL_SPACE_HOLD_TIME = (0.05, 0.1)


def mark_play_mode_seen():
    try:
        with open(PLAY_MODE_SIGNAL_FILE, "w", encoding="utf-8") as f:
            f.write(f"{time.time():.3f}\n")
    except Exception:
        pass


def force_game_window_layout(hwnd, width=1600, height=900):
    """Force game window to 1600x900 at top-right."""
    try:
        screen_w = win32api.GetSystemMetrics(0)
        screen_h = win32api.GetSystemMetrics(1)

        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        time.sleep(0.2)

        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        cur_w = right - left
        cur_h = bottom - top
        maybe_fullscreen = cur_w >= int(screen_w * 0.95) and cur_h >= int(screen_h * 0.95)

        if maybe_fullscreen:
            win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
            time.sleep(0.05)
            win32api.keybd_event(win32con.VK_RETURN, 0, 0, 0)
            time.sleep(0.05)
            win32api.keybd_event(win32con.VK_RETURN, 0, win32con.KEYEVENTF_KEYUP, 0)
            win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
            time.sleep(1.0)
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)

        target_x = max(0, screen_w - width)
        target_y = 0
        win32gui.SetWindowPos(
            hwnd,
            win32con.HWND_TOP,
            target_x,
            target_y,
            width,
            height,
            win32con.SWP_SHOWWINDOW,
        )

        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass

        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        print(
            f"[Window] forced layout -> pos=({left},{top}), size={right-left}x{bottom-top}, screen={screen_w}x{screen_h}"
        )
        return True
    except Exception as e:
        print(f"[WARN] force_game_window_layout failed: {e}")
        return False


def get_game_window_handle(timeout=30, current_hwnd=None, runtime_state=None):
    """Return one valid game window handle; all window acquisition goes through here."""
    try:
        if current_hwnd is not None:
            current_hwnd = int(current_hwnd)
            if is_valid_window(current_hwnd, allow_minimized=False):
                if runtime_state is not None:
                    runtime_state["hwnd"] = current_hwnd
                return current_hwnd
    except (TypeError, ValueError):
        current_hwnd = None

    if runtime_state is not None:
        runtime_state["hwnd"] = None

    hwnd, _ = wait_for_game_window(GAME_WINDOW_KEYWORDS, timeout=timeout)
    if hwnd:
        hwnd = int(hwnd)
        force_game_window_layout(hwnd, GAME_WINDOW_LAYOUT_WIDTH, GAME_WINDOW_LAYOUT_HEIGHT)
        if runtime_state is not None:
            runtime_state["hwnd"] = hwnd
        print(f"[Window] Game window ready, hwnd: {hwnd}")
        return hwnd

    print("鉂?Game window not found. Please make sure the game is running.")
    print("馃Л Current window list:")
    get_all_windows_info()
    return None


def capture_window(hwnd):
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    screenshot = ImageGrab.grab((left, top, right, bottom))
    return cv2.cvtColor(np.array(screenshot), cv2.COLOR_RGB2BGR)


def get_template_match_score(hwnd, template_path):
    """
    Return max template matching score in current window frame.
    This helper performs pure detection without any side effects.
    """
    try:
        template = imread(template_path, 0)
        if template is None:
            return 0.0

        screen = capture_window(hwnd)
        screen_gray = cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY)
        result = cv2.matchTemplate(screen_gray, template, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, _ = cv2.minMaxLoc(result)
        return float(max_val)
    except Exception:
        return 0.0


def match_template_in_window(hwnd, template_path, region_ratio=None, region_size=None):
    """
    Return template match details in a window or ROI.
    region_ratio is (x, y, w, h), each value relative to full screenshot size.
    region_size is (w, h) in pixels and is anchored to the bottom-left corner.
    """
    try:
        template = imread(template_path, 0)
        if template is None:
            return None

        screen = capture_window(hwnd)
        screen_gray = cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY)
        screen_h, screen_w = screen_gray.shape[:2]
        tpl_h, tpl_w = template.shape[:2]

        origin_x = 0
        origin_y = 0
        search_gray = screen_gray
        if region_size is not None:
            region_w = max(tpl_w, int(region_size[0]))
            region_h = max(tpl_h, int(region_size[1]))
            origin_x = 0
            origin_y = max(0, screen_h - region_h)
            end_x = min(screen_w, origin_x + region_w)
            end_y = screen_h
            search_gray = screen_gray[origin_y:end_y, origin_x:end_x]
        elif region_ratio is not None:
            rx, ry, rw, rh = region_ratio
            origin_x = max(0, min(screen_w - 1, int(screen_w * float(rx))))
            origin_y = max(0, min(screen_h - 1, int(screen_h * float(ry))))
            region_w = max(tpl_w, int(screen_w * float(rw)))
            region_h = max(tpl_h, int(screen_h * float(rh)))
            end_x = min(screen_w, origin_x + region_w)
            end_y = min(screen_h, origin_y + region_h)
            search_gray = screen_gray[origin_y:end_y, origin_x:end_x]

        search_h, search_w = search_gray.shape[:2]
        if search_w < tpl_w or search_h < tpl_h:
            return None

        result = cv2.matchTemplate(search_gray, template, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(result)
        abs_loc = (int(origin_x + max_loc[0]), int(origin_y + max_loc[1]))
        return {
            "score": float(max_val),
            "loc": abs_loc,
            "template_size": (int(tpl_w), int(tpl_h)),
            "screen_size": (int(screen_w), int(screen_h)),
        }
    except Exception:
        return None


def tap_key_once(vk_code, key_name, hold_time=(0.05, 0.12), after_wait=(0.25, 0.45)):
    win32api.keybd_event(vk_code, 0, 0, 0)
    time.sleep(random.uniform(*hold_time))
    win32api.keybd_event(vk_code, 0, win32con.KEYEVENTF_KEYUP, 0)
    print(f"鉁?Key tapped: {key_name}")
    time.sleep(random.uniform(*after_wait))


def _tap_space_quick():
    win32api.keybd_event(win32con.VK_SPACE, 0, 0, 0)
    time.sleep(random.uniform(*GLOBAL_SPACE_HOLD_TIME))
    win32api.keybd_event(win32con.VK_SPACE, 0, win32con.KEYEVENTF_KEYUP, 0)


def _global_space_presser_loop(stop_event, runtime_state):
    next_press_at = time.monotonic() + float(GLOBAL_SPACE_PRESS_INTERVAL)
    while not stop_event.is_set():
        hwnd = runtime_state.get("hwnd")
        if hwnd is not None and win32gui.IsWindow(int(hwnd)) and (not win32gui.IsIconic(int(hwnd))):
            now = time.monotonic()
            if now >= next_press_at:
                _tap_space_quick()
                next_press_at = now + float(GLOBAL_SPACE_PRESS_INTERVAL)
        else:
            next_press_at = time.monotonic() + float(GLOBAL_SPACE_PRESS_INTERVAL)

        stop_event.wait(0.05)


def _match_template_on_gray(screen_gray, template_path):
    """
    Match a template on an already captured grayscale frame.
    Returns: (score, max_loc, width, height)
    """
    template = imread(template_path, 0)
    if template is None:
        return 0.0, (0, 0), 0, 0
    h, w = template.shape[:2]
    result = cv2.matchTemplate(screen_gray, template, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(result)
    return float(max_val), max_loc, int(w), int(h)


def _click_match_center(hwnd, max_loc, w, h, double_click=False):
    left, top, _, _ = win32gui.GetWindowRect(hwnd)
    click_x = left + int(max_loc[0]) + int(w) // 2 + random.randint(-5, 5)
    click_y = top + int(max_loc[1]) + int(h) // 2 + random.randint(-3, 3)

    pyautogui.moveTo(click_x, click_y, random.uniform(*LOOK_TIME))
    time.sleep(random.uniform(*CLICK_DELAY))

    for _ in range(2 if double_click else 1):
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(random.uniform(*CLICK_DELAY))
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        if double_click:
            time.sleep(random.uniform(0.05, 0.1))


def _find_and_click_ui_raw(
    hwnd,
    template_path,
    threshold=MATCH_THRESHOLD,
    double_click=False,
    perform_click=True,
    log_match=True,
):
    try:
        template = imread(template_path, 0)
        if template is None:
            if log_match:
                print(f"鉂?Template not found: {template_path}")
            return False

        h, w = template.shape[:2]
        screen = capture_window(hwnd)
        screen_gray = cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY)
        result = cv2.matchTemplate(screen_gray, template, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(result)

        if max_val < threshold:
            return False

        if not perform_click:
            if log_match:
                print(f"鉁?UI detected (no click): {template_path} (score: {max_val:.2f})")
            return True

        left, top, _, _ = win32gui.GetWindowRect(hwnd)
        click_x = left + max_loc[0] + w // 2 + random.randint(-5, 5)
        click_y = top + max_loc[1] + h // 2 + random.randint(-3, 3)

        pyautogui.moveTo(click_x, click_y, random.uniform(*LOOK_TIME))
        time.sleep(random.uniform(*CLICK_DELAY))

        for _ in range(2 if double_click else 1):
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
            time.sleep(random.uniform(*CLICK_DELAY))
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
            if double_click:
                time.sleep(random.uniform(0.05, 0.1))

        if log_match:
            print(f"鉁?UI clicked: {template_path} (score: {max_val:.2f})")
        return True
    except Exception as e:
        print(f"鈿狅笍 UI detect/click error: {e}")
        return False


def find_and_click_ui(
    hwnd,
    template_path,
    threshold=MATCH_THRESHOLD,
    double_click=False,
    perform_click=True,
):
    global _START_GAME_ICON_MISSING_WARNED
    global _LAST_START_GAME_TAB_AT

    # Hook: detect start_game before each UI step, then tap TAB
    # Exception: if ui_play_mode exists in current frame, pause start_game detection
    play_mode_visible = False
    if os.path.exists(PLAY_MODE_TEMPLATE):
        play_mode_visible = _find_and_click_ui_raw(
            hwnd,
            PLAY_MODE_TEMPLATE,
            threshold=MATCH_THRESHOLD,
            perform_click=False,
            log_match=False,
        )

    if not play_mode_visible:
        if os.path.exists(START_GAME_ICON_TEMPLATE):
            start_game_visible = _find_and_click_ui_raw(
                hwnd,
                START_GAME_ICON_TEMPLATE,
                threshold=START_GAME_ICON_THRESHOLD,
                perform_click=False,
                log_match=False,
            )
            if start_game_visible:
                now = time.monotonic()
                if now - _LAST_START_GAME_TAB_AT >= START_GAME_TAB_COOLDOWN:
                    tap_key_once(
                        win32con.VK_TAB,
                        "TAB(start_game auto)",
                        hold_time=(0.05, 0.1),
                        after_wait=(0.05, 0.1),
                    )
                    _LAST_START_GAME_TAB_AT = now
        elif not _START_GAME_ICON_MISSING_WARNED:
            print(f"鈿狅笍 Missing template: {START_GAME_ICON_TEMPLATE}, skip start_game hook")
            _START_GAME_ICON_MISSING_WARNED = True

    matched = _find_and_click_ui_raw(
        hwnd,
        template_path,
        threshold=threshold,
        double_click=double_click,
        perform_click=perform_click,
    )
    if matched and template_path == PLAY_MODE_TEMPLATE:
        mark_play_mode_seen()
    return matched


def is_ui_visible(hwnd, template_path, threshold=MATCH_THRESHOLD):
    if not os.path.exists(template_path):
        return False
    return _find_and_click_ui_raw(
        hwnd,
        template_path,
        threshold=threshold,
        perform_click=False,
        log_match=False,
    )


def wait_for_ui(
    hwnd,
    template_path,
    timeout=60,
    threshold=MATCH_THRESHOLD,
    perform_click=True,
):
    start_time = time.time()
    while time.time() - start_time < timeout:
        if find_and_click_ui(hwnd, template_path, threshold, perform_click=perform_click):
            return True
        time.sleep(CHECK_INTERVAL)
    print(f"鉂?UI wait timeout: {template_path}")
    return False


def wait_for_beizhan_or_play_mode(hwnd, timeout=60, threshold=MATCH_THRESHOLD):
    start_time = time.time()
    while time.time() - start_time < timeout:
        if find_and_click_ui(hwnd, PLAY_MODE_TEMPLATE, threshold=threshold, perform_click=True):
            print(f"[Skip] clicked {PLAY_MODE_TEMPLATE}; skip {BEIZHAN_TEMPLATE}")
            return "play_mode"
        if find_and_click_ui(hwnd, BEIZHAN_TEMPLATE, threshold=threshold, perform_click=True):
            return "beizhan"
        time.sleep(CHECK_INTERVAL)
    print(f"UI wait timeout: {BEIZHAN_TEMPLATE}")
    return None


def wait_for_full_game_window_ready(hwnd, timeout=120):
    visible_templates = [t for t in BATTLE_READY_BLOCKING_TEMPLATES if os.path.exists(t)]
    start_time = time.time()

    while time.time() - start_time < timeout:
        if not is_valid_window(hwnd, allow_minimized=False):
            return False

        try:
            frame = capture_window(hwnd)
            h, w = frame.shape[:2]
        except Exception as e:
            print(f"鈿狅笍 Screenshot failed, retrying: {e}")
            time.sleep(CHECK_INTERVAL)
            continue

        if w < 800 or h < 600:
            time.sleep(CHECK_INTERVAL)
            continue

        blocking_template = None
        for template_path in visible_templates:
            if find_and_click_ui(hwnd, template_path, threshold=MATCH_THRESHOLD, perform_click=False):
                blocking_template = template_path
                break

        if blocking_template is None:
            print(f"鉁?Full-window battle-ready detected: {w}x{h}")
            return True

        print(f"鈴?Still in startup UI stage: {blocking_template}")
        time.sleep(CHECK_INTERVAL)

    print("鉂?Full-window battle-ready timeout")
    return False


def resolve_start_game_template():
    if os.path.exists(START_GAME_TEMPLATE):
        return START_GAME_TEMPLATE
    if os.path.exists(START_GAME_TEMPLATE_FALLBACK):
        print(f"鈿狅笍 Missing {START_GAME_TEMPLATE}, fallback to {START_GAME_TEMPLATE_FALLBACK}")
        return START_GAME_TEMPLATE_FALLBACK
    print(
        f"鈿狅笍 Missing {START_GAME_TEMPLATE}/{START_GAME_TEMPLATE_FALLBACK}, "
        f"will still try {START_GAME_TEMPLATE}"
    )
    return START_GAME_TEMPLATE


def wait_for_startup_entry_state(hwnd, timeout=START_FLOW_TIMEOUT):
    """
    Detect the current startup UI stage and click the visible actionable template.
    Returns:
    - ("play_mode", None): final play mode was clicked.
    - ("post_clicked", next_index): a POST_TAB template was clicked; continue after it.
    - ("start_game", None): start_game is visible; tap TAB then continue POST_TAB flow.
    - ("main_menu", None): main menu was clicked; continue normal Step2 flow.
    - (None, None): nothing matched before timeout.
    """
    start_time = time.time()
    while time.time() - start_time < timeout:
        try:
            screen = capture_window(hwnd)
            screen_gray = cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY)
        except Exception as e:
            print(f"⚠️ Step1 capture failed, retrying: {e}")
            time.sleep(CHECK_INTERVAL)
            continue

        # Prefer later-stage templates first. Some early-stage UI fragments can remain
        # visible after the flow advances, so ui_main_menu must be the last fallback.
        for post_idx in range(len(POST_TAB_CLICK_TEMPLATES) - 1, -1, -1):
            template_path = POST_TAB_CLICK_TEMPLATES[post_idx]
            score, loc, w, h = _match_template_on_gray(screen_gray, template_path)
            if score >= MATCH_THRESHOLD and w > 0 and h > 0:
                _click_match_center(hwnd, loc, w, h, double_click=False)
                print(f"[Resume] clicked {template_path} (score: {score:.2f})")
                if template_path == PLAY_MODE_TEMPLATE:
                    mark_play_mode_seen()
                    return "play_mode", None
                return "post_clicked", post_idx + 1

        start_template = resolve_start_game_template()
        start_score, _, start_w, start_h = _match_template_on_gray(screen_gray, start_template)
        if start_score >= MATCH_THRESHOLD and start_w > 0 and start_h > 0:
            print(f"[Resume] detected {start_template} (score: {start_score:.2f}), continue at TAB")
            return "start_game", None

        menu_score, menu_loc, menu_w, menu_h = _match_template_on_gray(screen_gray, MAIN_MENU_TEMPLATE)
        if menu_score >= MATCH_THRESHOLD and menu_w > 0 and menu_h > 0:
            _click_match_center(hwnd, menu_loc, menu_w, menu_h, double_click=False)
            print(f"[Flow] clicked {MAIN_MENU_TEMPLATE} (score: {menu_score:.2f})")
            if find_and_click_ui(hwnd, PLAY_MODE_TEMPLATE, threshold=MATCH_THRESHOLD, perform_click=True):
                print(f"[FastPath] clicked {PLAY_MODE_TEMPLATE} right after main menu")
                return "play_mode", None
            if find_and_click_ui(hwnd, BEIZHAN_TEMPLATE, threshold=MATCH_THRESHOLD, perform_click=True):
                print(f"[FastPath] clicked {BEIZHAN_TEMPLATE} right after main menu")
                return "post_clicked", 1
            return "main_menu", None

        time.sleep(CHECK_INTERVAL)
    return None, None


def wait_for_main_menu_or_play_mode(hwnd, timeout=START_FLOW_TIMEOUT):
    state, next_index = wait_for_startup_entry_state(hwnd, timeout=timeout)
    if state == "post_clicked" and next_index == 1:
        return "beizhan"
    if state == "post_clicked":
        return "post_clicked"
    return state


def run_post_tab_click_templates(hwnd, start_index=0, timeout=START_FLOW_TIMEOUT):
    start_index = int(max(0, min(start_index, len(POST_TAB_CLICK_TEMPLATES))))
    for step_idx, template_path in enumerate(POST_TAB_CLICK_TEMPLATES[start_index:], start=5 + start_index):
        print(f"Step {step_idx} (detect+click): {template_path}")
        if template_path == BEIZHAN_TEMPLATE:
            result = wait_for_beizhan_or_play_mode(hwnd, timeout=timeout, threshold=MATCH_THRESHOLD)
            if result == "play_mode":
                return True
            if result != "beizhan":
                return False
            time.sleep(STARTUP_STEP_DELAY)
            continue
        if not wait_for_ui(hwnd, template_path, timeout=timeout, perform_click=True):
            return False
        time.sleep(STARTUP_STEP_DELAY)
    return True


def run_game_startup_flow(hwnd, timeout=START_FLOW_TIMEOUT):
    print("\n馃殌 Running startup UI flow...")

    print(f"Step 1 (detect current UI): {MAIN_MENU_TEMPLATE} / later startup templates")
    first_step_result, next_post_index = wait_for_startup_entry_state(hwnd, timeout=timeout)
    if first_step_result == "play_mode":
        return True

    if first_step_result == "post_clicked":
        time.sleep(STARTUP_STEP_DELAY)
        return run_post_tab_click_templates(
            hwnd,
            start_index=0 if next_post_index is None else int(next_post_index),
            timeout=timeout,
        )

    if first_step_result == "start_game":
        time.sleep(STARTUP_STEP_DELAY)
        print("Step 4: tap TAB")
        tap_key_once(win32con.VK_TAB, "TAB", after_wait=(STARTUP_STEP_DELAY, STARTUP_STEP_DELAY))
        return run_post_tab_click_templates(hwnd, start_index=0, timeout=timeout)

    if first_step_result != "main_menu":
        return False

    time.sleep(STARTUP_STEP_DELAY)
    print("Step 2: tap ESC")
    tap_key_once(win32con.VK_ESCAPE, "ESC", after_wait=(STARTUP_STEP_DELAY, STARTUP_STEP_DELAY))

    start_template = resolve_start_game_template()
    print(f"Step 3 (detect only): {start_template}")
    if not wait_for_ui(hwnd, start_template, timeout=timeout, perform_click=False):
        return False

    time.sleep(STARTUP_STEP_DELAY)
    print("Step 4: tap TAB")
    tap_key_once(win32con.VK_TAB, "TAB", after_wait=(STARTUP_STEP_DELAY, STARTUP_STEP_DELAY))

    return run_post_tab_click_templates(hwnd, start_index=0, timeout=timeout)


def wait_until_battle_hud_ready(hwnd, runtime_state=None):
    """
    UI-only flow:
    1) wait full game window ready
    2) detect ui_battle_hud.png
    """
    while True:
        if not wait_for_full_game_window_ready(hwnd, timeout=120):
            print("鈿狅笍 Full-window check timeout, retrying")
            if not is_valid_window(hwnd, allow_minimized=False):
                print("鈿狅笍 Window handle invalid during retry, searching again...")
                hwnd = get_game_window_handle(
                    timeout=GAME_WINDOW_LOOKUP_TIMEOUT,
                    current_hwnd=hwnd,
                    runtime_state=runtime_state,
                )
                if not hwnd:
                    print("鉂?Reacquire window failed, retry after 10s")
                    time.sleep(10)
                    continue
            time.sleep(2)
            continue

        print("✅ Full-window ready, now verifying ui_battle_hud.png")
        print(
            f"[HUD] search region: bottom-left "
            f"{BATTLE_HUD_REGION_SIZE[0]}x{BATTLE_HUD_REGION_SIZE[1]} px"
        )
        if BATTLE_HUD_READY_GRACE_SECONDS > 0:
            print(f"[HUD] grace wait before detection: {BATTLE_HUD_READY_GRACE_SECONDS:.1f}s")
            time.sleep(float(BATTLE_HUD_READY_GRACE_SECONDS))

        hud_check_start = time.time()
        consecutive_hits = 0
        last_hud_loc = None

        while time.time() - hud_check_start < BATTLE_HUD_TIMEOUT:
            if not is_valid_window(hwnd, allow_minimized=False):
                print("⚠️ Window handle invalid during HUD check, searching again...")
                hwnd = get_game_window_handle(
                    timeout=GAME_WINDOW_LOOKUP_TIMEOUT,
                    current_hwnd=hwnd,
                    runtime_state=runtime_state,
                )
                if not hwnd:
                    print("❌ Reacquire window failed, retry after 10s")
                    time.sleep(10)
                    break
                consecutive_hits = 0
                last_hud_loc = None
                time.sleep(2)
                continue

            match = match_template_in_window(
                hwnd,
                BATTLE_LOADED_TEMPLATE,
                region_size=BATTLE_HUD_REGION_SIZE,
            )
            score = 0.0 if match is None else float(match["score"])
            loc = None if match is None else match["loc"]
            stable_location = True
            if loc is not None and last_hud_loc is not None:
                stable_location = (
                    abs(int(loc[0]) - int(last_hud_loc[0])) <= BATTLE_HUD_MAX_LOCATION_DRIFT
                    and abs(int(loc[1]) - int(last_hud_loc[1])) <= BATTLE_HUD_MAX_LOCATION_DRIFT
                )
            if score >= BATTLE_HUD_THRESHOLD and loc is not None and stable_location:
                consecutive_hits += 1
                last_hud_loc = loc
                print(
                    f"⏳ ui_battle_hud candidate matched: score={score:.2f}, "
                    f"loc={loc}, hits={consecutive_hits}/{BATTLE_HUD_CONFIRM_HITS}"
                )
                if consecutive_hits >= BATTLE_HUD_CONFIRM_HITS:
                    print(f"✅ ui_battle_hud confirmed: score={score:.2f}")
                    return True
            elif score >= BATTLE_HUD_THRESHOLD and loc is not None:
                print(
                    f"鈿狅笍 ui_battle_hud location drift: score={score:.2f}, "
                    f"loc={loc}, last={last_hud_loc}; reset hits"
                )
                consecutive_hits = 1
                last_hud_loc = loc
            else:
                if consecutive_hits > 0:
                    print(f"⚠️ ui_battle_hud became unstable (score={score:.2f}), reset hits")
                consecutive_hits = 0
                last_hud_loc = None

            time.sleep(BATTLE_HUD_CONFIRM_INTERVAL)

        print("⚠️ ui_battle_hud not stably detected within timeout, retrying")
        time.sleep(2)


if __name__ == "__main__":
    pyautogui.FAILSAFE = False

    print("\n=== UI recognition mode (navigation removed) ===")
    hwnd = None
    runtime_state = {"hwnd": None}
    global_space_stop_event = threading.Event()
    global_space_thread = threading.Thread(
        target=_global_space_presser_loop,
        args=(global_space_stop_event, runtime_state),
        daemon=True,
    )
    global_space_thread.start()
    print(f"[INFO] global fixed-interval SPACE enabled: every {GLOBAL_SPACE_PRESS_INTERVAL:.2f}s")

    try:
        while True:
            try:
                hwnd = get_game_window_handle(
                    timeout=GAME_WINDOW_LOOKUP_TIMEOUT,
                    current_hwnd=hwnd,
                    runtime_state=runtime_state,
                )
                if not hwnd:
                    print("[WARN] Game window not ready, retry after 10s")
                    time.sleep(10)
                    continue

                if not run_game_startup_flow(hwnd):
                    print("⚠️ Startup UI flow failed, retry after 5s")
                    time.sleep(5)
                    continue

                if wait_until_battle_hud_ready(hwnd):
                    print("✅ ui_battle_hud.png detected, UI flow complete")
                    break
            except Exception as e:
                print(f"⚠️ Runtime error, retrying: {e}")
                time.sleep(3)

    except KeyboardInterrupt:
        print("\n\n🛑 Stopped by user")
    finally:
        global_space_stop_event.set()
        if global_space_thread.is_alive():
            global_space_thread.join(timeout=1.0)
