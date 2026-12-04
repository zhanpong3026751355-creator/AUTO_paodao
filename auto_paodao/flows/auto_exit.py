import argparse
import importlib.util
import os
import subprocess
import sys
import threading
import time
import traceback

import cv2
from auto_paodao.vision.image_io import imread, imwrite
import win32api
import win32con
import win32gui


from auto_paodao import paths


PROCESS_NAME_KEYWORD = "DeltaForceClient-Win64-Shipping.exe"
PRE_STAGE_TEMPLATE = paths.template_path("ui_extract_success.png")
ZHUANYI_TEMPLATE = paths.template_path("transfer.png")
DEFAULT_TEMPLATE = paths.template_path("exit.png")
FAILED_TEMPLATE = paths.template_path("failed.png")
PROJECT_DIR = paths.PROJECT_ROOT
AUTO_FLOW_MODULE = "auto_paodao.flows.auto_flow"
FLOW_HANDOFF_DELAY_SEC = 1.0

# 保留你的原阈值，避免改动识别行为；如果误点，启动参数里调到 0.65~0.80。
PRE_STAGE_THRESHOLD = 0.4
ZHUANYI_THRESHOLD = 0.4
DEFAULT_THRESHOLD = 0.4
FAILED_THRESHOLD = 0.4

DEFAULT_SEARCH_TIMEOUT = 45.0
PRE_STAGE_TIMEOUT = 120.0
ZHUANYI_TIMEOUT = 60.0
PRE_STAGE_DELAY_SEC = 1.5
FAILED_SPACE_COUNT = 4
FAILED_SPACE_INTERVAL_SEC = 1.5
DEFAULT_POLL_INTERVAL = 0.20
CLICK_COOLDOWN_SEC = 0.60
SPACE_TAP_SEC = 0.05
SPACE_TAP_INTERVAL_SEC = 0.10
GLOBAL_SPACE_INTERVAL_SEC = 1.0


GAME_WINDOW_CLASS_EXACT = None
project_capture_window_region_bgr = None
project_wait_for_game_window = None


def _load_project_hooks():
    """延迟导入 auto_run，方便把导入失败也打印出来。"""
    global GAME_WINDOW_CLASS_EXACT
    global project_capture_window_region_bgr
    global project_wait_for_game_window

    if project_capture_window_region_bgr is not None and project_wait_for_game_window is not None:
        return

    try:
        from auto_paodao.flows.auto_run import (  # type: ignore
            GAME_WINDOW_CLASS_EXACT as _GAME_WINDOW_CLASS_EXACT,
            capture_window_region_bgr as _capture_window_region_bgr,
            wait_for_game_window as _wait_for_game_window,
        )
    except BaseException as exc:
        raise RuntimeError(
            "导入 auto_run 失败。请确认 auto_exit_fixed.py 和 auto_run.py 在同一目录，"
            "并且 auto_run.py 的底部运行入口有 if __name__ == '__main__' 保护，"
            "不要在被 import 时直接启动主流程。"
        ) from exc

    GAME_WINDOW_CLASS_EXACT = _GAME_WINDOW_CLASS_EXACT
    project_capture_window_region_bgr = _capture_window_region_bgr
    project_wait_for_game_window = _wait_for_game_window


def _build_process_keywords(process_keyword):
    key = str(process_keyword).strip().lower()
    if not key:
        return [PROCESS_NAME_KEYWORD.lower(), PROCESS_NAME_KEYWORD.lower().replace(".exe", "")]
    if key.endswith(".exe"):
        return [key, key[:-4]]
    return [key, f"{key}.exe"]


def handoff_to_auto_flow(args):
    if getattr(sys, "frozen", False):
        cmd = [
            sys.executable,
            "--auto-flow",
            "--process-keyword",
            str(args.process_keyword),
        ]
        print(f"[INFO] handoff to bundled auto_flow: {' '.join(cmd)}")
        subprocess.Popen(cmd, cwd=os.path.dirname(os.path.abspath(sys.executable)))
        return True

    if importlib.util.find_spec(AUTO_FLOW_MODULE) is None:
        print(f"[WARN] auto_flow module not found, skip handoff: {AUTO_FLOW_MODULE}")
        return False

    cmd = [
        sys.executable,
        "-m",
        AUTO_FLOW_MODULE,
        "--process-keyword",
        str(args.process_keyword),
    ]
    print(f"[INFO] handoff to auto_flow: {' '.join(cmd)}")
    subprocess.Popen(cmd, cwd=PROJECT_DIR)
    return True


