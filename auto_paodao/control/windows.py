# -*- coding: utf-8 -*-

import ctypes
import math
import os
import time
from collections import deque

import cv2
import numpy as np
import win32api
import win32con
import win32gui
import win32process
import win32ui
from PIL import ImageGrab

try:
    from mss import mss as _mss_factory
except Exception:
    _mss_factory = None

try:
    import rvo2
except Exception:
    rvo2 = None

from auto_paodao.config import *
from auto_paodao.vision.image_processing import _angle_delta_deg, _normalize_angle_deg, _vector_to_bearing_deg, _wrap_radian

PW_CLIENTONLY = 0x00000001
PW_RENDERFULLCONTENT = 0x00000002
PRINTWINDOW_FALLBACK_WARNED = False
PRINTWINDOW_CTX = None
MSS_CTX = None

class _PrintWindowCaptureContext:
    def __init__(self, hwnd, client_w, client_h):
        self.hwnd = int(hwnd)
        self.client_w = int(client_w)
        self.client_h = int(client_h)
        self.hwnd_dc = None
        self.src_dc = None
        self.mem_dc = None
        self.bitmap = None
        self._open()

    def _open(self):
        self.hwnd_dc = win32gui.GetDC(self.hwnd)
        self.src_dc = win32ui.CreateDCFromHandle(self.hwnd_dc)
        self.mem_dc = self.src_dc.CreateCompatibleDC()
        self.bitmap = win32ui.CreateBitmap()
        self.bitmap.CreateCompatibleBitmap(self.src_dc, self.client_w, self.client_h)
        self.mem_dc.SelectObject(self.bitmap)

    def valid_for(self, hwnd, client_w, client_h):
        return (
            int(hwnd) == self.hwnd
            and int(client_w) == self.client_w
            and int(client_h) == self.client_h
        )

    def capture_bgra(self):
        flags = PW_CLIENTONLY | PW_RENDERFULLCONTENT
        ok = ctypes.windll.user32.PrintWindow(self.hwnd, self.mem_dc.GetSafeHdc(), flags)
        if ok != 1:
            return None

        bmp_info = self.bitmap.GetInfo()
        bmp_bytes = self.bitmap.GetBitmapBits(True)
        img = np.frombuffer(bmp_bytes, dtype=np.uint8)
        img = img.reshape((bmp_info["bmHeight"], bmp_info["bmWidth"], 4))
        return img

    def close(self):
        if self.bitmap:
            win32gui.DeleteObject(self.bitmap.GetHandle())
            self.bitmap = None
        if self.mem_dc:
            self.mem_dc.DeleteDC()
            self.mem_dc = None
        if self.src_dc:
            self.src_dc.DeleteDC()
            self.src_dc = None
        if self.hwnd_dc:
            win32gui.ReleaseDC(self.hwnd, self.hwnd_dc)
            self.hwnd_dc = None


def _release_printwindow_context():
    global PRINTWINDOW_CTX
    if PRINTWINDOW_CTX is not None:
        try:
            PRINTWINDOW_CTX.close()
        except Exception:
            pass
        PRINTWINDOW_CTX = None


def _release_mss_context():
    global MSS_CTX
    if MSS_CTX is not None:
        try:
            MSS_CTX.close()
        except Exception:
            pass
        MSS_CTX = None

def _get_process_exe_path(pid):
    access_flags = [
        getattr(win32con, "PROCESS_QUERY_LIMITED_INFORMATION", 0x1000),
        win32con.PROCESS_QUERY_INFORMATION | win32con.PROCESS_VM_READ,
    ]
    for access in access_flags:
        proc_handle = None
        try:
            proc_handle = win32api.OpenProcess(access, False, pid)
            return win32process.GetModuleFileNameEx(proc_handle, 0)
        except Exception:
            continue
        finally:
            if proc_handle:
                try:
                    win32api.CloseHandle(proc_handle)
                except Exception:
                    pass
    return None


def _list_visible_windows():
    windows = []

    def _enum_callback(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd).strip()
        if not title:
            return
        if win32gui.GetParent(hwnd):
            return
        if win32gui.GetWindow(hwnd, win32con.GW_OWNER):
            return
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        width = right - left
        height = bottom - top
        if width <= 0 or height <= 0:
            return

        pid = None
        process_name = ""
        exe_path = ""
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            exe_path = _get_process_exe_path(pid) or ""
            process_name = os.path.basename(exe_path).lower() if exe_path else ""
        except Exception:
            pass

        windows.append(
            {
                "hwnd": hwnd,
                "title": title,
                "left": left,
                "top": top,
                "width": width,
                "height": height,
                "pid": pid,
                "process_name": process_name,
                "exe_path": exe_path,
                "class_name": win32gui.GetClassName(hwnd),
            }
        )

    win32gui.EnumWindows(_enum_callback, None)
    return windows


def find_game_window(
    keywords=None,
    min_width=600,
    min_height=400,
    strict_title=GAME_WINDOW_TITLE_EXACT,
    strict_class=GAME_WINDOW_CLASS_EXACT,
    process_name_keywords=None,
):
    keywords = keywords or DEFAULT_GAME_WINDOW_KEYWORDS
    keywords_lower = [k.lower() for k in keywords if k]
    process_name_keywords = process_name_keywords or GAME_PROCESS_NAME_KEYWORDS
    process_name_keywords = [k.lower() for k in process_name_keywords if k]

    candidates = []
    for win in _list_visible_windows():
        if win["width"] < min_width or win["height"] < min_height:
            continue

        title = win["title"].strip()
        title_lower = title.lower()
        if strict_title and title != strict_title:
            continue
        if strict_class and win.get("class_name") != strict_class:
            continue
        if keywords_lower and not any(k in title_lower for k in keywords_lower):
            continue

        process_name = (win.get("process_name") or "").lower()
        if process_name_keywords:
            if not process_name:
                continue
            if not any(k in process_name for k in process_name_keywords):
                continue

        area = win["width"] * win["height"]
        candidates.append((area, win))

    if not candidates:
        return None

    fg_hwnd = win32gui.GetForegroundWindow()
    for _, win in candidates:
        if win["hwnd"] == fg_hwnd:
            return win

    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def wait_for_game_window(
    keywords=None,
    timeout=30,
    interval=0.5,
    strict_title=GAME_WINDOW_TITLE_EXACT,
    strict_class=GAME_WINDOW_CLASS_EXACT,
    process_name_keywords=None,
):
    start = time.time()
    while time.time() - start < timeout:
        match = find_game_window(
            keywords=keywords,
            strict_title=strict_title,
            strict_class=strict_class,
            process_name_keywords=process_name_keywords,
        )
        if match is not None:
            return match
        time.sleep(interval)
    return None


