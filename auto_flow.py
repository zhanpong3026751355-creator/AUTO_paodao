import argparse
import os
import subprocess
import sys
import time

import cv2
import numpy as np
import psutil
import win32gui
import win32process
from PIL import ImageGrab


PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
AUTO_PICK_SCRIPT = os.path.join(PROJECT_DIR, "auto_pick.py")
AUTO_RUN_SCRIPT = os.path.join(PROJECT_DIR, "auto_run.py")
AUTO_EXIT_SCRIPT = os.path.join(PROJECT_DIR, "auto_exit.py")

BATTLE_HUD_TEMPLATE = os.path.join(PROJECT_DIR, "png/ui_battle_hud.png")
PLAY_MODE_TEMPLATE = os.path.join(PROJECT_DIR, "png/ui_play_mode.png")
EXTRACT_SUCCESS_TEMPLATE = os.path.join(PROJECT_DIR, "png/ui_extract_success.png")
FAILED_TEMPLATE = os.path.join(PROJECT_DIR, "png/failed.png")
PLAY_MODE_SIGNAL_FILE = os.path.join(PROJECT_DIR, ".auto_flow_play_mode_seen.flag")

DEFAULT_PLAY_MODE_THRESHOLD = 0.72
DEFAULT_PLAY_MODE_CONFIRM_FRAMES = 1
DEFAULT_BATTLE_HUD_THRESHOLD = 0.70
DEFAULT_BATTLE_HUD_CONFIRM_FRAMES = 6
DEFAULT_BATTLE_HUD_REGION_SIZE = (300, 100)
DEFAULT_EXTRACT_THRESHOLD = 0.80
DEFAULT_FAILED_THRESHOLD = 0.40
DEFAULT_POLL_INTERVAL = 0.25
DEFAULT_CONFIRM_FRAMES = 3
DEFAULT_STAGE1_TIMEOUT = 300.0   
DEFAULT_STAGE2_TIMEOUT = 1800.0
DEFAULT_POST_ROUND_SLEEP = 2.0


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
            if win32gui.GetWindow(hwnd, 4):  # GW_OWNER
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


def wait_for_target_window(process_keyword, timeout=3.0, interval=0.25):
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


def _crop_bottom_left_region(frame_bgr, region_size, template_gray=None):
    if frame_bgr is None or region_size is None:
        return frame_bgr

    frame_h, frame_w = frame_bgr.shape[:2]
    region_w, region_h = int(region_size[0]), int(region_size[1])
    if template_gray is not None:
        tpl_h, tpl_w = template_gray.shape[:2]
        region_w = max(region_w, int(tpl_w))
        region_h = max(region_h, int(tpl_h))

    region_w = int(np.clip(region_w, 1, frame_w))
    region_h = int(np.clip(region_h, 1, frame_h))
    x0 = 0
    y0 = max(0, frame_h - region_h)
    return frame_bgr[y0:frame_h, x0:x0 + region_w]


def _require_file(path):
    if not os.path.exists(path):
        raise FileNotFoundError(f"Required file missing: {path}")
    return path


def _load_template_gray(path):
    _require_file(path)
    img = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise FileNotFoundError(f"Template read failed: {path}")
    return img


def _script_to_frozen_arg(script_path):
    name = os.path.basename(str(script_path or "")).lower()
    mapping = {
        "auto_pick.py": "--auto-pick",
        "auto_run.py": "--auto-run",
        "auto_exit.py": "--auto-exit",
        "auto_flow.py": "--auto-flow",
        "steam_login.py": "--steam-login",
        "bumen.py": "--bumen",
    }
    return mapping.get(name)


def _spawn_python(script_path, extra_args=None):
    extra_args = list(extra_args or [])

    if getattr(sys, "frozen", False):
        arg = _script_to_frozen_arg(script_path)
        if not arg:
            raise RuntimeError(f"frozen mode unknown script: {script_path}")
        cmd = [sys.executable, arg]
        cmd.extend(extra_args)
        print(f"[FLOW] spawn bundled module: {' '.join(cmd)}")
        return subprocess.Popen(
            cmd,
            cwd=os.path.dirname(os.path.abspath(sys.executable)),
        )

    _require_file(script_path)
    cmd = [sys.executable, script_path]
    cmd.extend(extra_args)
    return subprocess.Popen(cmd, cwd=PROJECT_DIR)