def wait_for_target_window(process_keyword=PROCESS_NAME_KEYWORD, timeout=DEFAULT_SEARCH_TIMEOUT):
    _load_project_hooks()
    return project_wait_for_game_window(
        keywords=None,
        timeout=float(timeout),
        interval=0.35,
        strict_title=None,
        strict_class=GAME_WINDOW_CLASS_EXACT,
        process_name_keywords=_build_process_keywords(process_keyword),
    )


def capture_window_client_bgr(hwnd):
    _load_project_hooks()
    if not win32gui.IsWindow(hwnd):
        raise RuntimeError(f"Window handle invalid: {hwnd}")
    rect = win32gui.GetClientRect(hwnd)
    width = rect[2] - rect[0]
    height = rect[3] - rect[1]
    if width <= 0 or height <= 0:
        raise RuntimeError(f"Invalid client size: {width}x{height}")
    return project_capture_window_region_bgr(hwnd, (0, 0, width, height))


def load_template_gray(path, name, required=True):
    path = str(path).strip()
    abs_path = os.path.abspath(path)

    if not path:
        if required:
            raise FileNotFoundError(f"{name} template path is empty")
        print(f"[WARN] {name} template path is empty, skip this stage.")
        return None, None

    img = imread(path, cv2.IMREAD_GRAYSCALE)
    if img is None:
        msg = f"{name} template read failed: {abs_path}"
        if required:
            raise FileNotFoundError(msg)
        print(f"[WARN] {msg}; skip this stage.")
        return None, None

    h, w = img.shape[:2]
    std = float(img.std())
    print(f"[INFO] {name} template loaded: {path}, size={w}x{h}, gray_std={std:.2f}")
    if std < 1.0:
        print(
            f"[WARN] {name} template gray_std is very low. "
            "This template may be almost solid color and can cause false matches."
        )
    return img, (w, h)


def match_template(screen_bgr, template_gray):
    if screen_bgr is None or template_gray is None:
        return 0.0, (0, 0)

    screen_gray = cv2.cvtColor(screen_bgr, cv2.COLOR_BGR2GRAY)
    sh, sw = screen_gray.shape[:2]
    th, tw = template_gray.shape[:2]

    if tw <= 0 or th <= 0:
        return 0.0, (0, 0)

    if tw > sw or th > sh:
        print(
            f"[WARN] template larger than screen/client: "
            f"template={tw}x{th}, screen={sw}x{sh}; score forced to 0."
        )
        return 0.0, (0, 0)

    result = cv2.matchTemplate(screen_gray, template_gray, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(result)
    return float(max_val), (int(max_loc[0]), int(max_loc[1]))


def click_client_point(hwnd, x, y):
    sx, sy = win32gui.ClientToScreen(hwnd, (int(x), int(y)))
    win32api.SetCursorPos((int(sx), int(sy)))
    time.sleep(0.02)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.02)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def press_space_once():
    win32api.keybd_event(win32con.VK_SPACE, 0, 0, 0)
    time.sleep(SPACE_TAP_SEC)
    win32api.keybd_event(win32con.VK_SPACE, 0, win32con.KEYEVENTF_KEYUP, 0)


def press_space_twice(delay_before_each):
    delay = float(max(0.0, delay_before_each))
    for _ in range(2):
        time.sleep(delay)
        press_space_once()
        time.sleep(SPACE_TAP_INTERVAL_SEC)


def press_space_repeated(count, interval_sec):
    total = int(max(1, count))
    interval = float(max(0.0, interval_sec))
    for idx in range(total):
        press_space_once()
        print(f"[FAILED] SPACE pressed {idx + 1}/{total}")
        if idx < total - 1 and interval > 0.0:
            time.sleep(interval)


def stop_space_thread(space_stop_event, space_thread):
    if space_thread is not None and space_thread.is_alive():
        space_stop_event.set()
        space_thread.join(timeout=1.0)
        print("[FAILED] fixed-interval SPACE stopped before recovery sequence.")
    return None


def match_failed_template(frame, failed_template_gray, failed_threshold):
    if frame is None or failed_template_gray is None:
        return False, 0.0, (0, 0)
    score, top_left = match_template(frame, failed_template_gray)
    return bool(score >= float(failed_threshold)), float(score), top_left


