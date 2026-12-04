import ctypes
from ctypes import wintypes
import importlib.util
import os
import shutil
import stat
import subprocess
import sys
import time

import psutil
import pyautogui
import pygetwindow as gw
import pyperclip

try:
    import cv2
    import numpy as np
    from PIL import ImageGrab
except ImportError as exc:
    raise RuntimeError(
        "缺少cv2相关依赖，请先安装: python -m pip install opencv-python numpy pillow"
    ) from exc

from auto_paodao.vision.image_io import imread, imwrite

# Comment rewritten in English for encoding safety.
# Comment rewritten in English for encoding safety.
from auto_paodao import paths

APP_DIR = paths.PROJECT_ROOT
RESOURCE_DIR = paths.RESOURCE_ROOT
BASE_DIR = paths.PROJECT_ROOT
PROGRAM_DIR = r"E:\\steam"
EXE_NAME = "steam.exe"
ACCOUNTS_TXT_FILE = paths.ACCOUNTS_FILE

WINDOW_TITLES = ["Steam 登录", "Steam Login", "登录", "Steam"]
LOGIN_TITLE_KEYWORDS = ["登录", "login", "sign in"]

PNG_DIR = paths.TEMPLATES_DIR
# Comment rewritten in English for encoding safety.
LOGIN_BUTTON_IMG = os.path.join(PNG_DIR, "login_button.png")
POPUP_CLOSE_X_IMG = os.path.join(PNG_DIR, "popup_close_x.png")
STEAM_STATE_HOME_IMG = os.path.join(PNG_DIR, "steam_state_home.png")
STEAM_STATE_LOGIN_IMG = os.path.join(PNG_DIR, "steam_state_login.png")
JIESHOU_IMG = os.path.join(PNG_DIR, "accept_dialog.png")
QDQ_START_IMG = os.path.join(PNG_DIR, "launcher_start.png")
QDQ_TY_IMG = os.path.join(PNG_DIR, "launcher_agree.png")
GAME_RUN_URI = "steam://rungameid/2507950"

DELIMITER = "|"  # Comment rewritten in English for encoding safety.
AUTO_LOGIN_INDEX = 0  # Comment rewritten in English for encoding safety.

CONFIDENCE = 0.65
GAME_UI_CONFIDENCE = 0.72
TOTAL_TIMEOUT = 30
GAME_UI_WAIT_TIMEOUT = 60
POST_LOGIN_WAIT_SECONDS = 10
OPERATION_DELAY = 0.5
INPUT_FIELD_DELAY = 0.6
INPUT_PASTE_DELAY = 0.8
STATE_DETECT_CONFIDENCE = 0.72
STATE_DETECT_TIMEOUT = 20
JIESHOU_CONFIDENCE = 0.72
JIESHOU_WAIT_TIMEOUT = 90
QDQ_START_CONFIDENCE = 0.72
QDQ_START_WAIT_TIMEOUT = 90
QDQ_TY_CONFIDENCE = 0.72
QDQ_TY_WAIT_TIMEOUT = 90
DF_LAUNCHER_WAIT_TIMEOUT = 120
DF_LAUNCHER_PROCESS_NAME = "df_launcher.exe"
GAME_WINDOW_WAIT_TIMEOUT = 300
GAME_PROCESS_KEYWORD = "DeltaForceClient-Win64-Shipping.exe"
AUTO_FLOW_MODULE = "auto_paodao.flows.auto_flow"
DEBUG_MODE = False

# Comment rewritten in English for encoding safety.
USE_STEAM_LOGIN_ARGS = True

# Comment rewritten in English for encoding safety.
pyautogui.FAILSAFE = True
pyautogui.PAUSE = OPERATION_DELAY

TEMPLATE_CACHE = {}
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin()
    except Exception:
        return False