def _clear_play_mode_signal():
    try:
        if os.path.exists(PLAY_MODE_SIGNAL_FILE):
            os.remove(PLAY_MODE_SIGNAL_FILE)
    except OSError:
        pass


def _play_mode_signal_seen():
    return os.path.exists(PLAY_MODE_SIGNAL_FILE)


def _stop_process(proc, name):
    if proc is None:
        return
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=5.0)
        print(f"[FLOW] {name} stopped (terminate).")
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=3.0)
            print(f"[FLOW] {name} stopped (kill).")
        except Exception:
            pass


def _try_capture_match(
    template_gray,
    threshold,
    hwnd_cache,
    process_keyword,
    region_size=None,
):
    hwnd = hwnd_cache.get("hwnd")
    if hwnd is None or (not win32gui.IsWindow(int(hwnd))):
        info = wait_for_target_window(
            process_keyword=process_keyword,
            timeout=3.0,
        )
        if info is None:
            hwnd_cache["hwnd"] = None
            return False, None
        hwnd = int(info["hwnd"])
        hwnd_cache["hwnd"] = hwnd

    try:
        frame = capture_window_client_bgr(int(hwnd))
    except Exception:
        hwnd_cache["hwnd"] = None
        return False, None

    if region_size is not None:
        frame = _crop_bottom_left_region(frame, region_size, template_gray=template_gray)

    score, _ = match_template(frame, template_gray)
    return bool(score >= float(threshold)), float(score)


def _wait_template_with_process(
    proc,
    template_gray,
    threshold,
    poll_interval,
    confirm_frames,
    timeout,
    process_keyword,
    stage_name,
):
    start = time.time()
    last_log_ts = 0.0
    confirm = 0
    hwnd_cache = {"hwnd": None}

    while True:
        if proc is not None and proc.poll() is not None:
            return False, "process_exited"

        if timeout is not None and timeout > 0 and (time.time() - start) > float(timeout):
            return False, "timeout"

        hit, score = _try_capture_match(
            template_gray=template_gray,
            threshold=threshold,
            hwnd_cache=hwnd_cache,
            process_keyword=process_keyword,
        )
        if hit:
            confirm += 1
            if confirm >= int(max(1, confirm_frames)):
                return True, "matched"
        else:
            confirm = 0

        now = time.time()
        if (now - last_log_ts) >= 1.0:
            score_text = "None" if score is None else f"{score:.3f}"
            print(
                f"[{stage_name}] score={score_text}, "
                f"need>={float(threshold):.2f}, confirm={confirm}/{int(max(1, confirm_frames))}"
            )
            last_log_ts = now

        time.sleep(float(max(0.05, poll_interval)))