def handle_failed_recovery(args, space_stop_event, space_thread):
    space_thread = stop_space_thread(space_stop_event, space_thread)
    press_space_repeated(
        count=args.failed_space_count,
        interval_sec=args.failed_space_interval,
    )
    print("[FAILED] recovery SPACE sequence done, prepare next flow loop.")
    return space_thread


def _global_space_presser_loop(stop_event, runtime_state, interval_sec):
    interval = float(max(0.2, interval_sec))
    next_press_at = time.monotonic() + interval
    while not stop_event.is_set():
        hwnd = runtime_state.get("hwnd")
        if hwnd is not None and win32gui.IsWindow(int(hwnd)) and (not win32gui.IsIconic(int(hwnd))):
            now = time.monotonic()
            if now >= next_press_at:
                press_space_once()
                next_press_at = now + interval
        else:
            next_press_at = time.monotonic() + interval

        stop_event.wait(0.05)


def wait_for_template_and_click(
    hwnd,
    template_gray,
    template_size,
    threshold,
    poll_interval,
    timeout,
    stage_name,
):
    if template_gray is None or template_size is None:
        print(f"[INFO] {stage_name} stage skipped: no template.")
        return False, hwnd

    start = time.time()
    tw, th = int(template_size[0]), int(template_size[1])
    last_log = 0.0

    while True:
        if timeout is not None and timeout > 0 and (time.time() - start) > float(timeout):
            return False, hwnd

        if not win32gui.IsWindow(hwnd):
            return False, hwnd

        try:
            frame = capture_window_client_bgr(hwnd)
        except Exception as exc:
            now = time.time()
            if now - last_log > 1.0:
                print(f"[{stage_name}] capture failed: {exc}")
                last_log = now
            time.sleep(poll_interval)
            continue

        score, top_left = match_template(frame, template_gray)
        if score >= float(threshold):
            cx = top_left[0] + tw // 2
            cy = top_left[1] + th // 2
            click_client_point(hwnd, cx, cy)
            print(
                f"[{stage_name}] click score={score:.3f}, "
                f"client=({cx},{cy}), top_left=({top_left[0]},{top_left[1]})"
            )
            return True, hwnd

        now = time.time()
        if now - last_log > 0.5:
            print(f"[{stage_name}] score={score:.3f} < {threshold:.2f}", end="\r", flush=True)
            last_log = now
        time.sleep(poll_interval)


def wait_for_template_on_window(
    hwnd,
    template_gray,
    threshold,
    poll_interval,
    timeout,
    stage_name,
):
    if template_gray is None:
        print(f"[INFO] {stage_name} stage skipped: no template.")
        return False, hwnd

    start = time.time()
    last_log = 0.0

    while True:
        if timeout is not None and timeout > 0 and (time.time() - start) > float(timeout):
            return False, hwnd

        if not win32gui.IsWindow(hwnd):
            return False, hwnd

        try:
            frame = capture_window_client_bgr(hwnd)
        except Exception as exc:
            now = time.time()
            if now - last_log > 1.0:
                print(f"[{stage_name}] capture failed: {exc}")
                last_log = now
            time.sleep(poll_interval)
            continue

        score, _ = match_template(frame, template_gray)
        if score >= float(threshold):
            print(f"[{stage_name}] matched score={score:.3f}")
            return True, hwnd

        now = time.time()
        if now - last_log > 0.5:
            print(f"[{stage_name}] score={score:.3f} < {threshold:.2f}", end="\r", flush=True)
            last_log = now
        time.sleep(poll_interval)


