import argparse
import ctypes
import os
import time

import cv2
import numpy as np
import psutil
import win32api
import win32con
import win32gui
import win32process
from PIL import ImageGrab


from auto_paodao import paths


PROJECT_DIR = paths.PROJECT_ROOT
PNG_DIR = paths.TEMPLATES_DIR
DEFAULT_PROCESS_KEYWORD = "deltaforceclient-win64-shipping"
DEFAULT_THRESHOLD = 0.72
DEFAULT_STAGE_TIMEOUT = 45.0
DEFAULT_TASK_SELECTOR_TIMEOUT = 45.0
DEFAULT_OPTIONAL_STAGE_TIMEOUT = 5.0
DEFAULT_POLL_INTERVAL = 0.20
DEFAULT_AFTER_CLICK_DELAY = 0.80
DEFAULT_AFTER_ESC_DELAY = 0.80
DEFAULT_MIRROR_SLIDE_REGION_WIDTH = 365
DEFAULT_MIRROR_SLIDE_REGION_HEIGHT = 900
DEFAULT_MIRROR_WHEEL_INTERVAL = 0.08
DEFAULT_TASK_THRESHOLD = 0.72
DEFAULT_TASK_UNACCEPTED_TIMEOUT = 8.0
DEFAULT_TASK_ACCEPT_TIMEOUT = 8.0
DEFAULT_TASK_REWARD_TIMEOUT = 8.0
DEFAULT_TASK_AFTER_CLICK_DELAY = 0.50
DEFAULT_TASK_NAME = "内勤1"
TASK_ALREADY_COMPLETED_ROW_PADDING = 42
TASK_ROW_STATUS_LEFT_GAP = 8
TASK_ROW_STATUS_RIGHT_MARGIN = 4
TASK_ROW_STATUS_VERTICAL_PADDING = 18


TEMPLATE_FILE_ALIASES = {
    "进入部门": "enter_department",
    "枪匠": "gunsmith",
    "内勤1_选择": "indoor_task_1_select",
    "内勤2": "indoor_task_2",
    "AK74选择": "ak74_select",
    "枪械来源": "weapon_source",
    "买枪": "buy_weapon",
    "确认购买枪械": "confirm_buy_weapon",
    "进入改枪": "enter_gun_mod",
    "改装部位": "modify_part",
    "提交物品": "submit_item",
    "确认提交": "confirm_submit",
    "UZI选择": "uzi_select",
    "UZI弹匣": "uzi_magazine",
    "购买": "buy",
    "任务未接取": "task_unclaimed",
    "接取": "accept_task",
    "部门任务完成": "task_completed",
    "部门任务已经完成": "task_already_completed",
    "任务正在进程": "task_in_progress",
    "领取奖励": "claim_reward",
}


def png_path(name):
    return os.path.join(PNG_DIR, f"{TEMPLATE_FILE_ALIASES.get(name, name)}.png")


def stage(name, path=None, action="click", optional=False, timeout=None):
    return {
        "name": name,
        "path": path or png_path(name),
        "action": action,
        "optional": bool(optional),
        "timeout": timeout,
    }


ENTRY_STAGES = [
    stage("进入部门"),
    stage("枪匠"),
]

TASK_FLOWS = [
    {
        "name": "内勤1",
        "selector": stage("内勤1_选择"),
        "skip_selector_when_already_completed": True,
        "steps": [
            stage("AK74选择"),
            stage("枪械来源"),
            stage("买枪"),
            stage("确认购买枪械"),
            stage("进入改枪"),
            stage("改装部位"),
            stage("提交物品"),
            stage("确认提交"),
        ],
    },
    {
        "name": "内勤2",
        "selector": stage("内勤2"),
        "skip_selector_when_already_completed": True,
        "direct_accept_after_selector": True,
        "steps": [
            stage("UZI选择"),
            stage("枪械来源"),
            stage("买枪"),
            stage("确认购买枪械"),
            stage("进入改枪"),
            stage("改装部位"),
            stage("UZI弹匣"),
            stage("购买"),
            stage("提交物品"),
            stage("确认提交"),
        ],
        "in_progress_steps": [
            stage("进入改枪"),
            stage("改装部位"),
            stage("购买"),
            stage("提交物品"),
            stage("确认提交"),
        ],
    },
]

ESC_AFTER_CLICK_STAGES = {"确认购买枪械", "购买"}
ESC_BEFORE_DELAY_BY_STAGE = {"购买": 1.0}
TASK_UNACCEPTED_TEMPLATE = png_path("任务未接取")
TASK_ACCEPT_TEMPLATE = png_path("接取")
TASK_COMPLETED_TEMPLATE = png_path("部门任务完成")
TASK_ALREADY_COMPLETED_TEMPLATE = png_path("部门任务已经完成")
TASK_IN_PROGRESS_TEMPLATE = png_path("任务正在进程")
TASK_REWARD_TEMPLATE = png_path("领取奖励")
TASK_FLOW_CONTINUE = "continue"
TASK_FLOW_CLAIMED = "claimed"
TASK_FLOW_FAILED = "failed"
TASK_STATE_MATCHED = "matched"
TASK_STATE_COMPLETED = "completed"
TASK_STATE_TIMEOUT = "timeout"
TASK_SELECTOR_NORMAL = "normal"
TASK_SELECTOR_ALREADY_COMPLETED = "already_completed"
TASK_SELECTOR_UNACCEPTED = "unaccepted"
TASK_SELECTOR_IN_PROGRESS = "in_progress"