def run_stage1_auto_pick_until_battle_hud(args, battle_template, play_mode_template):
    print("[FLOW] Stage1 start: launch auto_pick.py")
    _clear_play_mode_signal()
    pick_proc = _spawn_python(AUTO_PICK_SCRIPT)
    start = time.time()
    last_log_ts = 0.0
    play_mode_seen = False
    play_confirm = 0
    hud_confirm = 0
    hwnd_cache = {"hwnd": None}
    play_confirm_needed = int(max(1, args.play_mode_confirm_frames))
    hud_confirm_needed = int(max(1, args.battle_hud_confirm_frames))
    try:
        while True:
            rc = pick_proc.poll()
            if rc is not None:
                if rc == 0:
                    return True, "auto_pick_exit_0", pick_proc
                return False, f"auto_pick_exit_rc={rc}", pick_proc

            if args.stage1_timeout > 0 and (time.time() - start) > float(args.stage1_timeout):
                if play_mode_seen:
                    return False, "stage1_timeout_wait_pick_exit_or_battle_hud", pick_proc
                return False, "stage1_timeout_wait_pick_exit_or_play_mode", pick_proc

            if not play_mode_seen:
                if _play_mode_signal_seen():
                    play_mode_seen = True
                    play_confirm = play_confirm_needed
                    print("[FLOW] Stage1 gate: ui_play_mode.png already recognized, start HUD detection.")
                    last_log_ts = 0.0
                    time.sleep(float(max(0.05, args.poll_interval)))
                    continue

                hit, score = _try_capture_match(
                    template_gray=play_mode_template,
                    threshold=args.play_mode_threshold,
                    hwnd_cache=hwnd_cache,
                    process_keyword=args.process_keyword,
                )
                if hit:
                    play_confirm += 1
                    if play_confirm >= play_confirm_needed:
                        play_mode_seen = True
                        print("[FLOW] Stage1 gate: ui_play_mode.png matched, start HUD detection.")
                        last_log_ts = 0.0
                        time.sleep(float(max(0.05, args.poll_interval)))
                        continue
                else:
                    play_confirm = 0

                now = time.time()
                if (now - last_log_ts) >= 1.0:
                    elapsed = now - start
                    score_text = "None" if score is None else f"{score:.3f}"
                    print(
                        f"[Stage1-PlayMode] score={score_text}, "
                        f"need>={float(args.play_mode_threshold):.2f}, "
                        f"confirm={play_confirm}/{play_confirm_needed}, "
                        f"elapsed={elapsed:.1f}s"
                    )
                    last_log_ts = now

                time.sleep(float(max(0.05, args.poll_interval)))
                continue

            hit, score = _try_capture_match(
                template_gray=battle_template,
                threshold=args.battle_hud_threshold,
                hwnd_cache=hwnd_cache,
                process_keyword=args.process_keyword,
                region_size=DEFAULT_BATTLE_HUD_REGION_SIZE,
            )
            if hit:
                hud_confirm += 1
                if hud_confirm >= hud_confirm_needed:
                    return True, "battle_hud_matched_by_auto_flow", pick_proc
            else:
                hud_confirm = 0

            now = time.time()
            if (now - last_log_ts) >= 1.0:
                elapsed = now - start
                score_text = "None" if score is None else f"{score:.3f}"
                print(
                    f"[Stage1-HUD] score={score_text}, "
                    f"need>={float(args.battle_hud_threshold):.2f}, "
                    f"confirm={hud_confirm}/{hud_confirm_needed}, "
                    f"elapsed={elapsed:.1f}s"
                )
                last_log_ts = now

            time.sleep(float(max(0.05, args.poll_interval)))
    finally:
        _stop_process(pick_proc, "auto_pick.py")