def wait_for_stage_template_or_failed(
    hwnd,
    template_gray,
    template_size,
    threshold,
    poll_interval,
    timeout,
    stage_name,
    click=False,
    failed_template_gray=None,
    failed_threshold=FAILED_THRESHOLD,
):
    if template_gray is None:
        print(f"[INFO] {stage_name} stage skipped: no template.")
        return "skipped", hwnd

    start = time.time()
    tw = th = 0
    if template_size is not None:
        tw, th = int(template_size[0]), int(template_size[1])
    last_log = 0.0

    while True:
        if timeout is not None and timeout > 0 and (time.time() - start) > float(timeout):
            return "timeout", hwnd

        if not win32gui.IsWindow(hwnd):
            return "window_lost", hwnd

        try:
            frame = capture_window_client_bgr(hwnd)
        except Exception as exc:
            now = time.time()
            if now - last_log > 1.0:
                print(f"[{stage_name}] capture failed: {exc}")
                last_log = now
            time.sleep(poll_interval)
            continue

        failed_hit, failed_score, failed_top_left = match_failed_template(
            frame,
            failed_template_gray,
            failed_threshold,
        )
        if failed_hit:
            print(
                f"\n[FAILED] matched during {stage_name}: "
                f"score={failed_score:.3f}, top_left=({failed_top_left[0]},{failed_top_left[1]})"
            )
            return "failed", hwnd

        score, top_left = match_template(frame, template_gray)
        if score >= float(threshold):
            if click:
                cx = top_left[0] + tw // 2
                cy = top_left[1] + th // 2
                click_client_point(hwnd, cx, cy)
                print(
                    f"[{stage_name}] click score={score:.3f}, "
                    f"client=({cx},{cy}), top_left=({top_left[0]},{top_left[1]})"
                )
            else:
                print(f"[{stage_name}] matched score={score:.3f}")
            return "matched", hwnd

        now = time.time()
        if now - last_log > 0.5:
            print(f"[{stage_name}] score={score:.3f} < {threshold:.2f}", end="\r", flush=True)
            last_log = now
        time.sleep(poll_interval)