def read_accounts_from_txt(txt_path):
    """Read account/password pairs from txt. Format: account|password."""
    accounts = []
    with open(txt_path, "r", encoding="utf-8") as f:
        for line_num, raw in enumerate(f.readlines(), 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue

            parts = [part.strip() for part in line.split(DELIMITER) if part.strip()]
            if len(parts) != 2:
                print(f"⚠ 第 {line_num} 行格式错误，已跳过")
                continue

            username = parts[0].strip()
            password = parts[1].strip()
            if not username or not password:
                print(f"⚠ 第 {line_num} 行账号或密码为空，已跳过")
                continue

            accounts.append((username, password))

    if not accounts:
        raise RuntimeError("未找到有效账号，请检查 accounts.txt")

    print(f"\n✅ 成功读取 {len(accounts)} 个账号")
    for i, (username, _) in enumerate(accounts, 1):
        print(f"   {i}. {username[:5]}***")

    return accounts


def select_account(accounts):
    """Select one account."""
    if 0 < AUTO_LOGIN_INDEX <= len(accounts):
        print(f"\n🔄 自动登录第 {AUTO_LOGIN_INDEX} 个账号")
        return accounts[AUTO_LOGIN_INDEX - 1]

    while True:
        try:
            choice = int(input(f"\n请选择要登录的账号 (1-{len(accounts)}): ").strip())
            idx = choice - 1
            if 0 <= idx < len(accounts):
                return accounts[idx]
            print(f"❌ 请输入 1 到 {len(accounts)} 之间的数字")
        except ValueError:
            print("❌ 请输入有效数字")


def get_all_windows_info():
    if not DEBUG_MODE:
        return

    print("\n" + "=" * 60)
    print("当前所有可见窗口:")
    print("=" * 60)
    for window in gw.getAllWindows():
        if window.title.strip() and window.visible:
            print(f"标题: {window.title:<40} | 大小: {window.width}x{window.height}")
    print("=" * 60 + "\n")


def wait_for_valid_window(title_keywords, timeout=TOTAL_TIMEOUT):
    start_time = time.time()
    while time.time() - start_time < timeout:
        get_all_windows_info()

        for keyword in title_keywords:
            try:
                windows = gw.getWindowsWithTitle(keyword)
            except Exception:
                continue

            valid_windows = [
                w
                for w in windows
                if w.visible and w.width > 200 and w.height > 200 and not w.isMinimized
            ]
            if not valid_windows:
                continue

            window = valid_windows[0]
            try:
                window.activate()
                time.sleep(0.3)
                window.activate()
            except Exception:
                pass
            return window

        time.sleep(1)

    raise TimeoutError(f"在 {timeout} 秒内未找到有效窗口: {title_keywords}")


def _collect_processes_by_name(names):
    wanted = {name.lower() for name in names}
    procs = []
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if name in wanted:
                procs.append(psutil.Process(proc.info["pid"]))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return procs


def kill_process_tree(root_proc):
    all_nodes = {}
    try:
        for child in root_proc.children(recursive=True):
            all_nodes[child.pid] = child
        all_nodes[root_proc.pid] = root_proc
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return

    nodes = list(all_nodes.values())
    for p in nodes:
        try:
            p.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    _, alive = psutil.wait_procs(nodes, timeout=2)
    for p in alive:
        try:
            p.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    psutil.wait_procs(alive, timeout=2)


def kill_steam_process_family():
    """Terminate the Steam-related process tree."""
    process_names = {
        "steam.exe",
        "steamwebhelper.exe",
        "steamservice.exe",
        "steamerrorreporter.exe",
        "steamerrorreporter64.exe",
    }

    roots = _collect_processes_by_name(process_names)
    for proc in roots:
        kill_process_tree(proc)


def _run_hidden_cmd(command):
    subprocess.run(
        ["cmd", "/c", command],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
        creationflags=CREATE_NO_WINDOW,
    )


def _on_rm_error(func, path, _exc):
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def _delete_file_silent(path):
    if not os.path.exists(path):
        return True

    quoted = path.replace('"', '""')
    _run_hidden_cmd(f'attrib -r -h -s "{quoted}" >nul 2>&1 & del /f /q "{quoted}" >nul 2>&1')

    if os.path.exists(path):
        try:
            os.chmod(path, stat.S_IWRITE)
            os.remove(path)
        except OSError:
            pass

    return not os.path.exists(path)


def _delete_dir_silent(path):
    if not os.path.exists(path):
        return True

    quoted = path.replace('"', '""')
    _run_hidden_cmd(
        f'attrib -r -h -s "{quoted}\\*" /s /d >nul 2>&1 & rd /s /q "{quoted}" >nul 2>&1'
    )

    if os.path.isdir(path):
        try:
            shutil.rmtree(path, onerror=_on_rm_error)
        except OSError:
            pass

    return not os.path.exists(path)


def reset_steam_login_state(steam_dir):
    """Force-reset Steam login state:
    1) Terminate Steam-related processes
    2) Silently remove config/userdata and key login files
    3) Retry in multiple rounds to maximize cleanup success"""
    config_dir = os.path.join(steam_dir, "config")
    userdata_dir = os.path.join(steam_dir, "userdata")
    target_files = [
        os.path.join(config_dir, "loginusers.vdf"),
        os.path.join(config_dir, "config.vdf"),
    ]

    for _ in range(6):
        kill_steam_process_family()

        pending = False
        for file_path in target_files:
            if not _delete_file_silent(file_path):
                pending = True

        if not _delete_dir_silent(userdata_dir):
            pending = True
        if not _delete_dir_silent(config_dir):
            pending = True

        if not pending:
            return
        time.sleep(0.35)


def start_steam(exe_path, username, password):
    if not is_admin():
        print("⚠ 脚本未以管理员权限运行，可能影响进程清理/文件删除")

    if USE_STEAM_LOGIN_ARGS:
        # Comment rewritten in English for encoding safety.
        subprocess.Popen([exe_path, "-login", username, password], shell=False)
    else:
        subprocess.Popen(exe_path, shell=True)

    time.sleep(2)


def _capture_screen_bgr(region=None):
    if region is not None:
        left, top, width, height = map(int, region)
        if width <= 0 or height <= 0:
            raise ValueError(f"无效截图区域: {region}")
        bbox = (left, top, left + width, top + height)
        origin_x, origin_y = left, top
    else:
        bbox = None
        origin_x, origin_y = 0, 0

    try:
        img = ImageGrab.grab(bbox=bbox, all_screens=True)
    except TypeError:
        img = ImageGrab.grab(bbox=bbox)

    frame_bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
    return frame_bgr, origin_x, origin_y


def _load_template(template_path):
    abs_path = os.path.abspath(template_path)
    if abs_path in TEMPLATE_CACHE:
        return TEMPLATE_CACHE[abs_path]

    # Comment rewritten in English for encoding safety.
    template = imread(abs_path, cv2.IMREAD_GRAYSCALE)
    if template is None:
        raise FileNotFoundError(f"模板图读取失败: {abs_path}")

    TEMPLATE_CACHE[abs_path] = template
    return template


def find_template_cv2(template_path, region=None, confidence=0.7):
    template = _load_template(template_path)
    frame_bgr, origin_x, origin_y = _capture_screen_bgr(region=region)
    frame = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)

    frame_h, frame_w = frame.shape[:2]
    tpl_h, tpl_w = template.shape[:2]
    if frame_w < tpl_w or frame_h < tpl_h:
        return None

    result = cv2.matchTemplate(frame, template, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(result)
    if max_val < confidence:
        return None

    center = (origin_x + max_loc[0] + tpl_w // 2, origin_y + max_loc[1] + tpl_h // 2)
    return {"center": center, "score": float(max_val)}


def wait_and_click_image(
    img_path,
    description,
    region=None,
    timeout=GAME_UI_WAIT_TIMEOUT,
    confidence=GAME_UI_CONFIDENCE,
    clicks=1,
    required=True,
    after_click=None,
):
    start_time = time.time()
    attempt = 0

    while time.time() - start_time < timeout:
        attempt += 1
        try:
            match = find_template_cv2(img_path, region=region, confidence=confidence)
            if match:
                pyautogui.click(match["center"], clicks=clicks, interval=0.1)
                print(
                    f"✅ 已点击 {description}，位置: {match['center']}，匹配度: {match['score']:.3f}，尝试: {attempt}"
                )
                if after_click is not None:
                    after_click(match)
                return True
        except FileNotFoundError:
            if required:
                raise
            return False
        except Exception:
            pass

        time.sleep(0.8)

    if required:
        raise TimeoutError(f"超时未找到: {description}")
    return False


def is_login_window_title(title):
    t = (title or "").lower()
    return any(k in t for k in LOGIN_TITLE_KEYWORDS)


def detect_steam_state_by_images(steam_window, timeout=STATE_DETECT_TIMEOUT):
    """Detect current Steam state by template images:
    - home: image1 (logged-in home UI)
    - login: image2 (credential input UI)
    - unknown: no match"""
    has_home_template = os.path.exists(STEAM_STATE_HOME_IMG)
    has_login_template = os.path.exists(STEAM_STATE_LOGIN_IMG)

    if not has_home_template and not has_login_template:
        return "unknown", steam_window

    start_time = time.time()
    latest_window = steam_window

    while time.time() - start_time < timeout:
        try:
            latest_window = wait_for_valid_window(["Steam"], timeout=8)
        except Exception:
            pass

        region = (
            latest_window.left,
            latest_window.top,
            latest_window.width,
            latest_window.height,
        )

        home_match = None
        login_match = None

        if has_home_template:
            try:
                home_match = find_template_cv2(
                    STEAM_STATE_HOME_IMG,
                    region=region,
                    confidence=STATE_DETECT_CONFIDENCE,
                )
            except Exception:
                home_match = None

        if has_login_template:
            try:
                login_match = find_template_cv2(
                    STEAM_STATE_LOGIN_IMG,
                    region=region,
                    confidence=STATE_DETECT_CONFIDENCE,
                )
            except Exception:
                login_match = None

        if home_match and login_match:
            if home_match["score"] >= login_match["score"]:
                return "home", latest_window
            return "login", latest_window
        if home_match:
            return "home", latest_window
        if login_match:
            return "login", latest_window

        time.sleep(0.8)

    return "unknown", latest_window


def input_account_password(username, password):
    print("正在输入账号密码...")

    time.sleep(INPUT_FIELD_DELAY)
    pyautogui.hotkey("ctrl", "a")
    pyautogui.press("backspace")
    time.sleep(INPUT_FIELD_DELAY)
    pyperclip.copy(username)
    pyautogui.hotkey("ctrl", "v")
    time.sleep(INPUT_PASTE_DELAY)

    pyautogui.press("tab")
    time.sleep(INPUT_FIELD_DELAY)
    pyautogui.hotkey("ctrl", "a")
    pyautogui.press("backspace")
    time.sleep(INPUT_FIELD_DELAY)
    pyperclip.copy(password)
    pyautogui.hotkey("ctrl", "v")
    time.sleep(INPUT_PASTE_DELAY)


def click_login_button():
    print("尝试点击登录按钮...")
    active = gw.getActiveWindow()
    search_region = None
    if active:
        search_region = (active.left, active.top, active.width, active.height)

    clicked = wait_and_click_image(
        LOGIN_BUTTON_IMG,
        "登录按钮",
        region=search_region,
        timeout=6,
        confidence=CONFIDENCE,
        required=False,
    )
    if not clicked:
        pyautogui.press("enter")


def get_steam_regions(window):
    left, top, width, height = window.left, window.top, window.width, window.height
    popup_region = (
        left + int(width * 0.35),
        top + int(height * 0.05),
        int(width * 0.6),
        int(height * 0.45),
    )
    return popup_region


def close_post_login_popup(steam_window):
    print("尝试关闭登录后弹窗...")
    popup_region = get_steam_regions(steam_window)

    if not os.path.exists(POPUP_CLOSE_X_IMG):
        return

    clicked = wait_and_click_image(
        POPUP_CLOSE_X_IMG,
        "弹窗右上角X",
        region=popup_region,
        timeout=10,
        confidence=GAME_UI_CONFIDENCE,
        required=False,
    )

    if not clicked:
        # Comment rewritten in English for encoding safety.
        x = steam_window.left + int(steam_window.width * 0.84)
        y = steam_window.top + int(steam_window.height * 0.16)
        pyautogui.click(x, y)

    time.sleep(1.5)


def wait_and_click_jieshou(timeout=JIESHOU_WAIT_TIMEOUT):
    """Wait for jieshou.png, move mouse to target, then left-click once."""
    if not os.path.exists(JIESHOU_IMG):
        print(f"⚠ 未找到模板图，跳过识别: {JIESHOU_IMG}")
        return False

    print("等待识别 jieshou.png ...")
    start_time = time.time()
    attempt = 0

    while time.time() - start_time < timeout:
        attempt += 1
        try:
            match = find_template_cv2(JIESHOU_IMG, confidence=JIESHOU_CONFIDENCE)
        except Exception:
            match = None

        if match:
            x, y = match["center"]
            pyautogui.moveTo(x, y, duration=0.15)
            pyautogui.click(x, y, button="left")
            print(
                f"✅ 已识别并点击 jieshou.png，位置: {(x, y)}，匹配度: {match['score']:.3f}，尝试: {attempt}"
            )
            return True

        time.sleep(0.8)

    print("⚠ 超时未识别到 jieshou.png，继续后续流程")
    return False


def _list_visible_windows_with_process():
    user32 = ctypes.windll.user32
    windows = []
    gw_owner = 4  # GW_OWNER

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def _enum_proc(hwnd, _):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True

            if user32.GetParent(hwnd):
                return True
            if user32.GetWindow(hwnd, gw_owner):
                return True

            title_len = user32.GetWindowTextLengthW(hwnd)
            if title_len <= 0:
                return True

            title_buf = ctypes.create_unicode_buffer(title_len + 1)
            user32.GetWindowTextW(hwnd, title_buf, title_len + 1)
            title = title_buf.value.strip()
            if not title:
                return True

            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return True

            width = int(rect.right - rect.left)
            height = int(rect.bottom - rect.top)
            if width <= 0 or height <= 0:
                return True

            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if int(pid.value) <= 0:
                return True

            process_name = ""
            try:
                process_name = (psutil.Process(int(pid.value)).name() or "").lower()
            except Exception:
                process_name = ""

            windows.append(
                {
                    "hwnd": int(hwnd),
                    "title": title,
                    "left": int(rect.left),
                    "top": int(rect.top),
                    "width": width,
                    "height": height,
                    "pid": int(pid.value),
                    "process_name": process_name,
                }
            )
        except Exception:
            return True

        return True

    user32.EnumWindows(_enum_proc, 0)
    return windows


def wait_for_process_window_handle(
    process_name,
    timeout=DF_LAUNCHER_WAIT_TIMEOUT,
    interval=0.8,
):
    key = (process_name or "").strip().lower()
    if not key:
        return None

    keys = [key]
    if key.endswith(".exe"):
        keys.append(key[:-4])
    else:
        keys.append(f"{key}.exe")

    user32 = ctypes.windll.user32
    start_time = time.time()
    while time.time() - start_time < timeout:
        candidates = []
        for win in _list_visible_windows_with_process():
            pname = (win.get("process_name") or "").lower()
            if pname and any(k and (k in pname) for k in keys):
                candidates.append(win)

        if candidates:
            fg_hwnd = int(user32.GetForegroundWindow())
            for win in candidates:
                if int(win["hwnd"]) == fg_hwnd:
                    return win

            candidates.sort(key=lambda w: int(w["width"]) * int(w["height"]), reverse=True)
            return candidates[0]

        time.sleep(interval)

    return None


def wait_for_df_launcher_and_click_qdq_start():
    print(f"[INFO] waiting process window: {DF_LAUNCHER_PROCESS_NAME}")
    window_info = wait_for_process_window_handle(
        DF_LAUNCHER_PROCESS_NAME,
        timeout=DF_LAUNCHER_WAIT_TIMEOUT,
    )
    if window_info is None:
        print(f"[WARN] process window not found: {DF_LAUNCHER_PROCESS_NAME}, continue")
        return True

    hwnd = int(window_info["hwnd"])
    title = window_info.get("title", "")
    pid = window_info.get("pid")
    print(f"[INFO] detected df_launcher.exe window: hwnd={hwnd}, title={title}, pid={pid}")

    if not os.path.exists(QDQ_START_IMG):
        print(f"[WARN] template missing, skip: {QDQ_START_IMG}")
        return True

    region = (
        int(window_info["left"]),
        int(window_info["top"]),
        int(window_info["width"]),
        int(window_info["height"]),
    )

    clicked_start = wait_and_click_image(
        QDQ_START_IMG,
        "qdq_start.png",
        region=region,
        timeout=QDQ_START_WAIT_TIMEOUT,
        confidence=QDQ_START_CONFIDENCE,
        required=False,
        after_click=handoff_to_auto_flow_after_qdq_start,
    )
    if not clicked_start:
        print("[WARN] qdq_start.png not detected, continue")
        return True

    print("[INFO] qdq_start.png clicked, continue to wait real game window")
    return True


def wait_for_delta_force_game_window(timeout=GAME_WINDOW_WAIT_TIMEOUT):
    print(f"[INFO] waiting game window: {GAME_PROCESS_KEYWORD}", flush=True)
    try:
        from auto_paodao.flows.auto_exit import wait_for_target_window
    except Exception as exc:
        raise RuntimeError(f"import auto_exit.wait_for_target_window failed: {exc}") from exc

    window_info = wait_for_target_window(
        process_keyword=GAME_PROCESS_KEYWORD,
        timeout=float(timeout),
    )
    if window_info is None:
        raise TimeoutError(
            f"game window not found within {float(timeout):.1f}s: {GAME_PROCESS_KEYWORD}"
        )

    hwnd = int(window_info["hwnd"])
    print(
        "[INFO] detected game window: "
        f"hwnd={hwnd}, pid={window_info.get('pid')}, "
        f"process={window_info.get('process_name')}, title={window_info.get('title')}",
        flush=True,
    )
    return window_info


def switch_to_auto_flow():
    """Switch from steam_login stage to auto_flow.

    In PyInstaller onefile/onedir mode there is no external auto_flow.py next to
    the exe. The correct handoff is to restart the same exe with --auto-flow;
    remote_client.py will dispatch that argument to the bundled auto_flow module.
    """
    if getattr(sys, "frozen", False):
        exe_path = os.path.abspath(sys.executable)
        print(f"[INFO] steam_login finished, switching to bundled auto_flow: {exe_path} --auto-flow", flush=True)
        os.execv(exe_path, [exe_path, "--auto-flow", "--process-keyword", GAME_PROCESS_KEYWORD])
        return

    if importlib.util.find_spec(AUTO_FLOW_MODULE) is None:
        raise FileNotFoundError(f"auto_flow module not found: {AUTO_FLOW_MODULE}")

    print(f"[INFO] steam_login finished, switching to auto_flow module: {AUTO_FLOW_MODULE}", flush=True)
    os.chdir(paths.PROJECT_ROOT)
    os.execv(
        sys.executable,
        [sys.executable, "-m", AUTO_FLOW_MODULE, "--process-keyword", GAME_PROCESS_KEYWORD],
    )


def handoff_to_auto_flow_after_qdq_start(_match=None):
    print(
        "[INFO] launcher_start.png clicked, waiting real game window before auto_flow",
        flush=True,
    )
    try:
        wait_for_delta_force_game_window()
        switch_to_auto_flow()
    except SystemExit:
        raise
    except BaseException as exc:
        print(f"[ERROR] handoff to auto_flow.py failed: {exc}", flush=True)
        raise SystemExit(1)


def launch_game_by_steam_uri():
    """After login, launch the game directly via steam://rungameid/2507950."""
    print(f"通过URI启动游戏: {GAME_RUN_URI}")
    launched = False
    try:
        os.startfile(GAME_RUN_URI)
        launched = True
    except Exception:
        # Comment rewritten in English for encoding safety.
        subprocess.run(
            ["cmd", "/c", "start", "", GAME_RUN_URI],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            creationflags=CREATE_NO_WINDOW,
        )
        launched = True

    if launched:
        wait_and_click_jieshou()


def main():
    try:
        print("=" * 60)
        print("Steam多账号自动登录（强制切换账号版）")
        print("紧急终止: 鼠标移动到屏幕左上角 (0,0)")
        print("=" * 60)

        if not os.path.exists(ACCOUNTS_TXT_FILE):
            raise FileNotFoundError(f"账号文件不存在: {ACCOUNTS_TXT_FILE}")

        accounts = read_accounts_from_txt(ACCOUNTS_TXT_FILE)
        username, password = select_account(accounts)
        print(f"\n✅ 已选择账号: {username[:5]}***")

        exe_path = os.path.join(PROGRAM_DIR, EXE_NAME)
        if not os.path.exists(exe_path):
            raise FileNotFoundError(f"EXE文件不存在: {exe_path}")

        # Comment rewritten in English for encoding safety.
        reset_steam_login_state(PROGRAM_DIR)

        start_steam(exe_path, username, password)

        steam_window = wait_for_valid_window(WINDOW_TITLES, timeout=90)
        detected_state, steam_window = detect_steam_state_by_images(steam_window)
        if detected_state == "home":
            print("✅ 检测到图1状态（已登录主界面），跳过账号密码输入")
        elif detected_state == "login":
            print("✅ 检测到图2状态（登录界面），执行账号密码输入")
            input_account_password(username, password)
            click_login_button()
            time.sleep(POST_LOGIN_WAIT_SECONDS)
            steam_window = wait_for_valid_window(["Steam"], timeout=120)
        else:
            # Comment rewritten in English for encoding safety.
            if is_login_window_title(steam_window.title):
                input_account_password(username, password)
                click_login_button()
                time.sleep(POST_LOGIN_WAIT_SECONDS)
                steam_window = wait_for_valid_window(["Steam"], timeout=120)
            else:
                time.sleep(2)

        close_post_login_popup(steam_window)
        time.sleep(1.0)
        launch_game_by_steam_uri()
        wait_for_df_launcher_and_click_qdq_start()
        wait_for_delta_force_game_window()
        switch_to_auto_flow()

        print("\n✅ 全部操作完成")

    except Exception as e:
        print(f"\n❌ 程序出错: {e}")
        print("\n排查建议:")
        print("1. 确认 accounts.txt 格式为: 账号|密码")
        print("2. 确认 Steam 路径 PROGRAM_DIR 正确")
        print("3. 确认 png 模板图完整")
        print("4. 以管理员权限运行可提高清理成功率")


if __name__ == "__main__":
    main()