def run_stage2_auto_run_and_auto_exit(args, extract_template, failed_template):
    print("[FLOW] Stage2 start: launch auto_run.py")
    run_proc = _spawn_python(AUTO_RUN_SCRIPT)
    exit_proc = None
    stage_ok = False
    reason = "unknown"

    start = time.time()
    last_log_ts = 0.0
    extract_confirm = 0
    failed_confirm = 0
    extract_triggered = False
    hwnd_cache = {"hwnd": None}
    exit_trigger_time = None
    trigger_name = None

    try:
        while True:
            if run_proc.poll() is not None and not extract_triggered:
                reason = "auto_run_exited_before_extract_or_failed"
                break

            if args.stage2_timeout > 0 and (time.time() - start) > float(args.stage2_timeout):
                reason = "stage2_timeout"
                break

            if not extract_triggered:
                hit, score = _try_capture_match(
                    template_gray=extract_template,
                    threshold=args.extract_threshold,
                    hwnd_cache=hwnd_cache,
                    process_keyword=args.process_keyword,
                )
                if hit:
                    extract_confirm += 1
                else:
                    extract_confirm = 0

                failed_hit, failed_score = _try_capture_match(
                    template_gray=failed_template,
                    threshold=args.failed_threshold,
                    hwnd_cache=hwnd_cache,
                    process_keyword=args.process_keyword,
                )
                if failed_hit:
                    failed_confirm += 1
                else:
                    failed_confirm = 0

                if extract_confirm >= int(max(1, args.confirm_frames)):
                    extract_triggered = True
                    trigger_name = "extract_success"
                    exit_trigger_time = time.time()
                    print("[FLOW] Stage2 trigger: png/ui_extract_success.png matched, launch auto_exit.py")
                    exit_proc = _spawn_python(
                        AUTO_EXIT_SCRIPT,
                        [
                            "--process-keyword",
                            str(args.process_keyword),
                            "--search-timeout",
                            "45",
                            "--pre-template",
                            "png/ui_extract_success.png",
                            "--pre-threshold",
                            f"{args.extract_threshold:.3f}",
                            "--pre-delay",
                            "1.5",
                            "--pre-timeout",
                            "30",
                            "--failed-template",
                            "png/failed.png",
                            "--failed-threshold",
                            f"{args.failed_threshold:.3f}",
                            "--once",
                            "--max-clicks",
                            "1",
                            "--no-flow-handoff",
                        ],
                    )
                elif failed_confirm >= int(max(1, args.confirm_frames)):
                    extract_triggered = True
                    trigger_name = "failed"
                    exit_trigger_time = time.time()
                    print("[FLOW] Stage2 trigger: png/failed.png matched, launch auto_exit.py recovery")
                    exit_proc = _spawn_python(
                        AUTO_EXIT_SCRIPT,
                        [
                            "--process-keyword",
                            str(args.process_keyword),
                            "--search-timeout",
                            "45",
                            "--pre-template",
                            "png/failed.png",
                            "--pre-threshold",
                            f"{args.failed_threshold:.3f}",
                            "--pre-timeout",
                            "5",
                            "--zhuanyi-template",
                            "",
                            "--failed-template",
                            "png/failed.png",
                            "--failed-threshold",
                            f"{args.failed_threshold:.3f}",
                            "--failed-space-count",
                            "4",
                            "--failed-space-interval",
                            "1.5",
                            "--disable-space",
                            "--once",
                            "--max-clicks",
                            "1",
                            "--no-flow-handoff",
                        ],
                    )
                else:
                    now = time.time()
                    if (now - last_log_ts) >= 1.0:
                        score_text = "None" if score is None else f"{score:.3f}"
                        failed_score_text = "None" if failed_score is None else f"{failed_score:.3f}"
                        print(
                            f"[Stage2-Extract] score={score_text}, "
                            f"need>={float(args.extract_threshold):.2f}, "
                            f"confirm={extract_confirm}/{int(max(1, args.confirm_frames))}; "
                            f"failed={failed_score_text}, "
                            f"need>={float(args.failed_threshold):.2f}, "
                            f"confirm={failed_confirm}/{int(max(1, args.confirm_frames))}"
                        )
                        last_log_ts = now

            if extract_triggered:
                if exit_proc is not None and exit_proc.poll() is not None:
                    stage_ok = (exit_proc.returncode == 0)
                    reason = f"auto_exit_finished_rc={exit_proc.returncode}, trigger={trigger_name}"
                    break

                if (
                    exit_trigger_time is not None
                    and args.auto_exit_timeout > 0
                    and (time.time() - exit_trigger_time) > float(args.auto_exit_timeout)
                ):
                    reason = "auto_exit_timeout"
                    break

            time.sleep(float(max(0.05, args.poll_interval)))
    finally:
        _stop_process(exit_proc, "auto_exit.py")
        _stop_process(run_proc, "auto_run.py")

    return stage_ok, reason


