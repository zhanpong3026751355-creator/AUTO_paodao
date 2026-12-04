# -*- coding: utf-8 -*-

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
            "error": "",
        }
        self.last_preview_frame = None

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
    def _pick_target(dets, frame_shape, infer_size):
        if dets is None or len(dets) == 0:
            return None
        frame_h, frame_w = int(frame_shape[0]), int(frame_shape[1])
        center_x = float(frame_w) * 0.5
        center_y = float(frame_h) * 0.5
        scale_x = float(frame_w) / max(1.0, float(infer_size))
        scale_y = float(frame_h) / max(1.0, float(infer_size))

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
            area = max(1.0, float((sx2 - sx1) * (sy2 - sy1)))
            score = dist - (float(conf) * 42.0) - min(180.0, area * 0.0025)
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
        target = self._pick_target(dets, frame.shape[:2], self.infer.size)
        if target is None:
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
        target_cx = float(target["center"][0])
        target_cy = float(target["center"][1])
        err_x = float(target_cx - frame_cx)
        err_y = float(target_cy - frame_cy)

        deadzone = float(max(0, AUTO_COMBAT_AIM_DEADZONE_PX))
        if abs(err_x) <= deadzone:
            err_x = 0.0
        if abs(err_y) <= deadzone:
            err_y = 0.0

        err_mag = float(np.hypot(err_x, err_y))
        dynamic_gain_x = float(AUTO_COMBAT_MOVE_SCALE_X) * (1.0 + min(1.6, err_mag / max(80.0, float(frame_w) * 0.18)))
        dynamic_gain_y = float(AUTO_COMBAT_MOVE_SCALE_Y) * (1.0 + min(1.4, err_mag / max(80.0, float(frame_h) * 0.22)))
        dynamic_max_step = int(max(int(AUTO_COMBAT_MAX_MOUSE_STEP), min(420, int(max(frame_w, frame_h) * 0.22))))

        dx = int(np.clip(np.round(err_x * dynamic_gain_x), -dynamic_max_step, dynamic_max_step))
        dy = int(np.clip(np.round(err_y * dynamic_gain_y), -dynamic_max_step, dynamic_max_step))
        state["aim_dx"] = int(dx)
        state["aim_dy"] = int(dy)

        if AUTO_COMBAT_CLICK_AFTER_AIM and (now_ts - float(self.last_fire_ts)) >= float(AUTO_COMBAT_FIRE_COOLDOWN_SEC):
            state["fire_request"] = True
            self.last_fire_ts = now_ts

        self._update_preview(frame=frame, dets=dets, target=target, state=state, infer_ms=infer_ms)
        self.last_state = state
        return state