def _get_mss_context():
    global MSS_CTX
    if _mss_factory is None:
        return None
    if MSS_CTX is None:
        MSS_CTX = _mss_factory()
    return MSS_CTX


def capture_window_region_bgr_mss(hwnd, relative_rect):
    if not win32gui.IsWindow(hwnd):
        raise RuntimeError(f"Window handle invalid: {hwnd}")
    if win32gui.IsIconic(hwnd):
        raise RuntimeError("Target window is minimized")

    rel_x, rel_y, width, height = relative_rect
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid capture size: {relative_rect}")
    if rel_x < 0 or rel_y < 0:
        raise ValueError(f"Capture offset must be non-negative: {relative_rect}")

    client_rect = win32gui.GetClientRect(hwnd)
    client_w = client_rect[2] - client_rect[0]
    client_h = client_rect[3] - client_rect[1]
    if client_w <= 0 or client_h <= 0:
        raise RuntimeError(f"Invalid client size: {client_w}x{client_h}")

    if rel_x + width > client_w or rel_y + height > client_h:
        raise ValueError(
            f"Capture rect {relative_rect} exceeds client size {client_w}x{client_h}"
        )

    mss_ctx = _get_mss_context()
    if mss_ctx is None:
        raise RuntimeError("mss is not installed")

    client_left, client_top = win32gui.ClientToScreen(hwnd, (0, 0))
    monitor = {
        "left": int(client_left + rel_x),
        "top": int(client_top + rel_y),
        "width": int(width),
        "height": int(height),
    }
    shot = mss_ctx.grab(monitor)
    frame = np.asarray(shot, dtype=np.uint8)
    return frame[:, :, :3].copy()


def capture_window_region_bgr(hwnd, relative_rect):
    if not win32gui.IsWindow(hwnd):
        raise RuntimeError(f"Window handle invalid: {hwnd}")

    rel_x, rel_y, width, height = relative_rect
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid capture size: {relative_rect}")
    if rel_x < 0 or rel_y < 0:
        raise ValueError(f"Capture offset must be non-negative: {relative_rect}")

    client_bgra = _capture_window_client_bgra(hwnd)
    client_h, client_w = client_bgra.shape[:2]

    if rel_x + width > client_w or rel_y + height > client_h:
        raise ValueError(
            f"Capture rect {relative_rect} exceeds client size {client_w}x{client_h}"
        )

    # Crop first and convert only ROI to reduce per-frame color conversion cost.
    region_bgra = client_bgra[rel_y : rel_y + height, rel_x : rel_x + width]
    return cv2.cvtColor(region_bgra, cv2.COLOR_BGRA2BGR)



def crop_client_region_bgr(client_bgr, relative_rect):
    if client_bgr is None or client_bgr.size == 0:
        raise RuntimeError("client frame is empty")

    rel_x, rel_y, width, height = [int(v) for v in relative_rect]
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid capture size: {relative_rect}")
    if rel_x < 0 or rel_y < 0:
        raise ValueError(f"Capture offset must be non-negative: {relative_rect}")

    client_h, client_w = client_bgr.shape[:2]
    if rel_x + width > client_w or rel_y + height > client_h:
        raise ValueError(
            f"Capture rect {relative_rect} exceeds client size {client_w}x{client_h}"
        )

    return np.ascontiguousarray(client_bgr[rel_y : rel_y + height, rel_x : rel_x + width])