def set_process_dpi_aware():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _build_process_keywords(process_keyword):
    key = str(process_keyword or "").strip().lower()
    if not key:
        return []
    if key.endswith(".exe"):
        return [key, key[:-4]]
    return [key, f"{key}.exe"]


def _get_process_name(pid):
    try:
        return (psutil.Process(int(pid)).name() or "").lower()
    except Exception:
        return ""


def _list_target_windows(process_keyword):
    keywords = _build_process_keywords(process_keyword)
    if not keywords:
        return []

    windows = []

    def _enum_proc(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            if win32gui.GetParent(hwnd):
                return True
            if win32gui.GetWindow(hwnd, win32con.GW_OWNER):
                return True

            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            width = int(right - left)
            height = int(bottom - top)
            if width < 200 or height < 200:
                return True

            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            process_name = _get_process_name(pid)
            if not any(k and k in process_name for k in keywords):
                return True

            windows.append(
                {
                    "hwnd": int(hwnd),
                    "pid": int(pid),
                    "process_name": process_name,
                    "title": win32gui.GetWindowText(hwnd),
                    "class_name": win32gui.GetClassName(hwnd),
                    "left": int(left),
                    "top": int(top),
                    "width": width,
                    "height": height,
                }
            )
        except Exception:
            return True
        return True

    win32gui.EnumWindows(_enum_proc, None)
    windows.sort(key=lambda item: int(item["width"]) * int(item["height"]), reverse=True)
    return windows


def wait_for_target_window(process_keyword, timeout=30.0, interval=0.35):
    start = time.time()
    while time.time() - start < float(timeout):
        windows = _list_target_windows(process_keyword)
        if windows:
            return windows[0]
        time.sleep(float(max(0.05, interval)))
    return None


def capture_window_client_bgr(hwnd):
    if not win32gui.IsWindow(int(hwnd)):
        raise RuntimeError(f"Window handle invalid: {hwnd}")
    if win32gui.IsIconic(int(hwnd)):
        raise RuntimeError(f"Window minimized: {hwnd}")

    left, top = win32gui.ClientToScreen(int(hwnd), (0, 0))
    _, _, width, height = win32gui.GetClientRect(int(hwnd))
    width = int(width)
    height = int(height)
    if width <= 0 or height <= 0:
        raise RuntimeError(f"Invalid client size: {width}x{height}")

    bbox = (int(left), int(top), int(left + width), int(top + height))
    try:
        img = ImageGrab.grab(bbox=bbox, all_screens=True)
    except TypeError:
        img = ImageGrab.grab(bbox=bbox)
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


def get_client_size(hwnd):
    _, _, width, height = win32gui.GetClientRect(int(hwnd))
    return int(width), int(height)


def load_template_gray(path, name):
    if not os.path.exists(path):
        raise FileNotFoundError(f"{name} template missing: {path}")

    raw = np.fromfile(path, dtype=np.uint8)
    image = cv2.imdecode(raw, cv2.IMREAD_GRAYSCALE)
    if image is None:
        raise FileNotFoundError(f"{name} template read failed: {path}")

    h, w = image.shape[:2]
    print(f"[INFO] template loaded: {name}, size={w}x{h}, path={path}")
    return image, (int(w), int(h))


def match_template(screen_bgr, template_gray):
    if screen_bgr is None or template_gray is None:
        return 0.0, (0, 0)

    screen_gray = cv2.cvtColor(screen_bgr, cv2.COLOR_BGR2GRAY)
    sh, sw = screen_gray.shape[:2]
    th, tw = template_gray.shape[:2]
    if tw <= 0 or th <= 0 or tw > sw or th > sh:
        return 0.0, (0, 0)

    result = cv2.matchTemplate(screen_gray, template_gray, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(result)
    return float(max_val), (int(max_loc[0]), int(max_loc[1]))


def get_task_row_status_roi(frame, selector_top_left, selector_size, marker_size):
    if frame is None:
        return None

    frame_h, frame_w = frame.shape[:2]
    selector_w, selector_h = selector_size
    marker_w, marker_h = marker_size
    selector_x = int(selector_top_left[0])
    selector_y = int(selector_top_left[1])
    selector_cy = selector_y + int(selector_h) // 2

    half_h = max(
        int(selector_h),
        int(marker_h),
        int(TASK_ALREADY_COMPLETED_ROW_PADDING),
    ) + int(TASK_ROW_STATUS_VERTICAL_PADDING)
    y0 = max(0, int(selector_cy - half_h))
    y1 = min(int(frame_h), int(selector_cy + half_h))

    x0 = min(
        int(frame_w),
        max(0, int(selector_x + selector_w + TASK_ROW_STATUS_LEFT_GAP)),
    )
    x1 = max(0, int(frame_w - TASK_ROW_STATUS_RIGHT_MARGIN))
    if x1 <= x0 or y1 <= y0:
        return None
    if int(marker_w) > (x1 - x0) or int(marker_h) > (y1 - y0):
        return None
    return x0, y0, x1, y1


def match_template_in_roi(frame, template_gray, template_size, roi, threshold):
    if roi is None:
        return None

    x0, y0, x1, y1 = roi
    crop = frame[int(y0):int(y1), int(x0):int(x1)]
    score, rel_top_left = match_template(crop, template_gray)
    if score < float(threshold):
        return None

    return {
        "score": float(score),
        "top_left": (int(x0 + rel_top_left[0]), int(y0 + rel_top_left[1])),
        "roi": (int(x0), int(y0), int(x1), int(y1)),
    }


def detect_task_row_statuses(frame, selector_top_left, selector_size, task_templates, threshold):
    statuses = {}
    if task_templates is None:
        return statuses

    status_keys = ("already_completed", "unaccepted", "in_progress")
    for key in status_keys:
        if key not in task_templates:
            continue
        marker_template, marker_size = task_templates[key]
        roi = get_task_row_status_roi(
            frame=frame,
            selector_top_left=selector_top_left,
            selector_size=selector_size,
            marker_size=marker_size,
        )
        match = match_template_in_roi(
            frame=frame,
            template_gray=marker_template,
            template_size=marker_size,
            roi=roi,
            threshold=threshold,
        )
        if match is not None:
            statuses[key] = match

    return statuses


def click_client_point(hwnd, x, y):
    sx, sy = win32gui.ClientToScreen(int(hwnd), (int(x), int(y)))
    win32api.SetCursorPos((int(sx), int(sy)))
    time.sleep(0.03)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.03)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    return int(sx), int(sy)


def client_to_screen_point(hwnd, x, y):
    sx, sy = win32gui.ClientToScreen(int(hwnd), (int(x), int(y)))
    return int(sx), int(sy)


def click_template_match(hwnd, frame, name, template_size, score, top_left, detail=None):
    tw, th = template_size
    cx = top_left[0] + int(tw) // 2
    cy = top_left[1] + int(th) // 2
    frame_h, frame_w = frame.shape[:2]
    client_w, client_h = get_client_size(hwnd)
    click_x = int(round(float(cx) * float(client_w) / float(max(1, frame_w))))
    click_y = int(round(float(cy) * float(client_h) / float(max(1, frame_h))))
    sx, sy = click_client_point(hwnd, click_x, click_y)
    detail_text = f", {detail}" if detail else ""
    print(
        f"\n[CLICK] {name}: score={score:.3f}{detail_text}, "
        f"match=({cx},{cy}), client=({click_x},{click_y}), screen=({sx},{sy}), "
        f"frame={frame_w}x{frame_h}, client_size={client_w}x{client_h}, "
        f"top_left=({top_left[0]},{top_left[1]})"
    )
    return True


def claim_completed_department_task(hwnd, task_templates, args, reason):
    reward_template, reward_size = task_templates["reward"]
    print(f"[INFO] {reason}，准备点击领取奖励。")
    claimed = wait_and_click_stage(
        hwnd=hwnd,
        name="领取奖励",
        template_gray=reward_template,
        template_size=reward_size,
        threshold=args.task_threshold,
        timeout=args.task_reward_timeout,
        poll_interval=args.poll_interval,
    )
    if not claimed:
        print("[WARN] 已识别到部门任务完成，但领取奖励按钮超时未识别。")
    return claimed


def wait_task_state_or_completed(
    hwnd,
    name,
    template_gray,
    template_size,
    task_templates,
    threshold,
    timeout,
    poll_interval,
):
    completed_template, _ = task_templates["completed"]
    start = time.time()
    last_log = 0.0

    while True:
        if timeout is not None and timeout > 0 and (time.time() - start) > float(timeout):
            print(f"\n[WARN] {name} timeout after {float(timeout):.1f}s")
            return TASK_STATE_TIMEOUT

        if not win32gui.IsWindow(int(hwnd)):
            print(f"\n[WARN] {name} window invalid")
            return TASK_STATE_TIMEOUT

        try:
            frame = capture_window_client_bgr(hwnd)
        except Exception as exc:
            now = time.time()
            if now - last_log >= 1.0:
                print(f"[{name}] capture failed: {exc}")
                last_log = now
            time.sleep(float(max(0.05, poll_interval)))
            continue

        completed_score, completed_top_left = match_template(frame, completed_template)
        if completed_score >= float(threshold):
            print(
                f"\n[INFO] 任务状态检测到部门任务完成: score={completed_score:.3f}, "
                f"top_left=({completed_top_left[0]},{completed_top_left[1]})"
            )
            return TASK_STATE_COMPLETED

        score, top_left = match_template(frame, template_gray)
        if score >= float(threshold):
            click_template_match(
                hwnd=hwnd,
                frame=frame,
                name=name,
                template_size=template_size,
                score=score,
                top_left=top_left,
            )
            return TASK_STATE_MATCHED

        now = time.time()
        if now - last_log >= 0.5:
            print(
                f"[SCAN] {name}: score={score:.3f}, 部门任务完成={completed_score:.3f} "
                f"< {float(threshold):.2f}",
                end="\r",
                flush=True,
            )
            last_log = now

        time.sleep(float(max(0.05, poll_interval)))


def handle_task_state_after_selector(hwnd, flow_name, task_templates, args, direct_accept=False):
    if task_templates is None:
        return TASK_FLOW_CONTINUE

    unaccepted_template, unaccepted_size = task_templates["unaccepted"]
    accept_template, accept_size = task_templates["accept"]
    print(f"[INFO] {flow_name} 选择后检查任务状态。")

    task_state = wait_task_state_or_completed(
        hwnd=hwnd,
        name="任务未接取",
        template_gray=unaccepted_template,
        template_size=unaccepted_size,
        task_templates=task_templates,
        threshold=args.task_threshold,
        timeout=args.task_unaccepted_timeout,
        poll_interval=args.poll_interval,
    )
    if task_state == TASK_STATE_COMPLETED:
        if claim_completed_department_task(hwnd, task_templates, args, f"{flow_name} 选择后识别到部门任务完成"):
            return TASK_FLOW_CLAIMED
        return TASK_FLOW_FAILED
    if task_state != TASK_STATE_MATCHED:
        if direct_accept:
            print(f"[INFO] {flow_name} 选择后未识别到任务未接取，尝试直接点击接取。")
            accept_state = wait_task_state_or_completed(
                hwnd=hwnd,
                name="接取",
                template_gray=accept_template,
                template_size=accept_size,
                task_templates=task_templates,
                threshold=args.task_threshold,
                timeout=args.task_accept_timeout,
                poll_interval=args.poll_interval,
            )
            if accept_state == TASK_STATE_COMPLETED:
                if claim_completed_department_task(hwnd, task_templates, args, f"{flow_name} 直接接取检查中识别到部门任务完成"):
                    return TASK_FLOW_CLAIMED
                return TASK_FLOW_FAILED
            if accept_state == TASK_STATE_MATCHED:
                return TASK_FLOW_CONTINUE
            print(f"[WARN] {flow_name} 直接接取按钮超时未识别，继续任务流程。")
        print(f"[INFO] {flow_name} 选择后未识别到任务未接取，继续任务流程。")
        return TASK_FLOW_CONTINUE

    time.sleep(float(max(0.0, args.task_after_click_delay)))
    accept_state = wait_task_state_or_completed(
        hwnd=hwnd,
        name="接取",
        template_gray=accept_template,
        template_size=accept_size,
        task_templates=task_templates,
        threshold=args.task_threshold,
        timeout=args.task_accept_timeout,
        poll_interval=args.poll_interval,
    )
    if accept_state == TASK_STATE_COMPLETED:
        if claim_completed_department_task(hwnd, task_templates, args, f"{flow_name} 接取检查中识别到部门任务完成"):
            return TASK_FLOW_CLAIMED
        return TASK_FLOW_FAILED
    if accept_state != TASK_STATE_MATCHED:
        print("[WARN] 已点击任务未接取，但接取按钮超时未识别。")
        return TASK_FLOW_FAILED

    return TASK_FLOW_CONTINUE


def wait_wheel_down_until_click_stage(
    hwnd,
    name,
    template_gray,
    template_size,
    threshold,
    timeout,
    poll_interval,
    args,
):
    client_w, client_h = get_client_size(hwnd)
    region_w = int(min(max(1, args.mirror_slide_region_width), max(1, client_w)))
    region_h = int(min(max(1, args.mirror_slide_region_height), max(1, client_h)))
    wheel_x = int(region_w // 2)
    wheel_y = int(region_h // 2)
    screen_x, screen_y = client_to_screen_point(hwnd, wheel_x, wheel_y)
    wheel_interval = float(max(0.0, args.mirror_wheel_interval))

    win32api.SetCursorPos((screen_x, screen_y))
    time.sleep(0.05)
    print(
        f"[WHEEL] {name}: start continuous wheel down until matched, "
        f"client=({wheel_x},{wheel_y}), screen=({screen_x},{screen_y}), "
        f"region={region_w}x{region_h}, client_size={client_w}x{client_h}"
    )

    start = time.time()
    tw, th = template_size
    last_log = 0.0
    wheel_count = 0

    while True:
        if timeout is not None and timeout > 0 and (time.time() - start) > float(timeout):
            print(f"\n[WARN] {name} timeout after {float(timeout):.1f}s, wheel_count={wheel_count}")
            return False

        if not win32gui.IsWindow(int(hwnd)):
            print(f"\n[WARN] {name} window invalid")
            return False

        try:
            frame = capture_window_client_bgr(hwnd)
            score, top_left = match_template(frame, template_gray)
        except Exception as exc:
            now = time.time()
            if now - last_log >= 1.0:
                print(f"[{name}] capture failed during wheel: {exc}")
                last_log = now
            time.sleep(float(max(0.05, wheel_interval)))
            continue

        if score >= float(threshold):
            click_template_match(
                hwnd=hwnd,
                frame=frame,
                name=name,
                template_size=template_size,
                score=score,
                top_left=top_left,
                detail=f"wheel_count={wheel_count}",
            )
            return True

        win32api.SetCursorPos((screen_x, screen_y))
        win32api.mouse_event(win32con.MOUSEEVENTF_WHEEL, 0, 0, -120, 0)
        wheel_count += 1

        now = time.time()
        if now - last_log >= 0.5:
            print(
                f"[WHEEL] {name}: score={score:.3f} < {float(threshold):.2f}, "
                f"wheel_count={wheel_count}",
                end="\r",
                flush=True,
            )
            last_log = now

        time.sleep(float(max(0.02, min(max(0.05, poll_interval), max(0.02, wheel_interval)))))


def tap_key_once(vk_code, name, hold_sec=0.05):
    win32api.keybd_event(int(vk_code), 0, 0, 0)
    time.sleep(float(max(0.01, hold_sec)))
    win32api.keybd_event(int(vk_code), 0, win32con.KEYEVENTF_KEYUP, 0)
    print(f"[KEY] {name} pressed once")


def wait_and_click_stage(
    hwnd,
    name,
    template_gray,
    template_size,
    threshold,
    timeout,
    poll_interval,
):
    start = time.time()
    tw, th = template_size
    last_log = 0.0

    while True:
        if timeout is not None and timeout > 0 and (time.time() - start) > float(timeout):
            print(f"\n[WARN] {name} timeout after {float(timeout):.1f}s")
            return False

        if not win32gui.IsWindow(int(hwnd)):
            print(f"\n[WARN] {name} window invalid")
            return False

        try:
            frame = capture_window_client_bgr(hwnd)
        except Exception as exc:
            now = time.time()
            if now - last_log >= 1.0:
                print(f"[{name}] capture failed: {exc}")
                last_log = now
            time.sleep(float(max(0.05, poll_interval)))
            continue

        score, top_left = match_template(frame, template_gray)

        if score >= float(threshold):
            click_template_match(
                hwnd=hwnd,
                frame=frame,
                name=name,
                template_size=template_size,
                score=score,
                top_left=top_left,
            )
            return True

        now = time.time()
        if now - last_log >= 0.5:
            print(f"[SCAN] {name}: score={score:.3f} < {float(threshold):.2f}", end="\r", flush=True)
            last_log = now

        time.sleep(float(max(0.05, poll_interval)))


def iter_flow_stages(task_flows):
    for item in ENTRY_STAGES:
        yield item
    for flow in task_flows:
        yield flow["selector"]
        for item in flow["steps"]:
            yield item
        for item in flow.get("in_progress_steps", []):
            yield item


def load_stage_templates(task_flows):
    loaded = {}
    load_missing_stage_templates(loaded, task_flows)
    return loaded


def load_missing_stage_templates(loaded, task_flows):
    for item in iter_flow_stages(task_flows):
        name = item["name"]
        if name in loaded:
            continue
        loaded[name] = load_template_gray(item["path"], name)
    return loaded


def load_task_state_templates(loaded_templates):
    unaccepted_template, unaccepted_size = load_template_gray(
        TASK_UNACCEPTED_TEMPLATE,
        "任务未接取",
    )
    accept_template, accept_size = load_template_gray(
        TASK_ACCEPT_TEMPLATE,
        "接取",
    )
    completed_template, completed_size = load_template_gray(
        TASK_COMPLETED_TEMPLATE,
        "部门任务完成",
    )
    already_completed_template, already_completed_size = load_template_gray(
        TASK_ALREADY_COMPLETED_TEMPLATE,
        "部门任务已经完成",
    )
    in_progress_template, in_progress_size = load_template_gray(
        TASK_IN_PROGRESS_TEMPLATE,
        "任务正在进程",
    )
    reward_template, reward_size = loaded_templates.get("领取奖励") or load_template_gray(
        TASK_REWARD_TEMPLATE,
        "领取奖励",
    )
    return {
        "unaccepted": (unaccepted_template, unaccepted_size),
        "accept": (accept_template, accept_size),
        "completed": (completed_template, completed_size),
        "already_completed": (already_completed_template, already_completed_size),
        "in_progress": (in_progress_template, in_progress_size),
        "reward": (reward_template, reward_size),
    }


def select_task_flows(task_name):
    if not task_name:
        selected = [
            flow
            for flow in TASK_FLOWS
            if flow["name"].lower() == DEFAULT_TASK_NAME.lower()
        ]
        if selected:
            return selected
        raise ValueError(f"Default task missing: {DEFAULT_TASK_NAME}")

    wanted = str(task_name).strip().lower()
    selected = [
        flow
        for flow in TASK_FLOWS
        if flow["name"].lower() == wanted or flow["selector"]["name"].lower() == wanted
    ]
    if not selected:
        available = ", ".join(flow["name"] for flow in TASK_FLOWS)
        raise ValueError(f"Unknown task name: {task_name}. Available tasks: {available}")
    return selected


def select_remaining_task_flows(completed_task_names):
    completed = {str(name).lower() for name in completed_task_names}
    return [
        flow
        for flow in TASK_FLOWS
        if flow["name"].lower() not in completed
    ]


def wait_and_click_task_selector(hwnd, task_flows, loaded_templates, task_templates, args):
    selector_items = [
        (flow, flow["selector"], *loaded_templates[flow["selector"]["name"]])
        for flow in task_flows
    ]
    if not selector_items:
        raise ValueError("No task flows configured.")

    start = time.time()
    last_log = 0.0
    timeout = float(args.task_selector_timeout)

    while True:
        if timeout > 0 and (time.time() - start) > timeout:
            print(f"\n[WARN] task selector timeout after {timeout:.1f}s")
            return None

        if not win32gui.IsWindow(int(hwnd)):
            print("\n[WARN] task selector window invalid")
            return None

        try:
            frame = capture_window_client_bgr(hwnd)
        except Exception as exc:
            now = time.time()
            if now - last_log >= 1.0:
                print(f"[TASK] selector capture failed: {exc}")
                last_log = now
            time.sleep(float(max(0.05, args.poll_interval)))
            continue

        best = None
        scores = []
        skipped_completed = []
        row_status_counts = {
            "already_completed": 0,
            "unaccepted": 0,
            "in_progress": 0,
        }
        for flow, selector, template_gray, template_size in selector_items:
            score, top_left = match_template(frame, template_gray)
            row_statuses = {}
            if score >= float(args.threshold):
                row_statuses = detect_task_row_statuses(
                    frame=frame,
                    selector_top_left=top_left,
                    selector_size=template_size,
                    task_templates=task_templates,
                    threshold=args.task_threshold,
                )
                for status_key in row_statuses:
                    row_status_counts[status_key] += 1

            if (
                flow.get("skip_selector_when_already_completed")
                and score >= float(args.threshold)
                and "already_completed" in row_statuses
            ):
                status_score = row_statuses["already_completed"]["score"]
                scores.append(f"{flow['name']}=done-skip({score:.3f}/{status_score:.3f})")
                skipped_completed.append(flow["name"])
                if len(selector_items) == 1:
                    return {
                        "flow": flow,
                        "selector_state": TASK_SELECTOR_ALREADY_COMPLETED,
                    }
                continue

            unaccepted = score >= float(args.threshold) and "unaccepted" in row_statuses
            in_progress = score >= float(args.threshold) and "in_progress" in row_statuses

            if in_progress:
                status_score = row_statuses["in_progress"]["score"]
                scores.append(f"{flow['name']}=progress({score:.3f}/{status_score:.3f})")
            elif unaccepted:
                status_score = row_statuses["unaccepted"]["score"]
                scores.append(f"{flow['name']}=unaccepted({score:.3f}/{status_score:.3f})")
            else:
                scores.append(f"{flow['name']}={score:.3f}")

            priority = 2 if in_progress else 1 if unaccepted else 0
            if best is None or priority > best["priority"] or (
                priority == best["priority"] and score > best["score"]
            ):
                selector_state = TASK_SELECTOR_NORMAL
                detail_state = None
                if in_progress:
                    selector_state = TASK_SELECTOR_IN_PROGRESS
                    detail_state = "任务正在进程"
                elif unaccepted:
                    selector_state = TASK_SELECTOR_UNACCEPTED
                    detail_state = "任务未接取"
                best = {
                    "flow": flow,
                    "selector": selector,
                    "template_size": template_size,
                    "score": score,
                    "top_left": top_left,
                    "priority": priority,
                    "selector_state": selector_state,
                    "detail": detail_state,
                }

        if best is None and skipped_completed and len(skipped_completed) == len(selector_items):
            print(f"\n[INFO] task selector skipped completed task(s): {', '.join(skipped_completed)}")
            return None

        if best is not None and best["score"] >= float(args.threshold):
            detail = f"task={best['flow']['name']}"
            if best["detail"]:
                detail = f"{detail}, {best['detail']}"
            click_template_match(
                hwnd=hwnd,
                frame=frame,
                name=best["selector"]["name"],
                template_size=best["template_size"],
                score=best["score"],
                top_left=best["top_left"],
                detail=detail,
            )
            return {
                "flow": best["flow"],
                "selector_state": best["selector_state"],
            }

        now = time.time()
        if now - last_log >= 0.5:
            completed_text = ""
            if row_status_counts["already_completed"]:
                completed_text = f", 当前行已完成={row_status_counts['already_completed']}"
            progress_text = ""
            if row_status_counts["in_progress"]:
                progress_text = f", 当前行进程={row_status_counts['in_progress']}"
            unaccepted_text = ""
            if row_status_counts["unaccepted"]:
                unaccepted_text = f", 当前行未接取={row_status_counts['unaccepted']}"
            print(
                f"[SCAN] task selector: {', '.join(scores)}{completed_text}{progress_text}{unaccepted_text} "
                f"< {float(args.threshold):.2f}",
                end="\r",
                flush=True,
            )
            last_log = now

        time.sleep(float(max(0.05, args.poll_interval)))


def run_stage_action(hwnd, item, loaded_templates, task_templates, args, flow_name=None):
    name = item["name"]
    template_gray, template_size = loaded_templates[name]
    timeout = item["timeout"] if item["timeout"] is not None else args.stage_timeout
    optional = bool(item.get("optional"))
    action = item.get("action", "click")

    if action == "wheel":
        ok = wait_wheel_down_until_click_stage(
            hwnd=hwnd,
            name=name,
            template_gray=template_gray,
            template_size=template_size,
            threshold=args.threshold,
            timeout=timeout,
            poll_interval=args.poll_interval,
            args=args,
        )
        state = TASK_STATE_MATCHED if ok else TASK_STATE_TIMEOUT
    elif task_templates is not None and flow_name:
        state = wait_task_state_or_completed(
            hwnd=hwnd,
            name=name,
            template_gray=template_gray,
            template_size=template_size,
            task_templates=task_templates,
            threshold=args.threshold,
            timeout=timeout,
            poll_interval=args.poll_interval,
        )
    else:
        ok = wait_and_click_stage(
            hwnd=hwnd,
            name=name,
            template_gray=template_gray,
            template_size=template_size,
            threshold=args.threshold,
            timeout=timeout,
            poll_interval=args.poll_interval,
        )
        state = TASK_STATE_MATCHED if ok else TASK_STATE_TIMEOUT

    if state == TASK_STATE_COMPLETED:
        if claim_completed_department_task(hwnd, task_templates, args, f"{flow_name} 流程中识别到部门任务完成"):
            return TASK_FLOW_CLAIMED
        return TASK_FLOW_FAILED

    if state != TASK_STATE_MATCHED:
        if optional:
            print(f"[INFO] optional stage skipped: {name}")
            return TASK_FLOW_CONTINUE
        if args.continue_on_miss:
            print(f"[WARN] stage missed, continue-on-miss enabled: {name}")
            return TASK_FLOW_CONTINUE
        return TASK_FLOW_FAILED

    if name in ESC_AFTER_CLICK_STAGES:
        delay_before_esc = ESC_BEFORE_DELAY_BY_STAGE.get(name, args.after_click_delay)
        time.sleep(float(max(0.0, delay_before_esc)))
        tap_key_once(win32con.VK_ESCAPE, "ESC")
        time.sleep(float(max(0.0, args.after_esc_delay)))
        return TASK_FLOW_CONTINUE

    time.sleep(float(max(0.0, args.after_click_delay)))
    if name == "领取奖励":
        return TASK_FLOW_CLAIMED
    return TASK_FLOW_CONTINUE


def run_stage_sequence(hwnd, stages, loaded_templates, task_templates, args, flow_name=None):
    total = len(stages)
    for index, item in enumerate(stages, start=1):
        prefix = f"task {flow_name}" if flow_name else "entry"
        print(f"[INFO] {prefix} stage {index}/{total}: wait and click {item['name']}")
        result = run_stage_action(
            hwnd=hwnd,
            item=item,
            loaded_templates=loaded_templates,
            task_templates=task_templates,
            args=args,
            flow_name=flow_name,
        )
        if result != TASK_FLOW_CONTINUE:
            return result
    return TASK_FLOW_CONTINUE


def click_accept_for_selected_task(hwnd, flow_name, task_templates, args):
    if task_templates is None:
        return TASK_FLOW_CONTINUE

    accept_template, accept_size = task_templates["accept"]
    print(f"[INFO] {flow_name} 当前状态为任务未接取，等待并点击接取。")
    accept_state = wait_task_state_or_completed(
        hwnd=hwnd,
        name="接取",
        template_gray=accept_template,
        template_size=accept_size,
        task_templates=task_templates,
        threshold=args.task_threshold,
        timeout=args.task_accept_timeout,
        poll_interval=args.poll_interval,
    )
    if accept_state == TASK_STATE_COMPLETED:
        if claim_completed_department_task(hwnd, task_templates, args, f"{flow_name} 接取前识别到部门任务完成"):
            return TASK_FLOW_CLAIMED
        return TASK_FLOW_FAILED
    if accept_state != TASK_STATE_MATCHED:
        print(f"[WARN] {flow_name} 接取按钮超时未识别。")
        return TASK_FLOW_FAILED

    time.sleep(float(max(0.0, args.task_after_click_delay)))
    return TASK_FLOW_CONTINUE


def run(args):
    set_process_dpi_aware()

    task_flows = select_task_flows(args.task_name)
    loaded_templates = load_stage_templates(task_flows)
    task_templates = None if args.disable_task_state_check else load_task_state_templates(loaded_templates)

    window_info = wait_for_target_window(
        process_keyword=args.process_keyword,
        timeout=args.search_timeout,
    )
    if window_info is None:
        raise TimeoutError(
            f"Could not find target process window within {args.search_timeout}s: {args.process_keyword}"
        )

    hwnd = int(window_info["hwnd"])
    print(
        "[INFO] target window: "
        f"hwnd={hwnd}, pid={window_info.get('pid')}, process={window_info.get('process_name')}, "
        f"class={window_info.get('class_name')}, title='{window_info.get('title')}'"
    )

    entry_result = run_stage_sequence(
        hwnd=hwnd,
        stages=ENTRY_STAGES,
        loaded_templates=loaded_templates,
        task_templates=None,
        args=args,
    )
    if entry_result == TASK_FLOW_FAILED:
        return False

    completed_task_names = set()
    candidate_flows = list(task_flows)

    while True:
        selected = wait_and_click_task_selector(
            hwnd,
            candidate_flows,
            loaded_templates,
            task_templates,
            args,
        )
        if selected is None:
            return bool(args.continue_on_miss or completed_task_names)

        selected_flow = selected["flow"]
        selector_state = selected.get("selector_state", TASK_SELECTOR_NORMAL)
        if selector_state == TASK_SELECTOR_ALREADY_COMPLETED:
            if selected_flow["name"] != DEFAULT_TASK_NAME:
                print(f"[INFO] {selected_flow['name']} 当前任务已经完成，部门流程结束。")
                return True

            completed_task_names.add(selected_flow["name"])
            print(f"[INFO] {selected_flow['name']} 当前任务已经完成，转到识别其他任务。")
            candidate_flows = select_remaining_task_flows(completed_task_names)
            if not candidate_flows:
                print("[INFO] 没有剩余任务可识别，部门流程结束。")
                return True
            load_missing_stage_templates(loaded_templates, candidate_flows)
            continue

        time.sleep(float(max(0.0, args.after_click_delay)))
        if selector_state == TASK_SELECTOR_UNACCEPTED:
            state_result = click_accept_for_selected_task(hwnd, selected_flow["name"], task_templates, args)
            if state_result == TASK_FLOW_CLAIMED:
                print("[INFO] 部门任务奖励已领取，部门流程结束。")
                return True
            if state_result == TASK_FLOW_FAILED and not args.continue_on_miss:
                return False
        elif selector_state == TASK_SELECTOR_IN_PROGRESS:
            print(f"[INFO] {selected_flow['name']} 当前任务正在进程，进入改枪-提交流程。")
        else:
            state_result = handle_task_state_after_selector(
                hwnd,
                selected_flow["name"],
                task_templates,
                args,
                direct_accept=bool(selected_flow.get("direct_accept_after_selector")),
            )
            if state_result == TASK_FLOW_CLAIMED:
                print("[INFO] 部门任务奖励已领取，部门流程结束。")
                return True
            if state_result == TASK_FLOW_FAILED and not args.continue_on_miss:
                return False

        flow_steps = selected_flow.get("in_progress_steps", selected_flow["steps"])
        if selector_state != TASK_SELECTOR_IN_PROGRESS:
            flow_steps = selected_flow["steps"]
        flow_result = run_stage_sequence(
            hwnd=hwnd,
            stages=flow_steps,
            loaded_templates=loaded_templates,
            task_templates=task_templates,
            args=args,
            flow_name=selected_flow["name"],
        )
        if flow_result == TASK_FLOW_FAILED:
            return False
        if flow_result == TASK_FLOW_CLAIMED:
            print("[INFO] 部门任务奖励已领取，部门流程结束。")

        return True


def build_arg_parser():
    parser = argparse.ArgumentParser(
        description=(
            "按任务分类运行：先点击进入部门和枪匠进入任务界面，再识别指定任务入口并进入对应任务流程。"
            "默认先识别内勤1；如果内勤1已经完成，会转到识别其他任务。"
        )
    )
    parser.add_argument(
        "--process-keyword",
        default=DEFAULT_PROCESS_KEYWORD,
        help="目标游戏进程关键字。",
    )
    parser.add_argument(
        "--search-timeout",
        type=float,
        default=45.0,
        help="等待游戏窗口的秒数。",
    )
    parser.add_argument(
        "--stage-timeout",
        type=float,
        default=DEFAULT_STAGE_TIMEOUT,
        help="每一张图等待识别的秒数。",
    )
    parser.add_argument(
        "--task-selector-timeout",
        type=float,
        default=DEFAULT_TASK_SELECTOR_TIMEOUT,
        help="进入部门并点击枪匠后，等待识别任务入口的秒数。",
    )
    parser.add_argument(
        "--task-name",
        default="",
        help=f"只运行指定任务名，例如：内勤1、内勤2。默认先识别 {DEFAULT_TASK_NAME}。",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_THRESHOLD,
        help="模板匹配阈值，误点就调高，识别不到就调低。",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=DEFAULT_POLL_INTERVAL,
        help="识别轮询间隔秒数。",
    )
    parser.add_argument(
        "--after-click-delay",
        type=float,
        default=DEFAULT_AFTER_CLICK_DELAY,
        help="每次点击后等待界面切换的秒数。",
    )
    parser.add_argument(
        "--after-esc-delay",
        type=float,
        default=DEFAULT_AFTER_ESC_DELAY,
        help="需要返回上一层时按 ESC，再等待界面切换的秒数。",
    )
    parser.add_argument(
        "--mirror-slide-region-width",
        type=int,
        default=DEFAULT_MIRROR_SLIDE_REGION_WIDTH,
        help="AK74镜子前滚轮区域宽度，客户区左侧起算。",
    )
    parser.add_argument(
        "--mirror-slide-region-height",
        type=int,
        default=DEFAULT_MIRROR_SLIDE_REGION_HEIGHT,
        help="AK74镜子前滚轮区域高度，客户区顶部起算。",
    )
    parser.add_argument(
        "--mirror-wheel-interval",
        type=float,
        default=DEFAULT_MIRROR_WHEEL_INTERVAL,
        help="滚轮查找类步骤持续向下滚动的间隔秒数。",
    )
    parser.add_argument(
        "--task-threshold",
        type=float,
        default=DEFAULT_TASK_THRESHOLD,
        help="任务未接取/接取/部门任务完成/已完成/正在进程模板匹配阈值。",
    )
    parser.add_argument(
        "--task-unaccepted-timeout",
        type=float,
        default=DEFAULT_TASK_UNACCEPTED_TIMEOUT,
        help="点击任务入口后等待任务未接取出现的秒数。",
    )
    parser.add_argument(
        "--task-accept-timeout",
        type=float,
        default=DEFAULT_TASK_ACCEPT_TIMEOUT,
        help="识别到任务未接取后，等待接取按钮的秒数。",
    )
    parser.add_argument(
        "--task-reward-timeout",
        type=float,
        default=DEFAULT_TASK_REWARD_TIMEOUT,
        help="识别到部门任务完成后，等待领取奖励按钮的秒数。",
    )
    parser.add_argument(
        "--task-after-click-delay",
        type=float,
        default=DEFAULT_TASK_AFTER_CLICK_DELAY,
        help="点击任务未接取后，等待接取按钮出现的秒数。",
    )
    parser.add_argument(
        "--disable-task-state-check",
        "--disable-task-after-gunsmith",
        dest="disable_task_state_check",
        action="store_true",
        help="禁用任务入口点击后的任务未接取/接取/完成检测。",
    )
    parser.add_argument(
        "--continue-on-miss",
        action="store_true",
        help="某一步超时后继续尝试下一步。默认超时即停止。",
    )
    return parser


def main():
    set_process_dpi_aware()
    try:
        ok = run(build_arg_parser().parse_args())
        if not ok:
            raise SystemExit(1)
        print("[INFO] bumen sequence completed.")
    except KeyboardInterrupt:
        print("\n[INFO] interrupted by user.")


if __name__ == "__main__":
    main()
