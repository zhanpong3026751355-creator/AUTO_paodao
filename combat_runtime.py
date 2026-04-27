# -*- coding: utf-8 -*-
"""Advanced auto-combat runtime extracted from the former monolithic auto_run.py."""

import importlib.util
import os
import time

import cv2
import numpy as np
import win32api
import win32con

from autonav_config import *

def _load_local_module(module_name, filename):
    base_dir = os.path.dirname(os.path.abspath(__file__))
    module_path = os.path.join(base_dir, filename)
    if not os.path.exists(module_path):
        return None, f"file not found: {module_path}"
    try:
        spec = importlib.util.spec_from_file_location(module_name, module_path)
        if spec is None or spec.loader is None:
            return None, f"spec load failed: {module_path}"
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module, ""
    except Exception as exc:
        return None, str(exc)

_CAPTURE_MODULE, _CAPTURE_MODULE_ERR = _load_local_module("autonav_capture_local", "capture.py")
_INFER_MODULE, _INFER_MODULE_ERR = _load_local_module("autonav_infer_local", "infer_fixed_auto.py")
if _INFER_MODULE is None:
    _INFER_MODULE, _INFER_MODULE_ERR = _load_local_module("autonav_infer_local_fallback", "infer.py")
ScreenCapture = getattr(_CAPTURE_MODULE, "ScreenCapture", None) if _CAPTURE_MODULE is not None else None
ONNXInfer = getattr(_INFER_MODULE, "ONNXInfer", None) if _INFER_MODULE is not None else None