def crop_center_square_bgr(client_bgr, size):
    if client_bgr is None or client_bgr.size == 0:
        raise RuntimeError("client frame is empty")

    size = int(size)
    if size <= 0:
        raise ValueError(f"Invalid center crop size: {size}")

    client_h, client_w = client_bgr.shape[:2]
    if client_w < size or client_h < size:
        raise RuntimeError(
            f"Game client too small for center capture: client={client_w}x{client_h}, required={size}x{size}"
        )

    left = int((client_w - size) // 2)
    top = int((client_h - size) // 2)
    return np.ascontiguousarray(client_bgr[top : top + size, left : left + size])


def resolve_combat_frame_from_client(client_bgr, region_size, use_window_full=True):
    if bool(use_window_full):
        return client_bgr
    return crop_center_square_bgr(client_bgr, region_size)

def _capture_window_client_bgra(hwnd):
    global PRINTWINDOW_FALLBACK_WARNED, PRINTWINDOW_CTX
    if win32gui.IsIconic(hwnd):
        raise RuntimeError("Target window is minimized")

    client_rect = win32gui.GetClientRect(hwnd)
    client_w = client_rect[2] - client_rect[0]
    client_h = client_rect[3] - client_rect[1]
    if client_w <= 0 or client_h <= 0:
        raise RuntimeError(f"Invalid client size: {client_w}x{client_h}")

    if (PRINTWINDOW_CTX is None) or (not PRINTWINDOW_CTX.valid_for(hwnd, client_w, client_h)):
        _release_printwindow_context()
        PRINTWINDOW_CTX = _PrintWindowCaptureContext(hwnd, client_w, client_h)

    try:
        img_bgra = PRINTWINDOW_CTX.capture_bgra()
    except Exception:
        _release_printwindow_context()
        PRINTWINDOW_CTX = _PrintWindowCaptureContext(hwnd, client_w, client_h)
        img_bgra = PRINTWINDOW_CTX.capture_bgra()

    if img_bgra is not None:
        return img_bgra

    # Fallback: screen-grab client area when PrintWindow unsupported.
    if not PRINTWINDOW_FALLBACK_WARNED:
        print("[WARN] PrintWindow unavailable, fallback to screen grab (may be occluded)")
        PRINTWINDOW_FALLBACK_WARNED = True
    client_left, client_top = win32gui.ClientToScreen(hwnd, (0, 0))
    bbox = (
        client_left,
        client_top,
        client_left + client_w,
        client_top + client_h,
    )
    image = ImageGrab.grab(bbox=bbox)
    return cv2.cvtColor(np.array(image), cv2.COLOR_RGB2BGRA)
class AutoMoveController:
    def __init__(
        self,
        enabled=AUTONAV_ENABLED,
        goal_reach_px=ASTAR_GOAL_REACH_PX,
    ):
        self.enabled = bool(enabled)
        self.goal_reach_px = float(max(1.0, goal_reach_px))
        # Fixed smooth turning profile (hard-coded, no external tuning).
        self.turn_deadzone_rad = np.deg2rad(1.6)
        self.heading_min_move_px = 1.4
        self.max_mouse_step = 128
        self._pid_kp = 122.0
        self._pid_ki = 18.0
        self._pid_kd = 38.0
        self._pid_i_limit = 2.2
        self._pid_smooth_alpha = 0.38
        self._pid_accel_limit = 16.0
        # Mouse output smoothing: prefer one immediate relative move per control tick.
        # Only split very large deltas into a couple of immediate chunks, with no sleep,
        # to avoid Windows scheduler jitter causing visible stutter between sub-moves.
        self._single_step_preferred_px = 36
        self._step_chunk_px = 56
        self._max_emit_steps = 2
        # Dual-error controller: heading error + cross-track error.
        self._k_heading = 1.0
        self._k_cte = 1.15
        self._cte_angle_limit = np.deg2rad(35.0)
        self.turn_in_place_enter_deg = 42.0
        self.turn_in_place_exit_deg = 18.0
        self.cte_turn_only_px = 22.0
        self.cte_boost_px = 12.0
        self._near_route_turn_limit_enabled = bool(AUTONAV_NEAR_ROUTE_TURN_LIMIT_ENABLED)
        self._near_route_turn_limit_cte_px = float(max(0.0, AUTONAV_NEAR_ROUTE_TURN_LIMIT_CTE_PX))
        self._near_route_turn_limit_mouse_dx = int(max(1, AUTONAV_NEAR_ROUTE_TURN_LIMIT_MOUSE_DX))
        self._turn_only_mode = False

        self.prev_pos = None
        self.heading = None
        self.w_pressed = False
        self.s_pressed = False
        self.a_pressed = False
        self.d_pressed = False
        self.space_pressed = False
        self._smoothed_mouse_dx = 0.0
        self._prev_mouse_cmd = 0.0
        self._mouse_residual = 0.0
        self._pid_integral = 0.0
        self._pid_prev_err = 0.0
        self._pid_prev_time = None
        self._heading_filtered = None
        self._desired_filtered = None
        self._last_turn_sign = 0
        self._reverse_hold_frames = 0
        self.goal_reach_confirm_frames = int(max(1, ASTAR_GOAL_REACH_CONFIRM_FRAMES))
        self._goal_reach_counter = 0
        self._turn_only_mode = False
        self._stuck_hist = deque()
        self._stuck_cooldown_until = 0.0
        self._recovery_mode = None  # None | backoff | reorient
        self._recovery_until = 0.0
        self._recovery_turn_dir = 1
        self._recovery_use_backoff = False
        self._recovery_use_jump = False
        self._recovery_space_release_at = 0.0
        self._orca_enabled = bool(AUTONAV_ORCA_ENABLED and (rvo2 is not None))
        self._last_track_ok_ts = 0.0
        self._last_stuck_forward_progress = None
        self._last_stuck_total_disp = None
        self._last_stuck_lateral_disp = None
        self._hold_w_until = 0.0

    def _press_w(self):
        if self.w_pressed:
            return
        win32api.keybd_event(0x57, 0, 0, 0)
        self.w_pressed = True

    def _release_w(self):
        if not self.w_pressed:
            return
        win32api.keybd_event(0x57, 0, win32con.KEYEVENTF_KEYUP, 0)
        self.w_pressed = False

    def _press_s(self):
        if self.s_pressed:
            return
        win32api.keybd_event(0x53, 0, 0, 0)
        self.s_pressed = True

    def _release_s(self):
        if not self.s_pressed:
            return
        win32api.keybd_event(0x53, 0, win32con.KEYEVENTF_KEYUP, 0)
        self.s_pressed = False

    def _press_a(self):
        if self.a_pressed:
            return
        win32api.keybd_event(0x41, 0, 0, 0)
        self.a_pressed = True

    def _release_a(self):
        if not self.a_pressed:
            return
        win32api.keybd_event(0x41, 0, win32con.KEYEVENTF_KEYUP, 0)
        self.a_pressed = False

    def _press_d(self):
        if self.d_pressed:
            return
        win32api.keybd_event(0x44, 0, 0, 0)
        self.d_pressed = True

    def _release_d(self):
        if not self.d_pressed:
            return
        win32api.keybd_event(0x44, 0, win32con.KEYEVENTF_KEYUP, 0)
        self.d_pressed = False

    def _press_space(self):
        if self.space_pressed:
            return
        win32api.keybd_event(0x20, 0, 0, 0)
        self.space_pressed = True

    def _release_space(self):
        if not self.space_pressed:
            return
        win32api.keybd_event(0x20, 0, win32con.KEYEVENTF_KEYUP, 0)
        self.space_pressed = False

    def _apply_forward_scale(self, forward_scale, now_ts):
        if float(now_ts) <= float(self._hold_w_until):
            self._press_w()
            return True

        forward_scale = float(np.clip(float(forward_scale), 0.0, 1.0))

        # Keep sprint/forward movement continuous during normal navigation.
        # The old pacing logic intentionally pulsed W when forward_scale < 1.0,
        # which caused visible run interruption under tracking slowdown.
        if bool(AUTONAV_KEEP_W_DURING_ACTIVE_MOVE):
            if forward_scale >= float(AUTONAV_KEEP_W_FORWARD_SCALE_MIN):
                self._press_w()
                return True
            self._release_w()
            return False

        if forward_scale >= 0.999:
            self._press_w()
            return True

        cycle = max(0.08, float(AUTONAV_PACE_CYCLE_SEC))
        on_time = cycle * forward_scale
        phase = float(now_ts % cycle)
        if on_time >= 0.01 and phase < on_time:
            self._press_w()
            return True

        self._release_w()
        return False

    def release_all(self):
        self._release_w()
        self._release_s()
        self._release_a()
        self._release_d()
        self._release_space()
        self._smoothed_mouse_dx = 0.0
        self._prev_mouse_cmd = 0.0
        self._mouse_residual = 0.0
        self._pid_integral = 0.0
        self._pid_prev_err = 0.0
        self._pid_prev_time = None
        self._heading_filtered = None
        self._desired_filtered = None
        self._last_turn_sign = 0
        self._reverse_hold_frames = 0
        self._goal_reach_counter = 0
        self._turn_only_mode = False
        self._stuck_hist.clear()
        self._stuck_cooldown_until = 0.0
        self._recovery_mode = None
        self._recovery_until = 0.0
        self._recovery_use_backoff = False
        self._recovery_use_jump = False
        self._recovery_space_release_at = 0.0
        self._last_track_ok_ts = 0.0
        self._last_stuck_forward_progress = None
        self._last_stuck_total_disp = None
        self._last_stuck_lateral_disp = None

    def _compute_mouse_dx(self, angle_error):
        now = time.perf_counter()
        if self._pid_prev_time is None:
            dt = 1.0 / 45.0
        else:
            dt = float(np.clip(now - self._pid_prev_time, 0.004, 0.06))
        self._pid_prev_time = now

        err = float(angle_error)
        if abs(err) < self.turn_deadzone_rad:
            err = 0.0

        if err == 0.0:
            self._pid_integral *= 0.55
            self._smoothed_mouse_dx *= 0.52
            self._prev_mouse_cmd *= 0.45
            self._mouse_residual *= 0.6
            self._pid_prev_err = 0.0
            if abs(self._smoothed_mouse_dx) < 0.6:
                self._smoothed_mouse_dx = 0.0
                self._prev_mouse_cmd = 0.0
                self._mouse_residual = 0.0
            return 0

        self._pid_integral += err * dt
        self._pid_integral = float(
            np.clip(self._pid_integral, -self._pid_i_limit, self._pid_i_limit)
        )
        derivative = (err - self._pid_prev_err) / max(dt, 1e-4)
        self._pid_prev_err = err

        # PID output mapped through tanh to avoid hard saturation edges.
        pid_out = (
            self._pid_kp * err
            + self._pid_ki * self._pid_integral
            + self._pid_kd * derivative
        )
        target_dx = self.max_mouse_step * np.tanh(pid_out / max(1.0, self.max_mouse_step))
        self._smoothed_mouse_dx = (
            (1.0 - self._pid_smooth_alpha) * self._smoothed_mouse_dx
            + self._pid_smooth_alpha * float(target_dx)
        )

        delta = self._smoothed_mouse_dx - self._prev_mouse_cmd
        if delta > self._pid_accel_limit:
            self._smoothed_mouse_dx = self._prev_mouse_cmd + self._pid_accel_limit
        elif delta < -self._pid_accel_limit:
            self._smoothed_mouse_dx = self._prev_mouse_cmd - self._pid_accel_limit

        cmd_float = self._smoothed_mouse_dx + self._mouse_residual
        cmd = int(np.clip(np.round(cmd_float), -self.max_mouse_step, self.max_mouse_step))
        self._mouse_residual = float(np.clip(cmd_float - cmd, -1.0, 1.0))
        self._prev_mouse_cmd = float(cmd)
        return cmd

    def _apply_mouse_move(self, mouse_dx):
        mouse_dx = int(mouse_dx)
        if mouse_dx == 0:
            return

        abs_dx = abs(mouse_dx)
        sign = 1 if mouse_dx > 0 else -1

        # Most frames: emit one relative move directly.
        # This removes the inter-step sleep gap that causes visible micro-stutter.
        if abs_dx <= self._single_step_preferred_px:
            win32api.mouse_event(win32con.MOUSEEVENTF_MOVE, mouse_dx, 0, 0, 0)
            return

        # Only very large corrections are split, and the chunks are emitted back-to-back
        # without sleeping, so the game receives a smoother burst within the same tick.
        steps = int(max(1, min(self._max_emit_steps, math.ceil(abs_dx / max(1, self._step_chunk_px)))))
        if steps <= 1:
            win32api.mouse_event(win32con.MOUSEEVENTF_MOVE, mouse_dx, 0, 0, 0)
            return

        base = abs_dx // steps
        rem = abs_dx % steps
        sent = 0
        for i in range(steps):
            step_abs = base + (1 if i < rem else 0)
            if i == (steps - 1):
                step_abs = abs_dx - sent
            sent += step_abs
            if step_abs <= 0:
                continue
            win32api.mouse_event(
                win32con.MOUSEEVENTF_MOVE,
                int(sign * step_abs),
                0,
                0,
                0,
            )

    def _smooth_heading(self, heading_rad):
        heading_rad = float(heading_rad)
        if self._heading_filtered is None:
            self._heading_filtered = heading_rad
            return heading_rad
        delta = _wrap_radian(heading_rad - self._heading_filtered)
        # Clamp one-frame heading jump to suppress minimap arrow jitter.
        delta = float(np.clip(delta, -np.deg2rad(28.0), np.deg2rad(28.0)))
        self._heading_filtered = _wrap_radian(self._heading_filtered + 0.42 * delta)
        return self._heading_filtered

    def _smooth_desired(self, desired_rad, target_dist=None):
        desired_rad = float(desired_rad)
        if self._desired_filtered is None:
            self._desired_filtered = desired_rad
            return desired_rad
        delta = _wrap_radian(desired_rad - self._desired_filtered)
        delta = float(np.clip(delta, -np.deg2rad(36.0), np.deg2rad(36.0)))
        if target_dist is None:
            alpha = 0.34
        else:
            # Near target: faster tracking. Far target: smoother tracking.
            alpha = 0.28 if float(target_dist) >= 90.0 else 0.40
        self._desired_filtered = _wrap_radian(self._desired_filtered + alpha * delta)
        return self._desired_filtered

    def _stabilize_turn_command(self, mouse_dx, angle_error):
        mouse_dx = int(mouse_dx)
        if mouse_dx == 0:
            if abs(float(angle_error)) < np.deg2rad(8.0):
                self._reverse_hold_frames = 0
            return 0

        sign = 1 if mouse_dx > 0 else -1
        err_deg = abs(float(np.degrees(angle_error)))
        if self._last_turn_sign != 0 and sign != self._last_turn_sign:
            # For moderate error, suppress instant full reverse to avoid left-right whip.
            if err_deg < 30.0:
                self._reverse_hold_frames += 1
                if self._reverse_hold_frames <= 1:
                    return 0
                mouse_dx = int(np.sign(mouse_dx) * max(2, round(abs(mouse_dx) * 0.35)))
            else:
                self._reverse_hold_frames = 0
        else:
            self._reverse_hold_frames = 0

        self._last_turn_sign = 1 if mouse_dx > 0 else -1
        return int(mouse_dx)

    def _limit_turn_near_route(self, mouse_dx, guidance):
        mouse_dx = int(mouse_dx)
        if mouse_dx == 0:
            return 0, False
        if not self._near_route_turn_limit_enabled:
            return mouse_dx, False
        if not isinstance(guidance, dict):
            return mouse_dx, False

        cte_px = guidance.get("cross_track_error")
        if cte_px is None:
            return mouse_dx, False
        try:
            cte_abs = abs(float(cte_px))
        except Exception:
            return mouse_dx, False

        if cte_abs > self._near_route_turn_limit_cte_px:
            return mouse_dx, False

        limited = int(
            np.clip(
                mouse_dx,
                -self._near_route_turn_limit_mouse_dx,
                self._near_route_turn_limit_mouse_dx,
            )
        )
        return limited, bool(limited != mouse_dx)

    @staticmethod
    def _normalize_vec2(vec):
        v = np.array(vec, dtype=np.float32)
        mag = float(np.linalg.norm(v))
        if mag <= 1e-6:
            return None
        return v / mag

    def _pick_recovery_turn_dir(self, cur, tgt, guidance):
        desired = self._normalize_vec2((float(tgt[0] - cur[0]), float(tgt[1] - cur[1])))
        if desired is None:
            return 1

        if self.heading is not None:
            forward = np.array(
                [math.sin(self.heading), -math.cos(self.heading)],
                dtype=np.float32,
            )
            right = np.array(
                [math.cos(self.heading), math.sin(self.heading)],
                dtype=np.float32,
            )
        else:
            forward = desired
            right = np.array([-forward[1], forward[0]], dtype=np.float32)

        lateral_score = 0.0
        if self._orca_enabled:
            try:
                sim = rvo2.PyRVOSimulator(
                    1.0 / 20.0,
                    float(AUTONAV_ORCA_NEIGHBOR_DIST),
                    4,
                    float(AUTONAV_ORCA_TIME_HORIZON),
                    float(AUTONAV_ORCA_TIME_HORIZON),
                    float(AUTONAV_ORCA_AGENT_RADIUS),
                    float(AUTONAV_ORCA_MAX_SPEED),
                )
                aid_self = sim.addAgent((0.0, 0.0))
                obs = (
                    float(forward[0] * AUTONAV_ORCA_BLOCK_AHEAD_PX),
                    float(forward[1] * AUTONAV_ORCA_BLOCK_AHEAD_PX),
                )
                aid_obs = sim.addAgent(obs)
                pref = (
                    float(desired[0] * AUTONAV_ORCA_MAX_SPEED),
                    float(desired[1] * AUTONAV_ORCA_MAX_SPEED),
                )
                sim.setAgentVelocity(aid_self, (0.0, 0.0))
                sim.setAgentPrefVelocity(aid_self, pref)
                sim.setAgentVelocity(aid_obs, (0.0, 0.0))
                sim.setAgentPrefVelocity(aid_obs, (0.0, 0.0))
                sim.doStep()
                v = sim.getAgentVelocity(aid_self)
                avoid = self._normalize_vec2((float(v[0]), float(v[1])))
                if avoid is not None:
                    lateral_score = float(np.dot(avoid, right))
            except Exception:
                self._orca_enabled = False

        if abs(lateral_score) < 0.03:
            cte = guidance.get("cross_track_error")
            if cte is not None and abs(float(cte)) > 0.8:
                lateral_score = -float(cte)

        if abs(lateral_score) < 0.03:
            lateral_score = float(forward[0] * desired[1] - forward[1] * desired[0])

        if abs(lateral_score) < 1e-4:
            lateral_score = 1.0
        return 1 if lateral_score >= 0.0 else -1

    def _push_motion_sample(self, now_ts, cur):
        self._stuck_hist.append((float(now_ts), float(cur[0]), float(cur[1])))
        cutoff = float(now_ts) - float(AUTONAV_STUCK_WINDOW_SEC)
        while self._stuck_hist and self._stuck_hist[0][0] < cutoff:
            self._stuck_hist.popleft()

    def _get_desired_motion_unit(self, guidance):
        if guidance is None:
            return None
        desired_bearing = guidance.get("path_heading_bearing")
        if desired_bearing is None:
            desired_bearing = guidance.get("target_bearing")
        if desired_bearing is None:
            return None
        rad = math.radians(float(desired_bearing))
        unit = np.array([math.sin(rad), -math.cos(rad)], dtype=np.float32)
        mag = float(np.linalg.norm(unit))
        if mag <= 1e-6:
            return None
        return unit / mag

    def _compute_stuck_motion_metrics(self, guidance):
        if len(self._stuck_hist) < 2:
            return None
        dx = float(self._stuck_hist[-1][1] - self._stuck_hist[0][1])
        dy = float(self._stuck_hist[-1][2] - self._stuck_hist[0][2])
        delta = np.array([dx, dy], dtype=np.float32)
        disp = float(np.hypot(dx, dy))
        desired = self._get_desired_motion_unit(guidance)
        if desired is None:
            return {
                "disp": disp,
                "forward_progress": disp,
                "lateral_disp": 0.0,
            }
        forward_progress = float(np.dot(delta, desired))
        lateral_vec = delta - desired * forward_progress
        lateral_disp = float(np.linalg.norm(lateral_vec))
        return {
            "disp": disp,
            "forward_progress": forward_progress,
            "lateral_disp": lateral_disp,
        }

    def _check_stuck(self, now_ts, guidance, forward_active):
        if not AUTONAV_STUCK_DETECT_ENABLED:
            return False, None
        if not forward_active:
            return False, None
        if self._recovery_mode is not None:
            return False, None
        if float(now_ts) < float(self._stuck_cooldown_until):
            return False, None

        dist_goal = guidance.get("distance_to_goal")
        if dist_goal is None:
            return False, None
        if float(dist_goal) <= max(self.goal_reach_px + 4.0, float(AUTONAV_STUCK_MIN_GOAL_DIST_PX)):
            return False, None

        if len(self._stuck_hist) < 4:
            return False, None

        dt = float(self._stuck_hist[-1][0] - self._stuck_hist[0][0])
        if dt < (float(AUTONAV_STUCK_WINDOW_SEC) * 0.88):
            return False, None

        metrics = self._compute_stuck_motion_metrics(guidance)
        if metrics is None:
            return False, None

        disp = float(metrics["disp"])
        forward_progress = float(metrics["forward_progress"])
        lateral_disp = float(metrics["lateral_disp"])
        self._last_stuck_total_disp = disp
        self._last_stuck_forward_progress = forward_progress
        self._last_stuck_lateral_disp = lateral_disp

        if disp < float(AUTONAV_STUCK_MIN_MOVE_PX):
            return True, disp

        if (
            AUTONAV_OBSTACLE_SIDESTEP_ENABLED
            and forward_progress < float(AUTONAV_OBSTACLE_SIDESTEP_FORWARD_PROGRESS_MIN_PX)
            and disp <= float(AUTONAV_OBSTACLE_SIDESTEP_PROGRESS_MAX_MOVE_PX)
        ):
            return True, disp
        return False, disp

    def _is_obstacle_like_stuck(self, guidance, stuck_disp):
        if guidance is None:
            return False

        if stuck_disp is None:
            return False
        if float(stuck_disp) > float(AUTONAV_OBSTACLE_JUMP_MAX_STUCK_DISP_PX):
            return False

        target_dist = guidance.get("target_distance")
        if target_dist is not None and float(target_dist) < 7.0:
            return False

        cte_px = guidance.get("cross_track_error")
        if cte_px is not None and abs(float(cte_px)) > float(AUTONAV_OBSTACLE_JUMP_MAX_CTE_PX):
            return False

        if self.heading is None:
            return False
        desired_bearing = guidance.get("path_heading_bearing")
        if desired_bearing is None:
            desired_bearing = guidance.get("target_bearing")
        if desired_bearing is None:
            return False

        heading_deg = _normalize_angle_deg(math.degrees(self.heading))
        h_err = _angle_delta_deg(heading_deg, float(desired_bearing))
        return h_err <= float(AUTONAV_OBSTACLE_JUMP_MAX_HEADING_ERR_DEG)

    def _should_use_sidestep_recovery(self, guidance, stuck_disp):
        if not AUTONAV_OBSTACLE_SIDESTEP_ENABLED:
            return False
        if guidance is None or stuck_disp is None:
            return False
        target_dist = guidance.get("target_distance")
        if target_dist is not None and float(target_dist) < 6.0:
            return False
        forward_progress = self._last_stuck_forward_progress
        total_disp = self._last_stuck_total_disp
        if forward_progress is None or total_disp is None:
            return False
        if forward_progress >= float(AUTONAV_OBSTACLE_SIDESTEP_FORWARD_PROGRESS_MIN_PX):
            return False
        if total_disp > float(AUTONAV_OBSTACLE_SIDESTEP_PROGRESS_MAX_MOVE_PX):
            return False
        if self.heading is None:
            return False
        desired_bearing = guidance.get("path_heading_bearing")
        if desired_bearing is None:
            desired_bearing = guidance.get("target_bearing")
        if desired_bearing is None:
            return False
        heading_deg = _normalize_angle_deg(math.degrees(self.heading))
        h_err = _angle_delta_deg(heading_deg, float(desired_bearing))
        return h_err <= float(AUTONAV_OBSTACLE_SIDESTEP_MAX_HEADING_ERR_DEG)

    def _should_jump_on_stuck(self, guidance, stuck_disp, obstacle_like=None):
        if obstacle_like is None:
            obstacle_like = self._is_obstacle_like_stuck(guidance, stuck_disp)
        if AUTONAV_RECOVERY_JUMP_ON_OBSTACLE_ONLY:
            return bool(obstacle_like)
        return True

    def _start_stuck_recovery(self, now_ts, cur, tgt, guidance, stuck_disp=None):
        self._recovery_turn_dir = int(self._pick_recovery_turn_dir(cur, tgt, guidance))
        obstacle_like = bool(self._is_obstacle_like_stuck(guidance, stuck_disp))
        sidestep_like = bool(self._should_use_sidestep_recovery(guidance, stuck_disp))
        self._recovery_use_backoff = False
        if sidestep_like or obstacle_like:
            self._recovery_mode = "sidestep"
            self._recovery_until = float(now_ts) + float(AUTONAV_OBSTACLE_SIDESTEP_SEC)
            self._hold_w_until = max(
                float(self._hold_w_until),
                float(self._recovery_until) + float(AUTONAV_OBSTACLE_KEEP_W_HOLD_SEC),
            )
        else:
            self._recovery_use_backoff = bool(not AUTONAV_RECOVERY_BACKOFF_ON_OBSTACLE_ONLY)
            if self._recovery_use_backoff:
                self._recovery_mode = "backoff"
                self._recovery_until = float(now_ts) + float(AUTONAV_RECOVERY_BACK_SEC)
            else:
                self._recovery_mode = "reorient"
                self._recovery_until = float(now_ts) + float(AUTONAV_RECOVERY_TURN_SEC)
        self._recovery_use_jump = bool(
            self._recovery_use_backoff
            and self._should_jump_on_stuck(guidance, stuck_disp, obstacle_like=obstacle_like)
        )
        self._recovery_space_release_at = (
            float(now_ts) + float(AUTONAV_RECOVERY_JUMP_HOLD_SEC)
            if self._recovery_use_jump
            else 0.0
        )
        self._stuck_cooldown_until = (
            float(now_ts)
            + float(AUTONAV_STUCK_COOLDOWN_SEC)
            + (float(AUTONAV_RECOVERY_BACK_SEC) if self._recovery_use_backoff else 0.0)
            + (float(AUTONAV_OBSTACLE_SIDESTEP_SEC) if self._recovery_mode == "sidestep" else 0.0)
            + float(AUTONAV_RECOVERY_TURN_SEC)
            + (float(AUTONAV_OBSTACLE_SIDESTEP_COOLDOWN_BONUS_SEC) if self._recovery_mode == "sidestep" else 0.0)
        )
        self._goal_reach_counter = 0
        self._turn_only_mode = False
        self._pid_integral = 0.0
        self._pid_prev_err = 0.0
        self._smoothed_mouse_dx = 0.0
        self._prev_mouse_cmd = 0.0
        self._mouse_residual = 0.0
        self._release_a()
        self._release_d()
        if self._recovery_mode == "sidestep":
            self._release_s()
            self._press_w()
            if int(self._recovery_turn_dir) >= 0:
                self._press_d()
            else:
                self._press_a()
            self._release_space()
        else:
            if self._recovery_use_backoff:
                self._release_w()
                self._press_s()
            else:
                self._release_s()
                self._press_w()
            if self._recovery_use_jump:
                self._press_space()
            else:
                self._release_space()
        self._stuck_hist.clear()

    def _run_recovery(self, now_ts, state):
        if self._recovery_mode is None:
            return False

        state["active"] = False
        state["recovery_mode"] = self._recovery_mode
        state["recovery_backoff"] = bool(self._recovery_use_backoff)
        state["recovery_jump"] = bool(self._recovery_use_jump)
        state["sidestep_dir"] = int(self._recovery_turn_dir) if self._recovery_mode == "sidestep" else 0
        if self._recovery_mode == "backoff":
            self._release_w()
            self._press_s()
            if self._recovery_use_jump and float(now_ts) <= float(self._recovery_space_release_at):
                self._press_space()
            else:
                self._release_space()
            if float(now_ts) >= float(self._recovery_until):
                self._release_s()
                self._release_space()
                self._recovery_use_backoff = False
                self._recovery_mode = "reorient"
                self._recovery_until = float(now_ts) + float(AUTONAV_RECOVERY_TURN_SEC)
            return True

        if self._recovery_mode == "sidestep":
            self._release_s()
            self._release_space()
            self._press_w()
            state["active"] = True
            if int(self._recovery_turn_dir) >= 0:
                self._release_a()
                self._press_d()
            else:
                self._release_d()
                self._press_a()
            if float(now_ts) >= float(self._recovery_until):
                self._release_a()
                self._release_d()
                self._recovery_mode = None
                self._recovery_until = 0.0
                self._recovery_use_backoff = False
                self._recovery_use_jump = False
                self._recovery_space_release_at = 0.0
            return True

        if self._recovery_mode == "reorient":
            self._release_a()
            self._release_d()
            self._press_w()
            state["active"] = True
            self._release_s()
            self._release_space()
            turn_dx = int(np.clip(
                int(self._recovery_turn_dir) * int(AUTONAV_RECOVERY_TURN_MOUSE_DX),
                -self.max_mouse_step,
                self.max_mouse_step,
            ))
            state["mouse_dx"] = turn_dx
            if turn_dx != 0:
                self._apply_mouse_move(turn_dx)
            if float(now_ts) >= float(self._recovery_until):
                self._recovery_mode = None
                self._recovery_until = 0.0
                self._recovery_use_backoff = False
                self._recovery_use_jump = False
                self._recovery_space_release_at = 0.0
                self._smoothed_mouse_dx = 0.0
                self._prev_mouse_cmd = 0.0
                self._mouse_residual = 0.0
            return True

        self._recovery_mode = None
        self._recovery_until = 0.0
        self._recovery_use_backoff = False
        self._recovery_use_jump = False
        self._recovery_space_release_at = 0.0
        self._release_s()
        self._release_a()
        self._release_d()
        self._release_space()
        return False

    def update(self, hwnd, current_pos, guidance, heading_deg=None, allow_mouse_turn=True):
        now_ts = time.perf_counter()
        state = {
            "active": False,
            "mouse_dx": 0,
            "angle_error_deg": None,
            "heading_error_deg": None,
            "cross_track_error": None,
            "near_route_turn_limited": False,
            "target": guidance.get("target") if guidance else None,
            "reached_goal": False,
            "heading_deg": None,
            "turn_only_mode": False,
            "recovery_mode": self._recovery_mode,
            "recovery_backoff": bool(self._recovery_use_backoff),
            "recovery_jump": bool(self._recovery_use_jump),
            "sidestep_dir": 0,
            "stuck_detected": False,
            "stuck_disp_px": None,
            "stuck_forward_progress_px": None,
            "stuck_lateral_disp_px": None,
            "orca_enabled": bool(self._orca_enabled),
            "track_hold_w": False,
            "forward_scale": 1.0,
            "mouse_turn_applied": False,
            "stale_nav_packet": False,
        }

        if not self.enabled:
            self.release_all()
            self.prev_pos = None
            self.heading = None
            return state

        if current_pos is None or guidance is None or guidance.get("target") is None:
            if (
                self._recovery_mode != "backoff"
                and (self._last_track_ok_ts > 0.0)
                and ((now_ts - float(self._last_track_ok_ts)) <= float(AUTONAV_TRACK_LOSS_W_HOLD_SEC))
            ):
                self._release_s()
                self._release_space()
                self._press_w()
                state["active"] = True
                state["track_hold_w"] = True
                return state

            self.release_all()
            self.prev_pos = None
            self.heading = None
            return state

        if win32gui.GetForegroundWindow() != hwnd:
            try:
                win32gui.SetForegroundWindow(hwnd)
            except Exception:
                pass

        cur = np.array(current_pos, dtype=np.float32)
        tgt = np.array(guidance["target"], dtype=np.float32)
        if heading_deg is not None:
            self.heading = self._smooth_heading(math.radians(float(heading_deg)))
        else:
            vec = cur - self.prev_pos if self.prev_pos is not None else None
            if vec is not None:
                move_len = float(np.linalg.norm(vec))
                if move_len >= self.heading_min_move_px:
                    heading_est = float(np.arctan2(vec[0], -vec[1]))
                    self.heading = self._smooth_heading(heading_est)
        self.prev_pos = cur
        self._last_track_ok_ts = float(now_ts)
        self._push_motion_sample(now_ts, cur)

        if self._run_recovery(now_ts, state):
            state["orca_enabled"] = bool(self._orca_enabled)
            return state

        self._release_s()
        self._release_a()
        self._release_d()
        self._release_space()
        if self.heading is not None:
            state["heading_deg"] = _normalize_angle_deg(math.degrees(self.heading))

        if self.heading is None:
            # Route-driven fallback (no heading source):
            # use current route target lateral offset to steer mouse directly.
            route_dx = float(tgt[0] - cur[0])
            raw_cmd = int(
                np.clip(
                    np.round(route_dx * 0.62),
                    -self.max_mouse_step,
                    self.max_mouse_step,
                )
            )
            mouse_dx = int(
                np.clip(
                    np.round(0.60 * self._prev_mouse_cmd + 0.40 * raw_cmd),
                    -self.max_mouse_step,
                    self.max_mouse_step,
                )
            )
            if abs(route_dx) < 2.0:
                mouse_dx = 0
            mouse_dx, turn_limited = self._limit_turn_near_route(mouse_dx, guidance)
            state["angle_error_deg"] = None
            state["mouse_dx"] = mouse_dx
            state["near_route_turn_limited"] = bool(turn_limited)
            if bool(allow_mouse_turn) and mouse_dx != 0:
                self._apply_mouse_move(mouse_dx)
                state["mouse_turn_applied"] = True
            elif not bool(allow_mouse_turn):
                state["stale_nav_packet"] = True
        else:
            desired_bearing = guidance.get("path_heading_bearing")
            if desired_bearing is None:
                desired_bearing = guidance.get("target_bearing")
            if desired_bearing is None:
                desired_bearing = _vector_to_bearing_deg(float(tgt[0] - cur[0]), float(tgt[1] - cur[1]))

            desired_raw = math.radians(float(desired_bearing))
            desired = self._smooth_desired(desired_raw, guidance.get("target_distance"))
            heading_err = _wrap_radian(desired - self.heading)

            cte_px = guidance.get("cross_track_error")
            cte_px = 0.0 if cte_px is None else float(cte_px)
            lookahead = guidance.get("target_distance")
            lookahead = 12.0 if lookahead is None else max(6.0, float(lookahead))
            if abs(cte_px) >= self.cte_boost_px:
                lookahead = max(5.0, lookahead * 0.68)
                cte_gain = self._k_cte * 1.35
            else:
                cte_gain = self._k_cte
            cte_term = math.atan2(-cte_gain * cte_px, lookahead)
            cte_term = float(np.clip(cte_term, -self._cte_angle_limit, self._cte_angle_limit))

            control_err = self._k_heading * heading_err + cte_term
            control_err = float(np.clip(control_err, -np.deg2rad(85.0), np.deg2rad(85.0)))

            heading_err_deg = abs(float(np.degrees(heading_err)))
            if self._turn_only_mode:
                if heading_err_deg <= self.turn_in_place_exit_deg and abs(cte_px) <= self.cte_boost_px:
                    self._turn_only_mode = False
            else:
                if heading_err_deg >= self.turn_in_place_enter_deg or abs(cte_px) >= self.cte_turn_only_px:
                    self._turn_only_mode = True

            state["heading_error_deg"] = float(np.degrees(heading_err))
            state["cross_track_error"] = cte_px
            state["angle_error_deg"] = float(np.degrees(control_err))
            state["turn_only_mode"] = bool(self._turn_only_mode)
            if abs(control_err) >= self.turn_deadzone_rad:
                if bool(allow_mouse_turn):
                    mouse_dx = self._compute_mouse_dx(control_err)
                    mouse_dx = self._stabilize_turn_command(mouse_dx, control_err)
                    mouse_dx, turn_limited = self._limit_turn_near_route(mouse_dx, guidance)
                    state["mouse_dx"] = mouse_dx
                    state["near_route_turn_limited"] = bool(turn_limited)
                    if mouse_dx != 0:
                        self._apply_mouse_move(mouse_dx)
                        state["mouse_turn_applied"] = True
                else:
                    # Control loop is faster than nav refresh.
                    # Avoid reusing the same stale heading/position packet for repeated turn emits,
                    # otherwise the same correction is applied multiple times and creates S-curves.
                    state["stale_nav_packet"] = True
                    self._compute_mouse_dx(0.0)
            else:
                # Continue decay when near deadzone for smoother stop.
                self._compute_mouse_dx(0.0)

        distance_to_goal = guidance.get("distance_to_goal")
        near_goal = (
            distance_to_goal is not None
            and float(distance_to_goal) <= float(ASTAR_FINAL_APPROACH_PX)
        )
        path_len = int(guidance.get("path_len") or 0)
        path_idx = guidance.get("path_idx")
        near_path_tail = False
        if path_idx is not None and path_len > 0:
            tail_start_idx = max(0, path_len - int(ASTAR_GOAL_REACH_TAIL_NODES))
            near_path_tail = int(path_idx) >= tail_start_idx

        reach_gate = (
            distance_to_goal is not None
            and float(distance_to_goal) <= self.goal_reach_px
            and (path_len <= 0 or near_path_tail)
        )
        state["near_path_tail"] = near_path_tail
        state["goal_reach_gate"] = reach_gate

        if reach_gate:
            self._goal_reach_counter += 1
        else:
            self._goal_reach_counter = 0

        if self._goal_reach_counter >= self.goal_reach_confirm_frames:
            self._release_w()
            state["reached_goal"] = True
            self._stuck_hist.clear()
        else:
            forward_scale = 1.0
            if TRACK_SLOWDOWN_ENABLED and guidance is not None:
                forward_scale = float(guidance.get("tracking_speed_scale", 1.0))
            forward_scale = float(np.clip(forward_scale, TRACK_SLOWDOWN_MIN_SCALE if TRACK_SLOWDOWN_ENABLED else 0.0, 1.0))
            state["forward_scale"] = forward_scale
            state["active"] = bool(self._apply_forward_scale(forward_scale, now_ts))

        stuck_detected, stuck_disp = self._check_stuck(
            now_ts,
            guidance,
            forward_active=bool(state.get("active")) and (not near_goal),
        )
        if stuck_detected and (not state["reached_goal"]):
            self._start_stuck_recovery(now_ts, cur, tgt, guidance, stuck_disp=stuck_disp)
            state["stuck_detected"] = True
            state["stuck_disp_px"] = stuck_disp
            state["stuck_forward_progress_px"] = self._last_stuck_forward_progress
            state["stuck_lateral_disp_px"] = self._last_stuck_lateral_disp
            state["recovery_mode"] = self._recovery_mode
            state["recovery_backoff"] = bool(self._recovery_use_backoff)
            state["recovery_jump"] = bool(self._recovery_use_jump)
            state["sidestep_dir"] = int(self._recovery_turn_dir) if self._recovery_mode == "sidestep" else 0
            state["active"] = False
            state["mouse_dx"] = 0

        return state