def run_flow(args):
    _require_file(AUTO_PICK_SCRIPT)
    _require_file(AUTO_RUN_SCRIPT)
    _require_file(AUTO_EXIT_SCRIPT)
    _require_file(PLAY_MODE_TEMPLATE)
    _require_file(BATTLE_HUD_TEMPLATE)
    _require_file(FAILED_TEMPLATE)

    play_mode_template = _load_template_gray(PLAY_MODE_TEMPLATE)
    battle_template = _load_template_gray(BATTLE_HUD_TEMPLATE)
    extract_template = _load_template_gray(EXTRACT_SUCCESS_TEMPLATE)
    failed_template = _load_template_gray(FAILED_TEMPLATE)

    round_idx = 0
    while True:
        round_idx += 1
        print("\n" + "=" * 72)
        print(f"[FLOW] Round {round_idx} start")
        print("=" * 72)

        ok1, reason1, _ = run_stage1_auto_pick_until_battle_hud(
            args,
            battle_template,
            play_mode_template,
        )
        if not ok1:
            print(f"[FLOW] Round {round_idx} Stage1 failed: {reason1}")
            if args.no_loop:
                return False
            time.sleep(float(max(0.5, args.post_round_sleep)))
            continue
        print(f"[FLOW] Round {round_idx} Stage1 done: {reason1}")

        ok2, reason2 = run_stage2_auto_run_and_auto_exit(args, extract_template, failed_template)
        if not ok2:
            print(f"[FLOW] Round {round_idx} Stage2 failed: {reason2}")
            if args.no_loop:
                return False
            time.sleep(float(max(0.5, args.post_round_sleep)))
            continue

        print(f"[FLOW] Round {round_idx} completed: {reason2}")
        if args.no_loop:
            return True
        time.sleep(float(max(0.5, args.post_round_sleep)))


def build_arg_parser():
    parser = argparse.ArgumentParser(
        description=(
            "Project flow loop: "
            "1) launch auto_pick, wait ui_play_mode, then wait ui_battle_hud; "
            "2) launch auto_run.py; "
            "3) while auto_run running, on ui_extract_success/failed trigger auto_exit."
        )
    )
    parser.add_argument(
        "--process-keyword",
        default="deltaforceclient-win64-shipping",
        help="Target game process keyword.",
    )   
    parser.add_argument(
        "--play-mode-threshold",
        type=float,
        default=DEFAULT_PLAY_MODE_THRESHOLD,
        help="Stage1 ui_play_mode match threshold before starting HUD detection.",
    )
    parser.add_argument(
        "--play-mode-confirm-frames",
        type=int,
        default=DEFAULT_PLAY_MODE_CONFIRM_FRAMES,
        help="Stage1 consecutive ui_play_mode hits required before HUD detection.",
    )
    parser.add_argument(
        "--battle-hud-threshold",
        type=float,
        default=DEFAULT_BATTLE_HUD_THRESHOLD,
        help="Stage1 ui_battle_hud match threshold in bottom-left 300x100 region.",
    )
    parser.add_argument(
        "--battle-hud-confirm-frames",
        type=int,  
        default=DEFAULT_BATTLE_HUD_CONFIRM_FRAMES,
        help="Stage1 consecutive ui_battle_hud hits required before launching auto_run.py.",
    )
    parser.add_argument(
        "--extract-threshold",
        type=float,
        default=DEFAULT_EXTRACT_THRESHOLD,
        help="Stage2 ui_extract_success match threshold.",
    )
    parser.add_argument(
        "--failed-threshold",
        type=float,
        default=DEFAULT_FAILED_THRESHOLD,
        help="Stage2 failed.png match threshold.",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=DEFAULT_POLL_INTERVAL,
        help="Polling interval in seconds.",
    )
    parser.add_argument(
        "--confirm-frames",
        type=int,
        default=DEFAULT_CONFIRM_FRAMES,
        help="Consecutive hit frames required for trigger.",
    )
    parser.add_argument(
        "--stage1-timeout",
        type=float,
        default=DEFAULT_STAGE1_TIMEOUT,
        help="Stage1 timeout in seconds.",
    )
    parser.add_argument(
        "--stage2-timeout",
        type=float,
        default=DEFAULT_STAGE2_TIMEOUT,
        help="Stage2 timeout in seconds.",
    )
    parser.add_argument(
        "--auto-exit-timeout",
        type=float,
        default=180.0,
        help="Timeout after launching auto_exit.py.",
    )
    parser.add_argument(
        "--post-round-sleep",
        type=float,
        default=DEFAULT_POST_ROUND_SLEEP,
        help="Sleep seconds between rounds.",
    )
    parser.add_argument(
        "--no-loop",
        action="store_true",
        help="Run one round only.",
    )
    return parser


if __name__ == "__main__":
    try:
        ok = run_flow(build_arg_parser().parse_args())
        if ok is False:
            raise SystemExit(1)
    except KeyboardInterrupt:
        print("\n[FLOW] interrupted by user.")