def run(args):
    _load_project_hooks()
    click_count = 0
    failed_handled = False

    pre_template, pre_size = load_template_gray(
        args.pre_template,
        "PRE",
        required=bool(args.require_pre),
    )
    zhuanyi_template, zhuanyi_size = load_template_gray(
        args.zhuanyi_template,
        "ZHUANYI",
        required=bool(args.require_zhuanyi),
    )
    failed_template, failed_size = load_template_gray(
        args.failed_template,
        "FAILED",
        required=False,
    )
    template, template_size = load_template_gray(args.template, "MAIN", required=True)
    tw, th = template_size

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

    runtime_state = {"hwnd": int(hwnd)}
    space_stop_event = threading.Event()
    space_thread = None

    try:
        if not args.disable_space:
            space_thread = threading.Thread(
                target=_global_space_presser_loop,
                args=(space_stop_event, runtime_state, args.space_interval),
                daemon=True,
            )
            space_thread.start()
            print(f"[INFO] fixed-interval SPACE enabled: every {float(args.space_interval):.2f}s")
        else:
            print("[INFO] fixed-interval SPACE disabled by --disable-space")

        if pre_template is not None:
            print(
                "[INFO] pre-stage detect "
                f"template={args.pre_template}, threshold={args.pre_threshold:.2f}, "
                f"timeout={args.pre_timeout:.1f}s"
            )
            pre_result, hwnd = wait_for_stage_template_or_failed(
                hwnd=hwnd,
                template_gray=pre_template,
                template_size=pre_size,
                threshold=args.pre_threshold,
                poll_interval=args.poll_interval,
                timeout=args.pre_timeout,
                stage_name="PRE",
                click=False,
                failed_template_gray=failed_template,
                failed_threshold=args.failed_threshold,
            )
            if pre_result == "failed":
                failed_handled = True
                space_thread = handle_failed_recovery(args, space_stop_event, space_thread)
                return {
                    "click_count": int(click_count),
                    "failed_handled": True,
                    "handled": True,
                }
            if pre_result != "matched":
                print(
                    f"\n[WARN] pre-stage timeout/no match: {args.pre_template} "
                    f"(>{args.pre_timeout:.1f}s), continue zhuanyi/main stage."
                )
            else:
                print(f"\n[INFO] pre-stage matched: {args.pre_template}")
        else:
            print("[INFO] pre-stage skipped.")

        if zhuanyi_template is not None:
            print(
                "[INFO] zhuanyi-stage detect "
                f"template={args.zhuanyi_template}, threshold={args.zhuanyi_threshold:.2f}, "
                f"timeout={args.zhuanyi_timeout:.1f}s"
            )
            zhuanyi_result, hwnd = wait_for_stage_template_or_failed(
                hwnd=hwnd,
                template_gray=zhuanyi_template,
                template_size=zhuanyi_size,
                threshold=args.zhuanyi_threshold,
                poll_interval=args.poll_interval,
                timeout=args.zhuanyi_timeout,
                stage_name="ZHUANYI",
                click=True,
                failed_template_gray=failed_template,
                failed_threshold=args.failed_threshold,
            )
            if zhuanyi_result == "failed":
                failed_handled = True
                space_thread = handle_failed_recovery(args, space_stop_event, space_thread)
                return {
                    "click_count": int(click_count),
                    "failed_handled": True,
                    "handled": True,
                }
            if zhuanyi_result != "matched":
                print(
                    f"\n[WARN] zhuanyi-stage timeout/no match: {args.zhuanyi_template} "
                    f"(>{args.zhuanyi_timeout:.1f}s), continue exit stage."
                )
        else:
            print("[INFO] zhuanyi-stage skipped.")

        print(
            "[INFO] start detecting "
            f"template={args.template}, threshold={args.threshold:.2f}, poll={args.poll_interval:.2f}s, "
            f"mode={'continuous' if args.continuous else 'once'}, max_clicks={args.max_clicks}"
        )

        last_click_ts = 0.0
        last_scan_log = 0.0

        while True:
            if not win32gui.IsWindow(hwnd):
                print("\n[WARN] window invalid, reacquiring...")
                window_info = wait_for_target_window(
                    process_keyword=args.process_keyword,
                    timeout=args.search_timeout,
                )
                if window_info is None:
                    raise RuntimeError("Window lost and reacquire timed out.")
                hwnd = int(window_info["hwnd"])
                runtime_state["hwnd"] = int(hwnd)
                print(f"[INFO] reacquired hwnd={hwnd}")

            try:
                frame = capture_window_client_bgr(hwnd)
            except Exception as exc:
                print(f"\n[WARN] capture failed: {exc}")
                time.sleep(args.poll_interval)
                continue

            if failed_template is not None:
                failed_hit, failed_score, failed_top_left = match_failed_template(
                    frame,
                    failed_template,
                    args.failed_threshold,
                )
                if failed_hit:
                    failed_handled = True
                    print(
                        f"\n[FAILED] matched {args.failed_template}: "
                        f"score={failed_score:.3f}, top_left=({failed_top_left[0]},{failed_top_left[1]})"
                    )
                    space_thread = handle_failed_recovery(args, space_stop_event, space_thread)
                    break

            score, top_left = match_template(frame, template)
            if score >= float(args.threshold):
                cx = top_left[0] + tw // 2
                cy = top_left[1] + th // 2
                now = time.time()
                if (now - last_click_ts) >= CLICK_COOLDOWN_SEC:
                    click_client_point(hwnd, cx, cy)
                    click_count += 1
                    last_click_ts = now
                    print(
                        f"\n[CLICK] score={score:.3f}, client=({cx},{cy}), "
                        f"top_left=({top_left[0]},{top_left[1]}), count={click_count}"
                    )
                    if ((not args.continuous) or args.flow_handoff) and click_count >= args.max_clicks:
                        if args.flow_handoff:
                            print("[INFO] exit.png clicked, prepare handoff to auto_flow.")
                        else:
                            print("[INFO] --once mode reached max_clicks, exit main loop.")
                        break
            else:
                now =  time.time()
                if now - last_scan_log > 0.5:
                    print(f"[SCAN] score={score:.3f} < {args.threshold:.2f}", end="\r", flush=True)
                    last_scan_log = now

            time.sleep(args.poll_interval)

        print(f"\n[INFO] done, total clicks={click_count}")

    finally:
        space_stop_event.set()
        if space_thread is not None and space_thread.is_alive():
            space_thread.join(timeout=1.0)
        print("\n[INFO] cleanup done.")

    return {
        "click_count": int(click_count),
        "failed_handled": bool(failed_handled),
        "handled": bool(click_count > 0 or failed_handled),
    }