class AutoCombatController:
    def __init__(
        self,
        enabled=AUTO_COMBAT_ENABLED,
        model_path=AUTO_COMBAT_MODEL_PATH,
        region_size=AUTO_COMBAT_REGION_SIZE,
        monitor_idx=AUTO_COMBAT_MONITOR_IDX,
        infer_mode=AUTO_COMBAT_INFER_MODE,
        conf=AUTO_COMBAT_CONF,
        iou=AUTO_COMBAT_IOU,
        target_class_ids=AUTO_COMBAT_TARGET_CLASS_IDS,
    ):
        self.enabled_requested = bool(enabled)
        self.enabled = False
        self.model_path = str(model_path)
        self.region_size = int(region_size)
        self.monitor_idx = int(monitor_idx)
        self.infer_mode = str(infer_mode)
        self.conf = float(conf)
        self.iou = float(iou)
        self.target_class_ids = None if target_class_ids is None else [int(x) for x in target_class_ids]
        self.capture = None
        self.infer = None
        self.use_window_full = bool(AUTO_COMBAT_USE_GAME_WINDOW_FULL)
        self.error = ""
        self.last_fire_ts = 0.0
        self.last_infer_ts = 0.0
        self.last_state = {
            "enabled": False,
            "enemy_found": False,
            "fired": False,
            "aim_dx": 0,
            "aim_dy": 0,
            "target_conf": 0.0,
            "target_class_id": None,
            "target_class_name": "",
            "box": None,
            "frame_shape": None,
            "detect_count": 0,
            "infer_ms": 0.0,
            "allow_fire": False,
            "fresh_infer": False,
            "fire_request": False,
            "continuation_move": False,
            "error": "",
        }
        self.last_preview_frame = None
        self._smoothed_aim_dx = 0.0
        self._smoothed_aim_dy = 0.0
        self._prev_aim_dx_cmd = 0.0
        self._prev_aim_dy_cmd = 0.0
        self._lock_center = None
        self._last_target_ts = 0.0
        self._track_velocity = (0.0, 0.0)
        self._last_track_center = None
        self._last_target_box = None
        self._stable_fire_frames = 0
        self._aim_integral_x = 0.0
        self._aim_integral_y = 0.0
        self._aim_last_error_x = 0.0
        self._aim_last_error_y = 0.0
        self._aim_derivative_x = 0.0
        self._aim_derivative_y = 0.0
        self._aim_residual_x = 0.0
        self._aim_residual_y = 0.0
        self._aim_last_out_x = 0.0
        self._aim_last_out_y = 0.0

        if not self.enabled_requested:
            self.error = "disabled"
            return
        if ScreenCapture is None:
            self.error = f"capture import failed: {_CAPTURE_MODULE_ERR or 'ScreenCapture unavailable'}"
            return
        if ONNXInfer is None:
            self.error = f"infer import failed: {_INFER_MODULE_ERR or 'ONNXInfer unavailable'}"
            return

        resolved_model_path = self.model_path
        if not os.path.isabs(resolved_model_path):
            resolved_model_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), resolved_model_path)
        resolved_model_path = os.path.abspath(resolved_model_path)
        self.model_path = resolved_model_path
        if not os.path.exists(self.model_path):
            self.error = f"combat model not found: {self.model_path}"
            return

        try:
            self.infer = ONNXInfer(
                model_path=self.model_path,
                size=self.region_size,
                selected_classes=self.target_class_ids,
                infer_mode=self.infer_mode,
            )
            self.enabled = True
            self.error = ""
        except Exception as exc:
            self.error = str(exc)
            self.close()

    def _ensure_capture(self):
        if self.capture is not None:
            return self.capture
        if ScreenCapture is None:
            raise RuntimeError(f"capture import failed: {_CAPTURE_MODULE_ERR or 'ScreenCapture unavailable'}")
        self.capture = ScreenCapture(
            size=self.region_size,
            monitor_idx=self.monitor_idx,
            hwnd=None,
            use_window_full=bool(self.use_window_full),
        )
        return self.capture

    def close(self):
        if self.capture is not None:
            try:
                self.capture.close()
            except Exception:
                pass
            self.capture = None
        self.infer = None
        self.enabled = False if self.error else self.enabled

    def _build_status_preview(self, lines, width=960, height=540):
        canvas = np.zeros((int(height), int(width), 3), dtype=np.uint8)
        y = 48
        for line in lines:
            cv2.putText(
                canvas,
                str(line),
                (24, y),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.8,
                (0, 220, 255),
                2,
                cv2.LINE_AA,
            )
            y += 34
        return canvas

    def _resize_preview(self, image):
        if image is None:
            return None
        h, w = image.shape[:2]
        max_w = int(max(320, AUTO_COMBAT_PREVIEW_MAX_WIDTH))
        max_h = int(max(240, AUTO_COMBAT_PREVIEW_MAX_HEIGHT))
        scale = min(max_w / float(max(1, w)), max_h / float(max(1, h)), 1.0)
        if scale >= 0.999:
            return image
        new_w = max(1, int(round(w * scale)))
        new_h = max(1, int(round(h * scale)))
        return cv2.resize(image, (new_w, new_h), interpolation=cv2.INTER_AREA)

    def _update_preview(self, frame=None, dets=None, target=None, state=None, infer_ms=0.0):
        if not AUTO_COMBAT_PREVIEW_ENABLED:
            self.last_preview_frame = None
            return

        state = state or self.last_state
        if frame is None:
            lines = [
                f"COMBAT {'ON' if self.enabled else 'OFF'}",
                f"mode={self.infer_mode} allow_fire={'Y' if state.get('allow_fire') else 'N'}",
                f"error={state.get('error') or '-'}",
            ]
            self.last_preview_frame = self._build_status_preview(lines)
            return

        vis = frame.copy()
        frame_h, frame_w = vis.shape[:2]
        center_x = int(frame_w * 0.5)
        center_y = int(frame_h * 0.5)
        cv2.drawMarker(vis, (center_x, center_y), (255, 255, 255), cv2.MARKER_CROSS, 28, 2, cv2.LINE_AA)

        infer_size = int(self.infer.size) if self.infer is not None else max(1, int(self.region_size))
        scale_x = float(frame_w) / max(1.0, float(infer_size))
        scale_y = float(frame_h) / max(1.0, float(infer_size))

        det_count = 0
        if dets is not None:
            for det in dets:
                if len(det) < 6:
                    continue
                x1, y1, x2, y2, conf, class_id = [float(v) for v in det[:6]]
                sx1 = int(round(x1 * scale_x))
                sy1 = int(round(y1 * scale_y))
                sx2 = int(round(x2 * scale_x))
                sy2 = int(round(y2 * scale_y))
                sx1 = int(np.clip(sx1, 0, frame_w - 1))
                sy1 = int(np.clip(sy1, 0, frame_h - 1))
                sx2 = int(np.clip(sx2, 0, frame_w - 1))
                sy2 = int(np.clip(sy2, 0, frame_h - 1))
                if sx2 <= sx1 or sy2 <= sy1:
                    continue
                det_count += 1
                cls_name = self.infer.get_class_name(int(round(class_id))) if self.infer is not None else str(int(round(class_id)))
                cv2.rectangle(vis, (sx1, sy1), (sx2, sy2), (0, 165, 255), 2, cv2.LINE_AA)
                cv2.putText(
                    vis,
                    f"{cls_name} {float(conf):.2f}",
                    (sx1, max(18, sy1 - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.55,
                    (0, 165, 255),
                    2,
                    cv2.LINE_AA,
                )

        if target is not None:
            tx1, ty1, tx2, ty2 = [int(round(v)) for v in target.get("box", (0, 0, 0, 0))]
            tx1 = int(np.clip(tx1, 0, frame_w - 1))
            ty1 = int(np.clip(ty1, 0, frame_h - 1))
            tx2 = int(np.clip(tx2, 0, frame_w - 1))
            ty2 = int(np.clip(ty2, 0, frame_h - 1))
            if tx2 > tx1 and ty2 > ty1:
                cv2.rectangle(vis, (tx1, ty1), (tx2, ty2), (0, 255, 0), 3, cv2.LINE_AA)
            tcx = int(round(float(target["center"][0])))
            tcy = int(round(float(target["center"][1])))
            cv2.drawMarker(vis, (tcx, tcy), (0, 255, 0), cv2.MARKER_CROSS, 26, 2, cv2.LINE_AA)
            cv2.line(vis, (center_x, center_y), (tcx, tcy), (0, 255, 0), 1, cv2.LINE_AA)

        lines = [
            f"COMBAT {'FIRE' if state.get('fired') else ('TRACK' if state.get('enemy_found') else 'IDLE')} allow_fire={'Y' if state.get('allow_fire') else 'N'}",
            f"mode={self.infer_mode} frame={frame_w}x{frame_h} infer={infer_size} dets={det_count} infer_ms={float(infer_ms):.1f}",
            f"cls={state.get('target_class_name') or '-'} conf={float(state.get('target_conf', 0.0)):.2f} aim=({int(state.get('aim_dx', 0))},{int(state.get('aim_dy', 0))})",
            f"err={state.get('error') or '-'}",
        ]
        y = 28
        for line in lines:
            cv2.putText(
                vis,
                line,
                (12, y),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (255, 255, 255),
                2,
                cv2.LINE_AA,
            )
            y += 28

        self.last_preview_frame = self._resize_preview(vis)

    def get_preview_frame(self):
        return None if self.last_preview_frame is None else self.last_preview_frame.copy()

    @staticmethod
    def _left_click():
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(float(AUTO_COMBAT_CLICK_HOLD_SEC))
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)

    @staticmethod
    def _clamp(value, lo, hi):
        return max(lo, min(hi, float(value)))

    @staticmethod
    def _sign(value):
        return 1 if value > 0 else (-1 if value < 0 else 0)

    def _decay_aim_controller(self, factor=0.5, clear_integral=False):
        factor = float(np.clip(factor, 0.0, 1.0))
        self._smoothed_aim_dx *= factor
        self._smoothed_aim_dy *= factor
        self._prev_aim_dx_cmd *= factor
        self._prev_aim_dy_cmd *= factor
        self._aim_derivative_x *= factor
        self._aim_derivative_y *= factor
        self._aim_last_out_x *= factor
        self._aim_last_out_y *= factor
        self._aim_residual_x *= factor
        self._aim_residual_y *= factor
        if clear_integral:
            self._aim_integral_x = 0.0
            self._aim_integral_y = 0.0
        else:
            self._aim_integral_x *= factor
            self._aim_integral_y *= factor

    def _aim_controller_step(self, err_x, err_y, max_step=None, cap_scale=1.0):
        err_x = float(err_x)
        err_y = float(err_y)
        err_mag = float(np.hypot(err_x, err_y))
        deadzone = float(max(0.0, AUTO_COMBAT_AIM_DEADZONE_PX))
        close_radius = float(max(deadzone + 4.0, AUTO_COMBAT_CLOSE_RADIUS_PX))
        close_mode = bool(err_mag <= close_radius)
        near_deadzone = float(max(deadzone, AUTO_COMBAT_CENTER_DEADZONE_PX)) if close_mode else deadzone

        if abs(err_x) <= near_deadzone and abs(err_y) <= near_deadzone:
            self._decay_aim_controller(factor=0.45, clear_integral=False)
            self._aim_last_error_x = err_x
            self._aim_last_error_y = err_y
            return 0, 0, err_mag

        zero_damp = float(np.clip(AUTO_COMBAT_ZERO_CROSS_DAMP, 0.0, 1.0))
        if err_x * self._aim_last_error_x < 0.0:
            self._aim_integral_x *= zero_damp
            self._aim_derivative_x *= zero_damp
            self._aim_last_out_x *= zero_damp
            self._aim_residual_x = 0.0
        if err_y * self._aim_last_error_y < 0.0:
            self._aim_integral_y *= zero_damp
            self._aim_derivative_y *= zero_damp
            self._aim_last_out_y *= zero_damp
            self._aim_residual_y = 0.0

        integral_limit = float(max(1.0, AUTO_COMBAT_MAX_MOUSE_STEP * 1.25))
        self._aim_integral_x = self._clamp(self._aim_integral_x + err_x, -integral_limit, integral_limit)
        self._aim_integral_y = self._clamp(self._aim_integral_y + err_y, -integral_limit, integral_limit)

        deriv_alpha = float(np.clip(AUTO_COMBAT_DERIVATIVE_ALPHA, 0.05, 1.0))
        raw_dx = err_x - self._aim_last_error_x
        raw_dy = err_y - self._aim_last_error_y
        self._aim_derivative_x = (self._aim_derivative_x * (1.0 - deriv_alpha)) + (raw_dx * deriv_alpha)
        self._aim_derivative_y = (self._aim_derivative_y * (1.0 - deriv_alpha)) + (raw_dy * deriv_alpha)
        self._aim_last_error_x = err_x
        self._aim_last_error_y = err_y

        out_x = (float(AUTO_COMBAT_MOVE_SCALE_X) * err_x) + (0.010 * self._aim_integral_x) + (0.085 * self._aim_derivative_x)
        out_y = (float(AUTO_COMBAT_MOVE_SCALE_Y) * err_y) + (0.008 * self._aim_integral_y) + (0.080 * self._aim_derivative_y)

        if close_mode:
            close_gain = float(np.clip(AUTO_COMBAT_CLOSE_GAIN_SCALE, 0.10, 1.20))
            out_x *= close_gain
            out_y *= close_gain
            ax = abs(err_x)
            ay = abs(err_y)
            axis_lock_ratio = float(max(1.0, AUTO_COMBAT_AXIS_LOCK_RATIO))
            axis_lock_scale = float(np.clip(AUTO_COMBAT_AXIS_LOCK_SCALE, 0.0, 1.0))
            if ax > ay * axis_lock_ratio:
                out_y *= axis_lock_scale
            elif ay > ax * axis_lock_ratio:
                out_x *= axis_lock_scale
        elif err_mag > 90.0:
            out_x *= 1.08
            out_y *= 1.08

        cap = float(max(8, AUTO_COMBAT_MAX_MOUSE_STEP if max_step is None else max_step)) * float(max(0.2, cap_scale))
        if err_mag < 12.0:
            cap *= 0.55
        elif err_mag > 120.0:
            cap *= 1.18

        out_x = self._clamp(out_x, -cap, cap)
        out_y = self._clamp(out_y, -cap, cap)

        slew = float(max(0.2, AUTO_COMBAT_OUTPUT_SLEW)) * (1.25 if err_mag > 90.0 else 1.0)
        out_x = self._clamp(out_x, self._aim_last_out_x - slew, self._aim_last_out_x + slew)
        out_y = self._clamp(out_y, self._aim_last_out_y - slew, self._aim_last_out_y + slew)

        output_alpha = float(np.clip(AUTO_COMBAT_OUTPUT_ALPHA, 0.05, 1.0))
        out_x = (self._aim_last_out_x * (1.0 - output_alpha)) + (out_x * output_alpha)
        out_y = (self._aim_last_out_y * (1.0 - output_alpha)) + (out_y * output_alpha)
        self._aim_last_out_x = out_x
        self._aim_last_out_y = out_y

        self._smoothed_aim_dx = ((1.0 - float(np.clip(AUTO_COMBAT_AIM_SMOOTH_ALPHA, 0.05, 1.0))) * self._smoothed_aim_dx) + (float(np.clip(AUTO_COMBAT_AIM_SMOOTH_ALPHA, 0.05, 1.0)) * out_x)
        self._smoothed_aim_dy = ((1.0 - float(np.clip(AUTO_COMBAT_AIM_SMOOTH_ALPHA, 0.05, 1.0))) * self._smoothed_aim_dy) + (float(np.clip(AUTO_COMBAT_AIM_SMOOTH_ALPHA, 0.05, 1.0)) * out_y)

        accel_limit = float(max(2, AUTO_COMBAT_AIM_ACCEL_LIMIT))
        dx_float = self._clamp(self._smoothed_aim_dx, self._prev_aim_dx_cmd - accel_limit, self._prev_aim_dx_cmd + accel_limit)
        dy_float = self._clamp(self._smoothed_aim_dy, self._prev_aim_dy_cmd - accel_limit, self._prev_aim_dy_cmd + accel_limit)

        if abs(err_x) <= close_radius and self._sign(dx_float) != self._sign(err_x):
            dx_float = 0.0
        if abs(err_y) <= close_radius and self._sign(dy_float) != self._sign(err_y):
            dy_float = 0.0

        self._aim_residual_x += dx_float
        self._aim_residual_y += dy_float
        dx = int(round(self._aim_residual_x))
        dy = int(round(self._aim_residual_y))
        self._aim_residual_x -= dx
        self._aim_residual_y -= dy

        force_gate = max(float(near_deadzone), float(AUTO_COMBAT_FORCE_STEP_ERR_PX))
        if dx == 0 and abs(err_x) > force_gate:
            dx = self._sign(err_x)
        if dy == 0 and abs(err_y) > force_gate:
            dy = self._sign(err_y)

        dx = int(self._clamp(dx, -cap, cap))
        dy = int(self._clamp(dy, -cap, cap))
        self._prev_aim_dx_cmd = float(dx)
        self._prev_aim_dy_cmd = float(dy)
        return dx, dy, err_mag

    def _build_continuation_state(self, now_ts, frame, dets, state, infer_ms=0.0):
        if self._last_track_center is None or self._last_target_ts <= 0.0:
            return None
        age = float(now_ts - float(self._last_target_ts))
        max_age = float(max(AUTO_COMBAT_INTERFRAME_CONTINUE_SEC, AUTO_COMBAT_PREDICT_LOST_SEC))
        if age > max_age:
            return None

        frame_h, frame_w = frame.shape[:2]
        frame_cx = float(frame_w) * 0.5
        frame_cy = float(frame_h) * 0.5
        pred_cx = float(self._last_track_center[0]) + float(self._track_velocity[0]) * age
        pred_cy = float(self._last_track_center[1]) + float(self._track_velocity[1]) * age

        if self._last_target_box is not None:
            box_x1, box_y1, box_x2, box_y2 = [float(v) for v in self._last_target_box]
            box_h = max(1.0, float(box_y2 - box_y1))
            pred_cy = float(box_y1 + (box_h * float(AUTO_COMBAT_AIM_POINT_Y_RATIO))) + float(self._track_velocity[1]) * age

        pred_cx = float(np.clip(pred_cx, 0.0, float(frame_w - 1)))
        pred_cy = float(np.clip(pred_cy, 0.0, float(frame_h - 1)))
        err_x = float(pred_cx - frame_cx)
        err_y = float(pred_cy - frame_cy)
        dx, dy, _ = self._aim_controller_step(err_x, err_y, cap_scale=0.72)

        state["enemy_found"] = True
        state["aim_dx"] = int(dx)
        state["aim_dy"] = int(dy)
        state["target_conf"] = float(max(0.0, float(self.last_state.get("target_conf", 0.0)) * 0.985))
        state["target_class_id"] = self.last_state.get("target_class_id")
        state["target_class_name"] = self.last_state.get("target_class_name", "")
        state["box"] = self.last_state.get("box")
        state["continuation_move"] = True
        self._update_preview(frame=frame, dets=dets, target=None, state=state, infer_ms=infer_ms)
        self.last_state = state
        return state

    @staticmethod
    def _pick_target(dets, frame_shape, infer_size, lock_center=None, predicted_center=None, last_box=None):
        if dets is None or len(dets) == 0:
            return None
        frame_h, frame_w = int(frame_shape[0]), int(frame_shape[1])
        center_x = float(frame_w) * 0.5
        center_y = float(frame_h) * 0.5
        scale_x = float(frame_w) / max(1.0, float(infer_size))
        scale_y = float(frame_h) / max(1.0, float(infer_size))
        lock_center = None if lock_center is None else (float(lock_center[0]), float(lock_center[1]))
        predicted_center = None if predicted_center is None else (float(predicted_center[0]), float(predicted_center[1]))
        last_box = None if last_box is None else tuple(float(v) for v in last_box)

        best = None
        best_score = None
        for det in dets:
            x1, y1, x2, y2, conf, class_id = [float(v) for v in det[:6]]
            sx1 = x1 * scale_x
            sy1 = y1 * scale_y
            sx2 = x2 * scale_x
            sy2 = y2 * scale_y
            cx = (sx1 + sx2) * 0.5
            cy = (sy1 + sy2) * 0.5
            dist = float(np.hypot(cx - center_x, cy - center_y))
            box_w = max(1.0, float(sx2 - sx1))
            box_h = max(1.0, float(sy2 - sy1))
            area = max(1.0, box_w * box_h)

            score = dist - (float(conf) * 42.0) - min(180.0, area * 0.0025)
            if lock_center is not None:
                lock_dist = float(np.hypot(cx - lock_center[0], cy - lock_center[1]))
                score += (lock_dist * 0.95)
            if predicted_center is not None:
                pred_dist = float(np.hypot(cx - predicted_center[0], cy - predicted_center[1]))
                score += (pred_dist * 1.75)
            if last_box is not None:
                last_w = max(1.0, float(last_box[2] - last_box[0]))
                last_h = max(1.0, float(last_box[3] - last_box[1]))
                size_penalty = abs(box_w - last_w) * 0.22 + abs(box_h - last_h) * 0.18
                score += min(48.0, size_penalty)

            if best_score is None or score < best_score:
                best_score = score
                best = {
                    "box": (sx1, sy1, sx2, sy2),
                    "center": (cx, cy),
                    "conf": float(conf),
                    "class_id": int(round(class_id)),
                }
        return best


    def update(self, hwnd, allow_fire, frame=None):
        state = {
            "enabled": bool(self.enabled),
            "enemy_found": False,
            "fired": False,
            "aim_dx": 0,
            "aim_dy": 0,
            "target_conf": 0.0,
            "target_class_id": None,
            "target_class_name": "",
            "box": None,
            "frame_shape": None,
            "detect_count": 0,
            "infer_ms": 0.0,
            "allow_fire": bool(allow_fire),
            "fresh_infer": False,
            "fire_request": False,
            "continuation_move": False,
            "error": self.error,
        }
        if not self.enabled:
            self._update_preview(frame=None, state=state)
            self.last_state = state
            return state
        if not allow_fire:
            self._update_preview(frame=None, state=state)
            self.last_state = state
            return state

        if self.capture is not None and hasattr(self.capture, 'set_window_handle'):
            self.capture.set_window_handle(hwnd)

        now_ts = time.perf_counter()
        if (now_ts - float(self.last_infer_ts)) < float(AUTO_COMBAT_INFER_INTERVAL_SEC):
            last_state = dict(self.last_state)
            last_state["fired"] = False
            last_state["fresh_infer"] = False
            last_state["fire_request"] = False
            last_state["continuation_move"] = False
            if frame is None:
                capture = self._ensure_capture()
                if hasattr(capture, 'set_window_handle'):
                    capture.set_window_handle(hwnd)
                frame = capture.grab()
            else:
                frame = np.ascontiguousarray(frame)
            continued = self._build_continuation_state(now_ts, frame, None, last_state, infer_ms=float(self.last_state.get("infer_ms", 0.0)))
            if continued is not None:
                return continued
            return last_state

        self.last_infer_ts = now_ts
        infer_t0 = time.perf_counter()
        try:
            if frame is None:
                capture = self._ensure_capture()
                if hasattr(capture, 'set_window_handle'):
                    capture.set_window_handle(hwnd)
                frame = capture.grab()
            else:
                frame = np.ascontiguousarray(frame)
            outputs = self.infer.infer(frame)
            dets = self.infer.postprocess(outputs, conf=self.conf, iou=self.iou)
        except Exception as exc:
            state["error"] = str(exc)
            self.error = state["error"]
            self._update_preview(frame=None, state=state)
            self.last_state = state
            return state

        infer_ms = (time.perf_counter() - infer_t0) * 1000.0
        state["fresh_infer"] = True
        state["frame_shape"] = tuple(int(v) for v in frame.shape[:2])
        state["detect_count"] = int(len(dets) if dets is not None else 0)
        state["infer_ms"] = float(infer_ms)

        lock_center = None
        predicted_center = None
        if (
            self._lock_center is not None
            and ((now_ts - float(self._last_target_ts)) <= float(AUTO_COMBAT_TARGET_MEMORY_SEC))
        ):
            lock_center = self._lock_center
            if self._last_track_center is not None:
                lookahead = float(np.clip(AUTO_COMBAT_TRACK_PREDICT_SEC, 0.0, 0.20))
                pred_cx = float(self._last_track_center[0]) + float(self._track_velocity[0]) * lookahead
                pred_cy = float(self._last_track_center[1]) + float(self._track_velocity[1]) * lookahead
                predicted_center = (pred_cx, pred_cy)

        target = self._pick_target(
            dets,
            frame.shape[:2],
            self.infer.size,
            lock_center=lock_center,
            predicted_center=predicted_center,
            last_box=self._last_target_box,
        )

        if target is None:
            self._stable_fire_frames = 0
            continued = self._build_continuation_state(now_ts, frame, dets, state, infer_ms=infer_ms)
            if continued is not None:
                return continued

            self._lock_center = None
            self._last_target_box = None
            self._track_velocity = (float(self._track_velocity[0]) * 0.45, float(self._track_velocity[1]) * 0.45)
            self._decay_aim_controller(factor=0.40, clear_integral=False)
            self._update_preview(frame=frame, dets=dets, target=None, state=state, infer_ms=infer_ms)
            self.last_state = state
            return state

        state["enemy_found"] = True
        state["target_conf"] = float(target["conf"])
        state["target_class_id"] = int(target["class_id"])
        state["target_class_name"] = self.infer.get_class_name(int(target["class_id"])) if self.infer is not None else ""
        state["box"] = tuple(float(v) for v in target["box"])

        frame_h, frame_w = frame.shape[:2]
        frame_cx = float(frame_w) * 0.5
        frame_cy = float(frame_h) * 0.5
        box_x1, box_y1, box_x2, box_y2 = [float(v) for v in target["box"]]
        box_w = max(1.0, float(box_x2 - box_x1))
        box_h = max(1.0, float(box_y2 - box_y1))
        target_cx = float(target["center"][0])
        target_cy = float(box_y1 + (box_h * float(AUTO_COMBAT_AIM_POINT_Y_RATIO)))

        dt_track = 0.0
        if self._last_track_center is not None and self._last_target_ts > 0.0:
            dt_track = max(0.001, min(0.20, float(now_ts - float(self._last_target_ts))))
            inst_vx = float((target_cx - float(self._last_track_center[0])) / dt_track)
            inst_vy = float((target_cy - float(self._last_track_center[1])) / dt_track)
            vmax = float(max(20.0, AUTO_COMBAT_TRACK_MAX_SPEED_PX))
            inst_vx = float(np.clip(inst_vx, -vmax, vmax))
            inst_vy = float(np.clip(inst_vy, -vmax, vmax))
            vel_alpha = float(np.clip(AUTO_COMBAT_TRACK_VEL_SMOOTH, 0.05, 0.95))
            self._track_velocity = (
                ((1.0 - vel_alpha) * float(self._track_velocity[0])) + (vel_alpha * inst_vx),
                ((1.0 - vel_alpha) * float(self._track_velocity[1])) + (vel_alpha * inst_vy),
            )
        else:
            self._track_velocity = (float(self._track_velocity[0]) * 0.5, float(self._track_velocity[1]) * 0.5)

        lookahead = float(np.clip(AUTO_COMBAT_TRACK_PREDICT_SEC, 0.0, 0.20))
        pred_off_x = float(np.clip(float(self._track_velocity[0]) * lookahead, -max(16.0, box_w * 0.80), max(16.0, box_w * 0.80)))
        pred_off_y = float(np.clip(float(self._track_velocity[1]) * lookahead, -max(12.0, box_h * 0.35), max(12.0, box_h * 0.35)))
        aim_cx = float(np.clip(target_cx + pred_off_x, 0.0, float(frame_w - 1)))
        aim_cy = float(np.clip(target_cy + pred_off_y, 0.0, float(frame_h - 1)))

        self._lock_center = (target_cx, target_cy)
        self._last_track_center = (target_cx, target_cy)
        self._last_target_box = (box_x1, box_y1, box_x2, box_y2)
        self._last_target_ts = now_ts

        err_x = float(aim_cx - frame_cx)
        err_y = float(aim_cy - frame_cy)
        dynamic_max_step = int(max(12, min(int(AUTO_COMBAT_MAX_MOUSE_STEP), int(max(frame_w, frame_h) * 0.075))))
        dx, dy, err_mag = self._aim_controller_step(err_x, err_y, max_step=dynamic_max_step, cap_scale=1.0)
        state["aim_dx"] = int(dx)
        state["aim_dy"] = int(dy)

        fire_err_px = float(AUTO_COMBAT_FIRE_MAX_ERR_PX)
        can_fire_now = err_mag <= fire_err_px and abs(dx) <= max(4, int(fire_err_px * 0.90)) and abs(dy) <= max(4, int(fire_err_px * 0.90))
        if can_fire_now:
            self._stable_fire_frames += 1
        else:
            self._stable_fire_frames = 0
        if (
            self._stable_fire_frames >= int(max(1, AUTO_COMBAT_STABLE_FIRE_FRAMES))
            and AUTO_COMBAT_CLICK_AFTER_AIM
            and (now_ts - float(self.last_fire_ts)) >= float(AUTO_COMBAT_FIRE_COOLDOWN_SEC)
        ):
            state["fire_request"] = True
            self.last_fire_ts = now_ts
            self._stable_fire_frames = 0

        self._update_preview(frame=frame, dets=dets, target=target, state=state, infer_ms=infer_ms)
        self.last_state = state
        return state


def _build_astar_projector(astar_map_path, route_source_path, route_binarize_threshold, template_shape):
    route_src_exists = bool(route_source_path) and os.path.exists(route_source_path)
    binary_exists = bool(astar_map_path) and os.path.exists(astar_map_path)

    prepared_map = None
    if route_src_exists:
        prepared_map = preprocess_route_binary_map(
            source_path=route_source_path,
            output_path=astar_map_path,
            threshold=route_binarize_threshold,
        )
        if prepared_map is not None:
            astar_map_path = prepared_map
            binary_exists = True
    elif not binary_exists:
        return NullAStarProjector("route map missing"), None

    if (not astar_map_path) or (not os.path.exists(astar_map_path)):
        return NullAStarProjector("route map missing"), None

    return AStarRouteProjector(
        grid_map_path=astar_map_path,
        template_shape=template_shape,
    ), astar_map_path