def build_arg_parser():
    parser = argparse.ArgumentParser(
        description="Capture Delta Force window and click exit.png when detected. Fixed version."
    )
    parser.add_argument(
        "--pre-template",
        default=PRE_STAGE_TEMPLATE,
        help="Pre-stage template path. default: assets/templates/ui_extract_success.png",
    )
    parser.add_argument(
        "--pre-threshold",
        type=float,
        default=PRE_STAGE_THRESHOLD,
        help="Pre-stage template match threshold (0-1).",
    )
    parser.add_argument(
        "--pre-timeout",
        type=float,
        default=PRE_STAGE_TIMEOUT,
        help="Pre-stage detect timeout in seconds.",
    )
    parser.add_argument(
        "--pre-delay",
        type=float,
        default=PRE_STAGE_DELAY_SEC,
        help="Deprecated (ignored): old delay before each of two Space presses.",
    )
    parser.add_argument(
        "--require-pre",
        action="store_true",
        help="Require pre-stage template. Default is optional and skipped if missing.",
    )
    parser.add_argument(
        "--zhuanyi-template",
        default=ZHUANYI_TEMPLATE,
        help="Zhuanyi-stage template path. default: assets/templates/transfer.png",
    )
    parser.add_argument(
        "--zhuanyi-threshold",
        type=float,
        default=ZHUANYI_THRESHOLD,
        help="Zhuanyi-stage template match threshold (0-1).",
    )
    parser.add_argument(
        "--zhuanyi-timeout",
        type=float,
        default=ZHUANYI_TIMEOUT,
        help="Zhuanyi-stage detect timeout in seconds.",
    )
    parser.add_argument(
        "--require-zhuanyi",
        action="store_true",
        help="Require zhuanyi-stage template. Default is optional and skipped if missing.",
    )
    parser.add_argument(
        "--template",
        default=DEFAULT_TEMPLATE,
        help="Main template image path. default: assets/templates/exit.png",
    )
    parser.add_argument(
        "--failed-template",
        default=FAILED_TEMPLATE,
        help="Failed-stage template image path. default: assets/templates/failed.png",
    )
    parser.add_argument(
        "--failed-threshold",
        type=float,
        default=FAILED_THRESHOLD,
        help="Failed-stage template match threshold (0-1).",
    )
    parser.add_argument(
        "--failed-space-count",
        type=int,
        default=FAILED_SPACE_COUNT,
        help="Space key press count after failed.png is detected.",
    )
    parser.add_argument(
        "--failed-space-interval",
        type=float,
        default=FAILED_SPACE_INTERVAL_SEC,
        help="Interval seconds between Space presses after failed.png is detected.",
    )
    parser.add_argument(
        "--process-keyword",
        default=PROCESS_NAME_KEYWORD,
        help="Target process keyword.",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_THRESHOLD,
        help="Main template match threshold (0-1).",
    )
    parser.add_argument(
        "--search-timeout",
        type=float,
        default=DEFAULT_SEARCH_TIMEOUT,
        help="Seconds to wait for game window.",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=DEFAULT_POLL_INTERVAL,
        help="Detection loop interval in seconds.",
    )
    parser.add_argument(
        "--space-interval",
        type=float,
        default=GLOBAL_SPACE_INTERVAL_SEC,
        help="Fixed interval seconds for continuous Space key press during runtime.",
    )
    parser.add_argument(
        "--disable-space",
        action="store_true",
        help="Disable fixed-interval Space key press thread.",
    )
    parser.add_argument(
        "--max-clicks",
        type=int,
        default=1,
        help="Click count before exit when using --once.",
    )

    # 修复核心：默认 continuous=True。旧参数 --continuous 仍然可用；新增 --once 才会点击后退出。
    parser.set_defaults(continuous=True)
    parser.set_defaults(continuous=True)
    parser.set_defaults(flow_handoff=True)
    parser.add_argument(
        "--handoff-flow",
        action="store_true",
        dest="flow_handoff",
        help="After clicking exit.png, start auto_flow.py. This is the default.",
    )
    parser.add_argument(
        "--no-flow-handoff",
        action="store_false",
        dest="flow_handoff",
        help="Do not start auto_flow.py after clicking exit.png.",
    )
    parser.add_argument(
        "--continuous",
        action="store_true",
        dest="continuous",
        help="Keep scanning/clicking continuously. This is the default in fixed version.",
    )
    parser.add_argument(
        "--once",
        action="store_false",
        dest="continuous",
        help="Exit after max-clicks. Use this only when you intentionally want one-shot mode.",
    )
    parser.add_argument(
        "--pause-on-error",
        action="store_true",
        help="Pause console after exception. Useful when double-clicking the .py file.",
    )
    return parser


def main():
    args = build_arg_parser().parse_args()
    try:
        result = run(args)
        if isinstance(result, dict):
            handled = bool(result.get("handled"))
        else:
            handled = bool(result > 0)
        if args.flow_handoff and handled:
            time.sleep(float(max(0.0, FLOW_HANDOFF_DELAY_SEC)))
            handoff_to_auto_flow(args)
    except KeyboardInterrupt:
        print("\n[INFO] interrupted by user.")
    except BaseException:
        print("\n[ERROR] program crashed. Full traceback:")
        traceback.print_exc()
        if args.pause_on_error:
            try:
                input("\n按 Enter 退出...")
            except Exception:
                pass
        raise SystemExit(1)


if __name__ == "__main__":
    main()
