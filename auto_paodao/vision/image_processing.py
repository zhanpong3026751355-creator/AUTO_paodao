# -*- coding: utf-8 -*-

import heapq
import importlib.util
import math
import os
import time
from collections import deque

import cv2
from auto_paodao.vision.image_io import imread, imwrite
import numpy as np
from PIL import Image

from auto_paodao import paths
from auto_paodao.config import *

def preprocess_route_binary_map(
    source_path=VISUAL_ASTAR_ROUTE_SOURCE,
    output_path=VISUAL_ASTAR_ROUTE_BINARY,
    threshold=VISUAL_ASTAR_BIN_THRESHOLD,
):
    src = os.path.abspath(source_path)
    dst = os.path.abspath(output_path)
    if not os.path.exists(src):
        if os.path.exists(dst):
            print(f"[WARN] route source missing, use existing binary map: {dst}")
            return dst
        print(f"[ERROR] route source missing: {src}")
        return None

    try:
        image = Image.open(src).convert("L")
        binary_image = image.point(lambda p: 255 if p > int(threshold) else 0)
        binary_image.save(dst)
        print(
            "[INFO] route binary generated: "
            f"{os.path.basename(src)} -> {os.path.basename(dst)}, "
            f"threshold={int(threshold)}"
        )
        return dst
    except Exception as exc:
        print(f"[ERROR] route binarization failed: {exc}")
        if os.path.exists(dst):
            print(f"[WARN] fallback to existing binary map: {dst}")
            return dst
        return None


def build_minimap_circle_mask(
    minimap_bgr,
    center=None,
    radius=None,
    radius_ratio=MINIMAP_CIRCLE_RADIUS_RATIO,
    shrink_px=MINIMAP_CIRCLE_SHRINK_PX,
):
    h, w = minimap_bgr.shape[:2]
    if center is None:
        cx, cy = (w // 2, h // 2)
    else:
        cx, cy = int(center[0]), int(center[1])

    if radius is None:
        radius = int(min(h, w) * float(radius_ratio))
    radius = int(radius) - int(shrink_px)
    radius = max(5, radius)
    radius = min(radius, cx, cy, w - cx - 1, h - cy - 1)
    radius = max(5, radius)

    mask = np.zeros((h, w), dtype=np.uint8)
    cv2.circle(mask, (cx, cy), radius, 255, -1, cv2.LINE_AA)
    return mask, (cx, cy), radius


def build_minimap_match_mask(
    minimap_bgr,
    circle_mask=None,
    center=None,
    radius=None,
):
    h, w = minimap_bgr.shape[:2]
    if not bool(MINIMAP_MATCH_MASK_ENABLED):
        if circle_mask is None:
            return None
        return np.ascontiguousarray(circle_mask, dtype=np.uint8)

    if center is None:
        cx, cy = (w // 2, h // 2)
    else:
        cx, cy = int(center[0]), int(center[1])

    if radius is None:
        if circle_mask is not None and int(cv2.countNonZero(circle_mask)) >= 16:
            x, y, bw, bh = cv2.boundingRect((circle_mask > 0).astype(np.uint8))
            radius = min(bw, bh) // 2
        else:
            radius = int(min(h, w) * float(MINIMAP_CIRCLE_RADIUS_RATIO))

    valid = np.zeros((h, w), dtype=np.uint8)
    inner_radius = int(radius) - int(max(0, MINIMAP_MATCH_MASK_INNER_SHRINK_PX))
    inner_radius = max(5, inner_radius)
    cv2.circle(valid, (cx, cy), inner_radius, 255, -1, cv2.LINE_AA)

    if circle_mask is not None:
        base_mask = circle_mask
        if base_mask.dtype != np.uint8:
            base_mask = (base_mask > 0).astype(np.uint8) * 255
        valid = cv2.bitwise_and(valid, base_mask)

    invalid = np.zeros((h, w), dtype=np.uint8)
    center_icon_radius = int(max(0, MINIMAP_MATCH_MASK_CENTER_ICON_RADIUS_PX))
    if center_icon_radius > 0:
        cv2.circle(invalid, (cx, cy), center_icon_radius, 255, -1, cv2.LINE_AA)

    if bool(MINIMAP_MATCH_MASK_REMOVE_UI_OVERLAY):
        hsv = cv2.cvtColor(minimap_bgr, cv2.COLOR_BGR2HSV)
        colored_ui = cv2.inRange(hsv, (0, 70, 70), (179, 255, 255))
        bright_ui = cv2.inRange(hsv, (0, 0, 185), (179, 70, 255))
        overlay = cv2.bitwise_or(colored_ui, bright_ui)
        overlay = cv2.bitwise_and(overlay, valid)

        contours, _ = cv2.findContours(overlay, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        min_area = float(max(0, MINIMAP_MATCH_MASK_UI_MIN_AREA))
        max_area = float(max(min_area, MINIMAP_MATCH_MASK_UI_MAX_AREA))
        for contour in contours:
            area = float(cv2.contourArea(contour))
            if area < min_area or area > max_area:
                continue
            x, y, bw, bh = cv2.boundingRect(contour)
            if bw <= 0 or bh <= 0:
                continue
            fill_ratio = area / max(1.0, float(bw * bh))
            long_side = max(bw, bh)
            short_side = max(1, min(bw, bh))
            aspect = float(long_side) / float(short_side)
            # UI glyphs/icons are usually small, bright/saturated, and compact or thin.
            if fill_ratio <= 0.90 and aspect <= 12.0:
                cv2.drawContours(invalid, [contour], -1, 255, -1, cv2.LINE_AA)

        dilate_px = int(max(0, MINIMAP_MATCH_MASK_UI_DILATE_PX))
        if dilate_px > 0 and int(cv2.countNonZero(invalid)) > 0:
            k = 2 * dilate_px + 1
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
            invalid = cv2.dilate(invalid, kernel, iterations=1)

    valid[invalid > 0] = 0
    if int(cv2.countNonZero(valid)) < 64:
        return np.ascontiguousarray(circle_mask, dtype=np.uint8) if circle_mask is not None else None
    return np.ascontiguousarray(valid, dtype=np.uint8)


def detect_minimap_circle(
    minimap_bgr,
    min_radius_ratio=MINIMAP_CIRCLE_RADIUS_MIN_RATIO,
    max_radius_ratio=MINIMAP_CIRCLE_RADIUS_MAX_RATIO,
):
    h, w = minimap_bgr.shape[:2]
    gray = cv2.cvtColor(minimap_bgr, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (7, 7), 1.5)

    min_r = int(min(h, w) * float(min_radius_ratio))
    max_r = int(min(h, w) * float(max_radius_ratio))
    min_r = max(10, min_r)
    max_r = max(min_r + 1, max_r)

    circles = cv2.HoughCircles(
        gray,
        cv2.HOUGH_GRADIENT,
        dp=1.2,
        minDist=min(h, w) // 2,
        param1=120,
        param2=28,
        minRadius=min_r,
        maxRadius=max_r,
    )
    if circles is None or len(circles) == 0:
        return None, None

    circles = np.round(circles[0]).astype(int)
    img_center = (w // 2, h // 2)

    def _score(c):
        cx, cy, r = int(c[0]), int(c[1]), int(c[2])
        dist = abs(cx - img_center[0]) + abs(cy - img_center[1])
        return dist - r * 0.35

    best = sorted(circles, key=_score)[0]
    return (int(best[0]), int(best[1])), int(best[2])


def detect_green_marker_center(
    minimap_bgr,
    valid_mask=None,
    lower_hsv=GREEN_MARKER_LOWER_HSV,
    upper_hsv=GREEN_MARKER_UPPER_HSV,
):
    hsv = cv2.cvtColor(minimap_bgr, cv2.COLOR_BGR2HSV)
    green_mask = cv2.inRange(
        hsv,
        np.array(lower_hsv, dtype=np.uint8),
        np.array(upper_hsv, dtype=np.uint8),
    )

    if valid_mask is not None:
        green_mask = cv2.bitwise_and(green_mask, valid_mask)

    kernel = np.ones((3, 3), np.uint8)
    green_mask = cv2.morphologyEx(green_mask, cv2.MORPH_OPEN, kernel, iterations=1)
    green_mask = cv2.morphologyEx(green_mask, cv2.MORPH_CLOSE, kernel, iterations=1)

    contours, _ = cv2.findContours(green_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None, green_mask

    h, w = minimap_bgr.shape[:2]
    center_ref = (w // 2, h // 2)
    best_score = None
    best_center = None

    for contour in contours:
        area = cv2.contourArea(contour)
        if area < GREEN_MARKER_MIN_AREA or area > GREEN_MARKER_MAX_AREA:
            continue
        moments = cv2.moments(contour)
        if moments["m00"] == 0:
            continue
        cx = int(moments["m10"] / moments["m00"])
        cy = int(moments["m01"] / moments["m00"])
        dist = float(np.hypot(cx - center_ref[0], cy - center_ref[1]))
        score = dist - min(80.0, area * 0.03)
        if best_score is None or score < best_score:
            best_score = score
            best_center = (cx, cy)

    return best_center, green_mask


def _wrap_radian(angle):
    return (float(angle) + np.pi) % (2.0 * np.pi) - np.pi


def _distance_pt(a, b):
    return float(np.hypot(float(a[0]) - float(b[0]), float(a[1]) - float(b[1])))


def _load_external_astar1():
    astar1_path = os.path.join(
        paths.TOOLS_DIR,
        "astar",
        "astar1.py",
    )
    if not os.path.exists(astar1_path):
        return None
    try:
        spec = importlib.util.spec_from_file_location("visual_astar1_ext", astar1_path)
        if spec is None or spec.loader is None:
            return None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception as exc:
        print(f"[WARN] astar1 module load failed: {exc}")
        return None


ASTAR1_EXT = _load_external_astar1()


def _astar1_angle_distance(current_xy, target_xy):
    cx, cy = float(current_xy[0]), float(current_xy[1])
    tx, ty = float(target_xy[0]), float(target_xy[1])

    if ASTAR1_EXT is not None:
        fn = getattr(ASTAR1_EXT, "calc_target_angle_distance", None)
        if callable(fn):
            try:
                angle, dist = fn((cx, cy), (tx, ty))
                return float(angle), float(dist)
            except Exception:
                pass

    dx = tx - cx
    dy = ty - cy
    angle = _vector_to_bearing_deg(dx, dy)
    dist = float(np.hypot(dx, dy))
    return angle, dist


def _normalize_angle_deg(angle_deg):
    return (float(angle_deg) + 360.0) % 360.0


def _vector_to_bearing_deg(dx, dy):
    return _normalize_angle_deg(math.degrees(math.atan2(dx, -dy)))


def _angle_delta_deg(a, b):
    return abs(((float(a) - float(b) + 180.0) % 360.0) - 180.0)


class CircularAngleSmoother:
    def __init__(self, window=ARROW_SMOOTH_WINDOW):
        self.window = max(1, int(window))
        self._angles = deque(maxlen=self.window)

    def update(self, angle_deg):
        self._angles.append(_normalize_angle_deg(angle_deg))
        sins = [math.sin(math.radians(a)) for a in self._angles]
        coss = [math.cos(math.radians(a)) for a in self._angles]
        mean_sin = float(np.mean(sins))
        mean_cos = float(np.mean(coss))
        return _normalize_angle_deg(math.degrees(math.atan2(mean_sin, mean_cos)))


class MinimapArrowDirectionDetector:
    def __init__(self):
        self.smoother = CircularAngleSmoother(window=ARROW_SMOOTH_WINDOW)

    def detect(self, minimap_bgr, valid_mask=None):
        hsv = cv2.cvtColor(minimap_bgr, cv2.COLOR_BGR2HSV)
        h, w = minimap_bgr.shape[:2]
        cx0, cy0 = (w // 2, h // 2)
        half = ARROW_CENTER_ROI_SIZE // 2
        x0 = max(0, cx0 - half)
        y0 = max(0, cy0 - half)
        x1 = min(w, cx0 + half)
        y1 = min(h, cy0 + half)
        roi_rect = (x0, y0, x1, y1)

        mask = cv2.inRange(hsv, ARROW_HSV_LOWER, ARROW_HSV_UPPER)
        roi_mask = np.zeros((h, w), dtype=np.uint8)
        roi_mask[y0:y1, x0:x1] = 255
        mask = cv2.bitwise_and(mask, roi_mask)
        if valid_mask is not None:
            mask = cv2.bitwise_and(mask, valid_mask)

        kernel = np.ones((3, 3), np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=1)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)

        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return None

        best = None
        best_score = None
        for contour in contours:
            area = cv2.contourArea(contour)
            if area < ARROW_AREA_MIN or area > ARROW_AREA_MAX:
                continue

            m = cv2.moments(contour)
            if m["m00"] == 0:
                continue
            cx = int(m["m10"] / m["m00"])
            cy = int(m["m01"] / m["m00"])
            if cx < x0 or cx >= x1 or cy < y0 or cy >= y1:
                continue

            dist_to_center = float(np.hypot(cx - cx0, cy - cy0))
            hull = cv2.convexHull(contour)
            if len(hull) < 3:
                continue
            hull_peri = cv2.arcLength(hull, True)
            approx = cv2.approxPolyDP(hull, 0.06 * hull_peri, True)
            if len(approx) < 3 or len(approx) > 8:
                continue
            tri_penalty = abs(len(approx) - 3)

            pts = approx.reshape(-1, 2)
            d2 = np.sum((pts - np.array([cx, cy])) ** 2, axis=1)
            tip = pts[int(np.argmax(d2))]
            tip_x, tip_y = int(tip[0]), int(tip[1])
            vec_len = float(np.hypot(tip_x - cx, tip_y - cy))
            if vec_len < 4:
                continue

            dist_values = np.sqrt(d2)
            tip_sharp = float(
                (np.max(dist_values) - np.median(dist_values))
                / max(np.max(dist_values), 1.0)
            )
            if tip_sharp < 0.16:
                continue

            score = (
                (area * 0.65)
                + (vec_len * 4.0)
                + (tip_sharp * 160.0)
                - (dist_to_center * 0.35)
                - (tri_penalty * 28.0)
            )
            if best_score is None or score > best_score:
                best_score = score
                best = {
                    "center": (cx, cy),
                    "tip": (tip_x, tip_y),
                    "contour": contour,
                    "mask": mask,
                    "roi_rect": roi_rect,
                }

        if best is None:
            return None

        dx = best["tip"][0] - best["center"][0]
        dy = best["tip"][1] - best["center"][1]
        raw_angle = _vector_to_bearing_deg(dx, dy)
        best["raw_angle"] = raw_angle
        best["angle"] = self.smoother.update(raw_angle)
        return best


class MatchStabilizer:
    def __init__(
        self,
        near_dist_px=MATCH_FILTER_NEAR_DIST_PX,
        switch_confirm_frames=MATCH_FILTER_SWITCH_CONFIRM_FRAMES,
        median_window=MATCH_FILTER_MEDIAN_WINDOW,
        hold_miss_frames=MATCH_FILTER_HOLD_MISS_FRAMES,
        min_inliers=MATCH_FILTER_MIN_INLIERS,
        min_good_matches=MATCH_FILTER_MIN_GOOD_MATCHES,
        min_inlier_ratio=MATCH_FILTER_MIN_INLIER_RATIO,
        max_jump_px=MATCH_FILTER_MAX_JUMP_PX,
        hold_last_on_miss=MATCH_FILTER_HOLD_LAST_ON_MISS,
        ema_alpha=MATCH_FILTER_EMA_ALPHA,
    ):
        self.near_dist_px = float(near_dist_px)
        self.switch_confirm_frames = int(max(1, switch_confirm_frames))
        self.median_window = int(max(1, median_window))
        self.hold_miss_frames = int(max(0, hold_miss_frames))
        self.min_inliers = int(max(0, min_inliers))
        self.min_good_matches = int(max(0, min_good_matches))
        self.min_inlier_ratio = float(max(0.0, min_inlier_ratio))
        self.max_jump_px = float(max(0.0, max_jump_px))
        self.hold_last_on_miss = bool(hold_last_on_miss)
        self.ema_alpha = float(np.clip(ema_alpha, 0.0, 1.0))

        self.stable_center = None
        self.ema_center = None
        self.stable_history = deque(maxlen=self.median_window)
        self.miss_frames = 0

        self.candidate_center = None
        self.candidate_history = deque(maxlen=self.median_window)
        self.candidate_count = 0

    @staticmethod
    def _dist(a, b):
        return float(np.hypot(a[0] - b[0], a[1] - b[1]))

    @staticmethod
    def _to_center(center):
        return int(center[0]), int(center[1])

    @staticmethod
    def _median_center(history):
        arr = np.array(history, dtype=np.float32)
        return int(np.median(arr[:, 0])), int(np.median(arr[:, 1]))

    def _output_center(self):
        if self.ema_center is not None:
            return int(round(float(self.ema_center[0]))), int(round(float(self.ema_center[1])))
        if self.stable_center is not None:
            return self.stable_center
        return None

    def _accept_center(self, center):
        center = self._to_center(center)
        if self.ema_center is None or self.ema_alpha >= 0.999:
            self.ema_center = np.array(center, dtype=np.float32)
        elif self.ema_alpha <= 0.001:
            pass
        else:
            cur = np.array(center, dtype=np.float32)
            self.ema_center = ((1.0 - self.ema_alpha) * self.ema_center) + (self.ema_alpha * cur)
        return self._output_center()

    def _is_strong_match(self, match):
        if not match.get("found"):
            return False
        good = int(match.get("good_matches", 0))
        inliers = int(match.get("inliers", 0))
        inlier_ratio = float(match.get("inlier_ratio", 0.0))
        if inliers < self.min_inliers:
            return False
        if good < self.min_good_matches:
            return False
        if inlier_ratio < self.min_inlier_ratio:
            return False
        return match.get("center") is not None

    def _clear_candidate(self):
        self.candidate_center = None
        self.candidate_history.clear()
        self.candidate_count = 0

    def _held_result(self, raw_match, state):
        raw_center = raw_match.get("center")
        center = self._output_center()
        if center is None:
            return None
        return {
            "found": True,
            "center": center,
            "state": state,
            "raw_center": raw_center,
            "raw_found": bool(raw_match.get("found")),
            "stale_frames": int(self.miss_frames),
            "inlier_ratio": float(raw_match.get("inlier_ratio", 0.0)),
        }

    def update(self, raw_match):
        raw_center = raw_match.get("center")

        if not self._is_strong_match(raw_match):
            self.miss_frames += 1
            if self.stable_center is not None and (
                self.hold_last_on_miss or self.miss_frames <= self.hold_miss_frames
            ):
                held = self._held_result(raw_match, "keep_last")
                if held is not None:
                    return held
            if not self.hold_last_on_miss:
                self.stable_center = None
                self.ema_center = None
                self.stable_history.clear()
            self._clear_candidate()
            return {
                "found": False,
                "center": None,
                "state": "lost",
                "raw_center": raw_center,
                "raw_found": bool(raw_match.get("found")),
                "stale_frames": int(self.miss_frames),
                "inlier_ratio": float(raw_match.get("inlier_ratio", 0.0)),
            }

        self.miss_frames = 0
        raw_center = self._to_center(raw_center)

        if self.stable_center is None:
            self.stable_center = raw_center
            self.stable_history.append(raw_center)
            center = self._accept_center(self.stable_center)
            self._clear_candidate()
            return {
                "found": True,
                "center": center,
                "state": "init_lock",
                "raw_center": raw_center,
                "raw_found": True,
                "stale_frames": 0,
                "inlier_ratio": float(raw_match.get("inlier_ratio", 0.0)),
            }

        dist_to_stable = self._dist(raw_center, self.stable_center)
        if self.max_jump_px > 0.0 and dist_to_stable > self.max_jump_px:
            self._clear_candidate()
            held = self._held_result(raw_match, "reject_max_jump")
            if held is not None:
                held["jump_px"] = float(dist_to_stable)
                return held

        if dist_to_stable <= self.near_dist_px:
            self.stable_history.append(raw_center)
            self.stable_center = self._median_center(self.stable_history)
            center = self._accept_center(self.stable_center)
            self._clear_candidate()
            return {
                "found": True,
                "center": center,
                "state": "stable_follow",
                "raw_center": raw_center,
                "raw_found": True,
                "stale_frames": 0,
                "inlier_ratio": float(raw_match.get("inlier_ratio", 0.0)),
            }

        if self.candidate_center is None:
            self.candidate_center = raw_center
            self.candidate_history.clear()
            self.candidate_history.append(raw_center)
            self.candidate_count = 1
        else:
            dist_to_candidate = self._dist(raw_center, self.candidate_center)
            if dist_to_candidate <= self.near_dist_px:
                self.candidate_history.append(raw_center)
                self.candidate_center = self._median_center(self.candidate_history)
                self.candidate_count += 1
            else:
                self.candidate_center = raw_center
                self.candidate_history.clear()
                self.candidate_history.append(raw_center)
                self.candidate_count = 1

        if self.candidate_count >= self.switch_confirm_frames:
            self.stable_center = self._median_center(self.candidate_history)
            self.stable_history.clear()
            self.stable_history.append(self.stable_center)
            center = self._accept_center(self.stable_center)
            self._clear_candidate()
            return {
                "found": True,
                "center": center,
                "state": "switch_lock",
                "raw_center": raw_center,
                "raw_found": True,
                "stale_frames": 0,
                "inlier_ratio": float(raw_match.get("inlier_ratio", 0.0)),
            }

        return {
            "found": True,
            "center": self._output_center(),
            "state": "reject_jump",
            "raw_center": raw_center,
            "raw_found": True,
            "stale_frames": 0,
            "inlier_ratio": float(raw_match.get("inlier_ratio", 0.0)),
        }


class SiftTemplateMatcher:
    def __init__(self, template_path, min_match_count=10, ratio=0.75):
        self.template_path = template_path
        self.min_match_count = int(min_match_count)
        self.ratio = float(ratio)

        self.template_bgr = imread(template_path)
        if self.template_bgr is None:
            raise ValueError(f"Template image read failed: {template_path}")
        self.template_gray = cv2.cvtColor(self.template_bgr, cv2.COLOR_BGR2GRAY)
        self._target_preprocess_enabled = bool(MINIMAP_SIFT_PREPROCESS_ENABLED)
        tile_grid = tuple(int(v) for v in MINIMAP_SIFT_CLAHE_TILE_GRID_SIZE)
        if len(tile_grid) != 2:
            tile_grid = (8, 8)
        tile_grid = (max(1, int(tile_grid[0])), max(1, int(tile_grid[1])))
        self._target_clahe = cv2.createCLAHE(
            clipLimit=max(0.1, float(MINIMAP_SIFT_CLAHE_CLIP_LIMIT)),
            tileGridSize=tile_grid,
        )
        self._target_sharpen_amount = float(np.clip(MINIMAP_SIFT_SHARPEN_AMOUNT, 0.0, 2.0))
        self._target_sharpen_sigma = max(0.1, float(MINIMAP_SIFT_SHARPEN_SIGMA))

        if not hasattr(cv2, "SIFT_create"):
            raise RuntimeError("Current OpenCV does not support SIFT (cv2.SIFT_create)")

        # ✅ 快速模式：限制特征数量
        self.fast_sift = cv2.SIFT_create(
            nfeatures=int(SIFT_NFEATURES),
            contrastThreshold=float(SIFT_CONTRAST_THRESHOLD),
            edgeThreshold=float(SIFT_EDGE_THRESHOLD),
            sigma=float(SIFT_SIGMA),
        )
        
        # ✅ 精确模式：限制特征数量（关键优化）
        self.exact_sift = cv2.SIFT_create(nfeatures=int(SIFT_EXACT_NFEATURES))

        self.kp_template_fast, self.des_template_fast = self.fast_sift.detectAndCompute(
            self.template_gray, None
        )
        self.kp_template_exact, self.des_template_exact = self.exact_sift.detectAndCompute(
            self.template_gray, None
        )
        if self.des_template_exact is None or len(self.kp_template_exact) < 4:
            raise ValueError(
                f"Template keypoints are too few: {len(self.kp_template_exact)} in {template_path}"
            )
        if self.des_template_fast is None or len(self.kp_template_fast) < 4:
            self.kp_template_fast = self.kp_template_exact
            self.des_template_fast = self.des_template_exact

        self.des_template_fast = np.ascontiguousarray(self.des_template_fast, dtype=np.float32)
        self.des_template_exact = np.ascontiguousarray(self.des_template_exact, dtype=np.float32)
        self.fast_flann = self._build_trained_flann(
            self.des_template_fast,
            trees=int(SIFT_FLANN_TREES),
            checks=int(SIFT_FLANN_CHECKS),
        )
        self.exact_flann = self._build_trained_flann(
            self.des_template_exact,
            trees=int(SIFT_EXACT_FLANN_TREES),
            checks=int(SIFT_EXACT_FLANN_CHECKS),
        )
        self._roi_flann_cache = {}
        self._roi_flann_cache_order = deque()

    @staticmethod
    def _build_trained_flann(train_descriptors, trees, checks):
        matcher = cv2.FlannBasedMatcher(
            dict(algorithm=1, trees=int(trees)),
            dict(checks=int(checks)),
        )
        matcher.add([np.ascontiguousarray(train_descriptors, dtype=np.float32)])
        matcher.train()
        return matcher

    def _normalize_template_roi(self, template_search_roi):
        if template_search_roi is None:
            return None
        try:
            x0, y0, x1, y1 = [int(round(float(v))) for v in template_search_roi]
        except Exception:
            return None

        tpl_h, tpl_w = self.template_gray.shape[:2]
        x0 = int(np.clip(x0, 0, tpl_w - 1))
        x1 = int(np.clip(x1, 0, tpl_w))
        y0 = int(np.clip(y0, 0, tpl_h - 1))
        y1 = int(np.clip(y1, 0, tpl_h))
        if (x1 - x0) < 8 or (y1 - y0) < 8:
            return None
        grid = int(max(1, MATCH_ROI_GRID_PX))
        if grid > 1:
            x0 = max(0, (x0 // grid) * grid)
            y0 = max(0, (y0 // grid) * grid)
            x1 = min(tpl_w, int(math.ceil(float(x1) / float(grid)) * grid))
            y1 = min(tpl_h, int(math.ceil(float(y1) / float(grid)) * grid))
        if (x1 - x0) < 8 or (y1 - y0) < 8:
            return None
        return (int(x0), int(y0), int(x1), int(y1))

    def _get_template_roi_flann(self, engine, template_search_roi, kp_template, des_template, trees, checks):
        roi = self._normalize_template_roi(template_search_roi)
        if roi is None:
            return None
        x0, y0, x1, y1 = roi
        key = (str(engine), x0, y0, x1, y1)
        cached = self._roi_flann_cache.get(key)
        if cached is not None:
            return cached

        indices = []
        for idx, kp in enumerate(kp_template):
            px, py = kp.pt
            if x0 <= px < x1 and y0 <= py < y1:
                indices.append(int(idx))

        min_kp = int(max(4, MATCH_ROI_MIN_KEYPOINTS, self.min_match_count))
        if len(indices) < min_kp:
            return {
                "roi": roi,
                "flann": None,
                "index_map": None,
                "keypoints": int(len(indices)),
            }

        index_map = np.array(indices, dtype=np.int32)
        roi_des = np.ascontiguousarray(des_template[index_map], dtype=np.float32)
        flann = self._build_trained_flann(roi_des, trees=trees, checks=checks)
        cached = {
            "roi": roi,
            "flann": flann,
            "index_map": index_map,
            "keypoints": int(len(index_map)),
        }
        self._roi_flann_cache[key] = cached
        self._roi_flann_cache_order.append(key)

        cache_size = int(max(1, MATCH_ROI_CACHE_SIZE))
        while len(self._roi_flann_cache_order) > cache_size:
            old_key = self._roi_flann_cache_order.popleft()
            if old_key != key:
                self._roi_flann_cache.pop(old_key, None)
        return cached

    @staticmethod
    def _empty_result(query_point=None, good_matches=0, inliers=0, extra=None):
        result = {
            "found": False,
            "corners": None,
            "center": None,
            "good_matches": int(good_matches),
            "inliers": int(inliers),
            "inlier_ratio": 0.0,
            "result_img": None,
            "query_point": query_point,
            "homography": None,
            "inverse_homography": None,
            "crop_offset": (0, 0),
            "target_shape": None,
            "scaled_shape": None,
            "target_scale": 1.0,
            "match_engine": "none",
            "target_preprocessed": False,
            "template_search_roi": None,
            "template_roi_used": False,
            "template_roi_keypoints": 0,
        }
        if extra:
            result.update(extra)
        return result

    @staticmethod
    def _crop_to_mask_bounds(target_bgr, target_mask):
        if target_mask is None:
            return target_bgr, target_mask, 0, 0
        try:
            if getattr(target_mask, "ndim", 0) != 2:
                return target_bgr, target_mask, 0, 0
            mask_for_cv = target_mask
            if target_mask.dtype != np.uint8:
                mask_for_cv = (target_mask > 0).astype(np.uint8)
            work_mask = mask_for_cv if mask_for_cv is not target_mask else target_mask
            if int(cv2.countNonZero(mask_for_cv)) < 16:
                return target_bgr, work_mask, 0, 0
            x, y, w, h = cv2.boundingRect(mask_for_cv)
        except Exception:
            return target_bgr, target_mask, 0, 0

        pad = int(max(0, SIFT_MASK_CROP_PAD))
        x0 = max(0, int(x) - pad)
        y0 = max(0, int(y) - pad)
        x1 = min(target_bgr.shape[1], int(x + w) + pad)
        y1 = min(target_bgr.shape[0], int(y + h) + pad)
        if (x1 - x0) < 24 or (y1 - y0) < 24:
            return target_bgr, work_mask, 0, 0
        return target_bgr[y0:y1, x0:x1], work_mask[y0:y1, x0:x1], int(x0), int(y0)

    def _preprocess_target_gray_for_sift(self, target_gray, work_mask=None):
        if not self._target_preprocess_enabled:
            return target_gray, False
        if target_gray is None or target_gray.size == 0:
            return target_gray, False

        gray = np.ascontiguousarray(target_gray, dtype=np.uint8)
        mask = None
        if work_mask is not None and getattr(work_mask, "shape", None) == gray.shape[:2]:
            mask = work_mask
            if mask.dtype != np.uint8:
                mask = (mask > 0).astype(np.uint8) * 255
            if int(cv2.countNonZero(mask)) < 16:
                mask = None

        clahe_input = gray
        if mask is not None:
            valid_pixels = mask > 0
            if np.any(valid_pixels):
                clahe_input = gray.copy()
                clahe_input[~valid_pixels] = int(np.median(gray[valid_pixels]))

        enhanced = self._target_clahe.apply(clahe_input)
        if self._target_sharpen_amount > 0:
            blurred = cv2.GaussianBlur(
                enhanced,
                (0, 0),
                sigmaX=self._target_sharpen_sigma,
                sigmaY=self._target_sharpen_sigma,
            )
            enhanced = cv2.addWeighted(
                enhanced,
                1.0 + self._target_sharpen_amount,
                blurred,
                -self._target_sharpen_amount,
                0,
            )

        if mask is not None:
            out = gray.copy()
            out[mask > 0] = enhanced[mask > 0]
            return out, True
        return enhanced, True

    def locate(self, target_bgr, target_mask=None, query_point=None, build_debug=False, template_search_roi=None):
        if target_bgr is None or target_bgr.size == 0:
            return self._empty_result(query_point=query_point)

        normalized_template_roi = self._normalize_template_roi(template_search_roi)
        template_roi_used = False
        template_roi_keypoints = 0
        exact_query_mode = bool(SIFT_QUERYPOINT_EXACT_MODE and (query_point is not None))

        if exact_query_mode:
            work_bgr = target_bgr
            work_mask = target_mask
            crop_offset_x = 0
            crop_offset_y = 0
            scale = 1.0

            work_bgr, work_mask, crop_offset_x, crop_offset_y = self._crop_to_mask_bounds(
                target_bgr,
                target_mask,
            )

            target_gray = cv2.cvtColor(work_bgr, cv2.COLOR_BGR2GRAY)
            sift = self.exact_sift
            flann = self.exact_flann
            kp_template = self.kp_template_exact
            des_template = self.des_template_exact
            flann_trees = int(SIFT_EXACT_FLANN_TREES)
            flann_checks = int(SIFT_EXACT_FLANN_CHECKS)
            ransac_thresh = float(SIFT_EXACT_RANSAC_REPROJ_THRESH)
            match_engine = "exact_query"
        else:
            work_bgr = target_bgr
            work_mask = target_mask
            crop_offset_x = 0
            crop_offset_y = 0

            if SIFT_MASK_CROP_ENABLED:
                work_bgr, work_mask, crop_offset_x, crop_offset_y = self._crop_to_mask_bounds(
                    target_bgr,
                    target_mask,
                )

            target_gray = cv2.cvtColor(work_bgr, cv2.COLOR_BGR2GRAY)
            scale = float(np.clip(SIFT_TARGET_DOWNSCALE, 0.5, 1.0))
            if scale < 0.999:
                scaled_w = max(32, int(round(target_gray.shape[1] * scale)))
                scaled_h = max(32, int(round(target_gray.shape[0] * scale)))
                target_gray = cv2.resize(target_gray, (scaled_w, scaled_h), interpolation=cv2.INTER_AREA)
                if work_mask is not None:
                    work_mask = cv2.resize(work_mask, (scaled_w, scaled_h), interpolation=cv2.INTER_NEAREST)

            sift = self.fast_sift
            flann = self.fast_flann
            kp_template = self.kp_template_fast
            des_template = self.des_template_fast
            flann_trees = int(SIFT_FLANN_TREES)
            flann_checks = int(SIFT_FLANN_CHECKS)
            ransac_thresh = float(SIFT_RANSAC_REPROJ_THRESH)
            match_engine = "fast"

        target_gray, target_preprocessed = self._preprocess_target_gray_for_sift(
            target_gray,
            work_mask,
        )
        kp_target, des_target = sift.detectAndCompute(target_gray, work_mask)
        if des_target is None or len(kp_target) < 4:
            return self._empty_result(
                query_point=query_point,
                extra={
                    "crop_offset": (crop_offset_x, crop_offset_y),
                    "target_shape": work_bgr.shape[:2],
                    "scaled_shape": target_gray.shape[:2],
                    "target_scale": scale,
                    "match_engine": match_engine,
                    "target_preprocessed": target_preprocessed,
                    "template_search_roi": normalized_template_roi,
                    "template_roi_used": template_roi_used,
                    "template_roi_keypoints": int(template_roi_keypoints),
                },
            )

        des_target = np.ascontiguousarray(des_target, dtype=np.float32)
        flann_for_match = flann
        train_index_map = None
        if bool(MATCH_ROI_ENABLED) and normalized_template_roi is not None:
            roi_pack = self._get_template_roi_flann(
                match_engine,
                normalized_template_roi,
                kp_template,
                des_template,
                trees=flann_trees,
                checks=flann_checks,
            )
            if roi_pack is not None:
                template_roi_keypoints = int(roi_pack.get("keypoints", 0))
                if roi_pack.get("flann") is not None and roi_pack.get("index_map") is not None:
                    flann_for_match = roi_pack["flann"]
                    train_index_map = roi_pack["index_map"]
                    template_roi_used = True
                else:
                    return self._empty_result(
                        query_point=query_point,
                        extra={
                            "crop_offset": (crop_offset_x, crop_offset_y),
                            "target_shape": work_bgr.shape[:2],
                            "scaled_shape": target_gray.shape[:2],
                            "target_scale": scale,
                            "match_engine": f"{match_engine}_roi_empty",
                            "target_preprocessed": target_preprocessed,
                            "template_search_roi": normalized_template_roi,
                            "template_roi_used": False,
                            "template_roi_keypoints": int(template_roi_keypoints),
                        },
                    )

        knn_matches = flann_for_match.knnMatch(des_target, k=2)
        good_matches = []
        for pair in knn_matches:
            if len(pair) < 2:
                continue
            m, n = pair
            if m.distance < self.ratio * n.distance:
                train_idx = int(m.trainIdx)
                if train_index_map is not None:
                    if train_idx < 0 or train_idx >= len(train_index_map):
                        continue
                    train_idx = int(train_index_map[train_idx])
                good_matches.append((int(m.queryIdx), train_idx, float(m.distance)))

        if len(good_matches) < self.min_match_count:
            return self._empty_result(
                query_point=query_point,
                good_matches=len(good_matches),
                extra={
                    "crop_offset": (crop_offset_x, crop_offset_y),
                    "target_shape": work_bgr.shape[:2],
                    "scaled_shape": target_gray.shape[:2],
                    "target_scale": scale,
                    "match_engine": match_engine,
                    "target_preprocessed": target_preprocessed,
                    "template_search_roi": normalized_template_roi,
                    "template_roi_used": template_roi_used,
                    "template_roi_keypoints": int(template_roi_keypoints),
                },
            )

        src_pts = np.float32([kp_target[m[0]].pt for m in good_matches]).reshape(-1, 1, 2)
        dst_pts = np.float32([kp_template[m[1]].pt for m in good_matches]).reshape(-1, 1, 2)

        # ✅ 方案3: RANSAC自适应阈值优化
        if exact_query_mode:
            adaptive_ransac_thresh = 3.5  # 精确模式更严格
        elif len(good_matches) > 30:
            adaptive_ransac_thresh = 6.0  # 高质量匹配，宽松阈值
        elif len(good_matches) > 15:
            adaptive_ransac_thresh = 4.5  # 中等匹配
        else:
            adaptive_ransac_thresh = 3.0  # 低质量，严格阈值
        
        final_ransac_thresh = adaptive_ransac_thresh if exact_query_mode else ransac_thresh

        homography, inlier_mask = cv2.findHomography(src_pts, dst_pts, cv2.RANSAC, final_ransac_thresh)
        if homography is None or inlier_mask is None:
            return self._empty_result(
                query_point=query_point,
                good_matches=len(good_matches),
                extra={
                    "crop_offset": (crop_offset_x, crop_offset_y),
                    "target_shape": work_bgr.shape[:2],
                    "scaled_shape": target_gray.shape[:2],
                    "target_scale": scale,
                    "match_engine": match_engine,
                    "target_preprocessed": target_preprocessed,
                    "template_search_roi": normalized_template_roi,
                    "template_roi_used": template_roi_used,
                    "template_roi_keypoints": int(template_roi_keypoints),
                },
            )

        scale_mat = np.array(
            [[float(scale), 0.0, 0.0], [0.0, float(scale), 0.0], [0.0, 0.0, 1.0]],
            dtype=np.float64,
        )
        crop_mat = np.array(
            [[1.0, 0.0, -float(crop_offset_x)], [0.0, 1.0, -float(crop_offset_y)], [0.0, 0.0, 1.0]],
            dtype=np.float64,
        )
        global_homography = np.asarray(homography, dtype=np.float64) @ scale_mat @ crop_mat

        full_h, full_w = target_bgr.shape[:2]
        target_corners = np.float32(
            [[0, 0], [full_w - 1, 0], [full_w - 1, full_h - 1], [0, full_h - 1]]
        ).reshape(-1, 1, 2)
        template_corners = cv2.perspectiveTransform(target_corners, global_homography)
        template_corners_int = np.int32(template_corners)

        fallback_center = (
            int(np.mean(template_corners[:, 0, 0])),
            int(np.mean(template_corners[:, 0, 1])),
        )
        if query_point is not None:
            query_pt = np.float32([[[float(query_point[0]), float(query_point[1])]]])
            projected = cv2.perspectiveTransform(query_pt, global_homography)[0][0]
            center = (int(projected[0]), int(projected[1]))
        else:
            center = fallback_center

        inliers = int(inlier_mask.ravel().sum())
        inlier_ratio = float(inliers) / max(1.0, float(len(good_matches)))
        try:
            inverse_homography = np.linalg.inv(global_homography)
        except np.linalg.LinAlgError:
            inverse_homography = None

        result_img = None
        if build_debug:
            result_img = self.template_bgr.copy()
            cv2.polylines(result_img, [template_corners_int], True, (0, 0, 255), 2, cv2.LINE_AA)
            cv2.drawMarker(result_img, center, (255, 0, 0), cv2.MARKER_CROSS, 20, 2)
            if normalized_template_roi is not None:
                rx0, ry0, rx1, ry1 = normalized_template_roi
                cv2.rectangle(
                    result_img,
                    (int(rx0), int(ry0)),
                    (int(rx1), int(ry1)),
                    (0, 255, 255),
                    2,
                    cv2.LINE_AA,
                )
            cv2.putText(
                result_img,
                f"{match_engine} good={len(good_matches)} inliers={inliers} ratio={inlier_ratio:.2f} scale={scale:.2f}",
                (10, 30),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (0, 255, 0),
                2,
                cv2.LINE_AA,
            )

        return {
            "found": True,
            "corners": template_corners_int,
            "center": center,
            "good_matches": len(good_matches),
            "inliers": inliers,
            "inlier_ratio": inlier_ratio,
            "result_img": result_img,
            "query_point": query_point,
            "fallback_center": fallback_center,
            "homography": global_homography,
            "inverse_homography": inverse_homography,
            "crop_offset": (crop_offset_x, crop_offset_y),
            "target_shape": work_bgr.shape[:2],
            "scaled_shape": target_gray.shape[:2],
            "target_scale": scale,
            "match_engine": match_engine,
            "target_preprocessed": target_preprocessed,
            "template_search_roi": normalized_template_roi,
            "template_roi_used": bool(template_roi_used),
            "template_roi_keypoints": int(template_roi_keypoints),
        }


def _build_cached_match(previous_match, query_point, template_bgr, build_debug=False):
    if previous_match is None:
        return None
    homography = previous_match.get("homography")
    if homography is None or query_point is None:
        return None
    try:
        query_pt = np.float32([[[float(query_point[0]), float(query_point[1])]]])
        projected = cv2.perspectiveTransform(query_pt, homography)[0][0]
        center = (int(projected[0]), int(projected[1]))
    except Exception:
        return None

    result_img = None
    if build_debug:
        result_img = template_bgr.copy()
        corners = previous_match.get("corners")
        if corners is not None:
            try:
                cv2.polylines(result_img, [np.int32(corners)], True, (0, 0, 255), 2, cv2.LINE_AA)
            except Exception:
                pass
        cv2.drawMarker(result_img, center, (255, 0, 0), cv2.MARKER_CROSS, 20, 2)
        cv2.putText(
            result_img,
            (
                f"exact_cache good={int(previous_match.get('good_matches', 0))} "
                f"inliers={int(previous_match.get('inliers', 0))} "
                f"ratio={float(previous_match.get('inlier_ratio', 0.0)):.2f}"
            ),
            (10, 30),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            (0, 255, 0),
            2,
            cv2.LINE_AA,
        )

    cached = dict(previous_match)
    cached.update(
        {
            "found": True,
            "center": center,
            "query_point": query_point,
            "result_img": result_img,
            "match_engine": "exact_cache",
            "target_scale": 1.0,
        }
    )
    return cached


class AStarRouteProjector:
    def __init__(self, grid_map_path, template_shape):
        self.grid_map_path = grid_map_path
        self.template_shape = template_shape
        self.walkable_mask = None
        self.obstacle_mask = None
        self.grid = None
        self.grid_w = 0
        self.grid_h = 0
        self.start_cell = None
        self.start_point = None
        self.goal_cell = None
        self.goal_point = None
        self.path_cells = None
        self.path_points = None
        self.follow_idx = 0
        self.last_plan_time = 0.0
        self.ready = False
        self.error = None
        self._load_grid_map()

    def _load_grid_map(self):
        img = imread(self.grid_map_path, cv2.IMREAD_UNCHANGED)
        if img is None:
            self.error = f"A* map image read failed: {self.grid_map_path}"
            return

        tpl_h, tpl_w = int(self.template_shape[0]), int(self.template_shape[1])
        if img.shape[0] != tpl_h or img.shape[1] != tpl_w:
            img = cv2.resize(img, (tpl_w, tpl_h), interpolation=cv2.INTER_LINEAR)

        if img.ndim == 2:
            gray = img
            alpha = None
        elif img.shape[2] == 4:
            gray = cv2.cvtColor(img[:, :, :3], cv2.COLOR_BGR2GRAY)
            alpha = img[:, :, 3]
        else:
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            alpha = None

        _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        if ASTAR_WHITE_IS_WALKABLE:
            walkable = otsu.copy()
        else:
            walkable = cv2.bitwise_not(otsu)
        if alpha is not None:
            _, alpha_mask = cv2.threshold(alpha, 16, 255, cv2.THRESH_BINARY)
            walkable = cv2.bitwise_and(walkable, alpha_mask)

        obstacle = cv2.bitwise_not(walkable)
        if ASTAR_OBSTACLE_INFLATE_PX > 0:
            k = ASTAR_OBSTACLE_INFLATE_PX * 2 + 1
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
            obstacle = cv2.dilate(obstacle, kernel, iterations=1)
        walkable = cv2.bitwise_not(obstacle)
        if int(ASTAR_WALKABLE_OPEN_KERNEL) >= 2:
            k_open = int(ASTAR_WALKABLE_OPEN_KERNEL)
            if (k_open % 2) == 0:
                k_open += 1
            walkable = cv2.morphologyEx(
                walkable,
                cv2.MORPH_OPEN,
                np.ones((k_open, k_open), np.uint8),
                iterations=1,
            )

        self.walkable_mask = walkable
        self.obstacle_mask = cv2.bitwise_not(walkable)
        grid_w = max(4, int(np.ceil(tpl_w / ASTAR_GRID_CELL_SIZE)))
        grid_h = max(4, int(np.ceil(tpl_h / ASTAR_GRID_CELL_SIZE)))
        pooled = cv2.resize(walkable, (grid_w, grid_h), interpolation=cv2.INTER_AREA)
        walkable_thresh = int(np.clip(round(255.0 * ASTAR_WALKABLE_MIN_RATIO), 1, 254))
        self.grid = pooled >= walkable_thresh
        self.grid_h, self.grid_w = self.grid.shape[:2]

        if int(np.count_nonzero(self.grid)) < 80:
            self.error = "A* walkable grid too sparse"
            return
        self.ready = True

    def _img_to_cell(self, point):
        x = int(np.clip(int(point[0]) // ASTAR_GRID_CELL_SIZE, 0, self.grid_w - 1))
        y = int(np.clip(int(point[1]) // ASTAR_GRID_CELL_SIZE, 0, self.grid_h - 1))
        return (x, y)

    def _cell_to_img(self, cell):
        x = int(cell[0] * ASTAR_GRID_CELL_SIZE + ASTAR_GRID_CELL_SIZE // 2)
        y = int(cell[1] * ASTAR_GRID_CELL_SIZE + ASTAR_GRID_CELL_SIZE // 2)
        x = int(np.clip(x, 0, self.template_shape[1] - 1))
        y = int(np.clip(y, 0, self.template_shape[0] - 1))
        return (x, y)

    @staticmethod
    def _dedup_points(points):
        if not points:
            return []
        out = [points[0]]
        for p in points[1:]:
            if int(p[0]) != int(out[-1][0]) or int(p[1]) != int(out[-1][1]):
                out.append(p)
        return out

    @staticmethod
    def _chaikin_once(points):
        if len(points) < 3:
            return points[:]
        arr = np.array(points, dtype=np.float32)
        out = [arr[0]]
        for i in range(len(arr) - 1):
            p = arr[i]
            q = arr[i + 1]
            out.append(0.75 * p + 0.25 * q)
            out.append(0.25 * p + 0.75 * q)
        out.append(arr[-1])
        return [(int(round(v[0])), int(round(v[1]))) for v in out]

    @staticmethod
    def _resample_polyline(points, step_px):
        if not points:
            return []
        if len(points) == 1:
            return [points[0]]
        arr = np.array(points, dtype=np.float32)
        dif = arr[1:] - arr[:-1]
        seg_len = np.sqrt(np.sum(dif * dif, axis=1))
        cum = np.concatenate(([0.0], np.cumsum(seg_len)))
        total = float(cum[-1])
        if total < 1e-3:
            return [points[0], points[-1]]

        step = float(max(1.0, step_px))
        samples = np.arange(0.0, total, step, dtype=np.float32).tolist()
        if not samples or (total - samples[-1]) > (0.35 * step):
            samples.append(total)
        elif samples[-1] != total:
            samples[-1] = total

        out = []
        j = 0
        for s in samples:
            while (j + 1) < len(cum) and cum[j + 1] < s:
                j += 1
            if (j + 1) >= len(cum):
                out.append((int(round(arr[-1, 0])), int(round(arr[-1, 1]))))
                continue
            a = cum[j]
            b = cum[j + 1]
            if (b - a) <= 1e-6:
                t = 0.0
            else:
                t = float((s - a) / (b - a))
            p = arr[j] * (1.0 - t) + arr[j + 1] * t
            out.append((int(round(p[0])), int(round(p[1]))))

        out = AStarRouteProjector._dedup_points(out)
        if len(out) < 2:
            out = [points[0], points[-1]]
        return out

    def _smooth_and_resample_path(self, points):
        pts = self._dedup_points(points)
        if len(pts) < 2:
            return pts
        for _ in range(int(max(0, ASTAR_PATH_SMOOTH_ITER))):
            pts = self._chaikin_once(pts)
            pts = self._dedup_points(pts)
            if len(pts) < 2:
                break
        pts = self._resample_polyline(pts, ASTAR_PATH_RESAMPLE_STEP_PX)
        return pts

    @staticmethod
    def _segment_projection_signed_dist(point, p0, p1):
        px, py = float(point[0]), float(point[1])
        x0, y0 = float(p0[0]), float(p0[1])
        x1, y1 = float(p1[0]), float(p1[1])
        vx = x1 - x0
        vy = y1 - y0
        vv = vx * vx + vy * vy
        if vv <= 1e-6:
            dx = px - x0
            dy = py - y0
            return 0.0, float(np.hypot(dx, dy)), (x0, y0)
        t = ((px - x0) * vx + (py - y0) * vy) / vv
        t_clamped = float(np.clip(t, 0.0, 1.0))
        cx = x0 + t_clamped * vx
        cy = y0 + t_clamped * vy
        dx = px - cx
        dy = py - cy
        dist = float(np.hypot(dx, dy))
        cross = vx * (py - y0) - vy * (px - x0)
        signed = dist if cross >= 0.0 else -dist
        return t_clamped, signed, (cx, cy)

    def _is_walkable(self, cell):
        x, y = int(cell[0]), int(cell[1])
        if x < 0 or x >= self.grid_w or y < 0 or y >= self.grid_h:
            return False
        return bool(self.grid[y, x])

    def _nearest_walkable(self, cell, max_radius=20):
        if self._is_walkable(cell):
            return cell
        cx, cy = int(cell[0]), int(cell[1])
        for r in range(1, int(max_radius) + 1):
            for dy in range(-r, r + 1):
                for dx in range(-r, r + 1):
                    if abs(dx) != r and abs(dy) != r:
                        continue
                    n = (cx + dx, cy + dy)
                    if self._is_walkable(n):
                        return n
        return None

    def set_goal(self, point):
        if not self.ready:
            return False
        cell = self._nearest_walkable(self._img_to_cell(point), max_radius=40)
        if cell is None:
            return False
        self.goal_cell = cell
        self.goal_point = self._cell_to_img(cell)
        self.path_cells = None
        self.path_points = None
        self.follow_idx = 0
        return True

    def set_start_and_goal(self, start_point, goal_point):
        if not self.ready:
            return False

        start_cell = self._nearest_walkable(self._img_to_cell(start_point), max_radius=40)
        goal_cell = self._nearest_walkable(self._img_to_cell(goal_point), max_radius=40)
        if start_cell is None or goal_cell is None:
            return False

        old_state = (
            self.start_cell,
            self.start_point,
            self.goal_cell,
            self.goal_point,
            self.path_cells,
            self.path_points,
            self.follow_idx,
        )

        self.start_cell = start_cell
        self.start_point = self._cell_to_img(start_cell)
        self.goal_cell = goal_cell
        self.goal_point = self._cell_to_img(goal_cell)
        self.path_cells = None
        self.path_points = None
        self.follow_idx = 0

        if self._plan_selected_path():
            return True

        (
            self.start_cell,
            self.start_point,
            self.goal_cell,
            self.goal_point,
            self.path_cells,
            self.path_points,
            self.follow_idx,
        ) = old_state
        return False

    def reset_goal(self):
        self.start_cell = None
        self.start_point = None
        self.goal_cell = None
        self.goal_point = None
        self.path_cells = None
        self.path_points = None
        self.follow_idx = 0

    def _plan_selected_path(self):
        self.path_cells = None
        self.path_points = None
        self.follow_idx = 0
        if self.start_cell is None or self.goal_cell is None:
            return False
        cells = self._a_star(self.start_cell, self.goal_cell)
        self.last_plan_time = time.time()
        if cells is None or len(cells) < 2:
            return False
        self.path_cells = cells
        raw_points = [self._cell_to_img(c) for c in cells]
        self.path_points = self._smooth_and_resample_path(raw_points)
        if self.path_points is None or len(self.path_points) < 2:
            return False
        return True

    def on_mouse(self, event, x, y, flags, param):
        if event == cv2.EVENT_LBUTTONDOWN:
            cell = self._nearest_walkable(self._img_to_cell((x, y)), max_radius=40)
            if cell is None:
                print("[A*] point select failed (no walkable cell nearby)")
                return

            if self.start_cell is None or (self.start_cell is not None and self.goal_cell is not None):
                self.start_cell = cell
                self.start_point = self._cell_to_img(cell)
                self.goal_cell = None
                self.goal_point = None
                self.path_cells = None
                self.path_points = None
                print(f"[A*] start set: {self.start_point}, now pick end point")
            else:
                self.goal_cell = cell
                self.goal_point = self._cell_to_img(cell)
                if self._plan_selected_path():
                    print(
                        f"[A*] end set: {self.goal_point}, "
                        f"path nodes={len(self.path_points)}"
                    )
                else:
                    print("[A*] path planning failed, repick end point")
                    self.goal_cell = None
                    self.goal_point = None
        elif event == cv2.EVENT_RBUTTONDOWN:
            self.reset_goal()
            print("[A*] start/end cleared")

    @staticmethod
    def _heuristic(a, b):
        dx = abs(int(a[0]) - int(b[0]))
        dy = abs(int(a[1]) - int(b[1]))
        diag = min(dx, dy)
        straight = max(dx, dy) - diag
        return 1.41421356 * diag + 1.0 * straight

    def _neighbors(self, cell):
        x, y = int(cell[0]), int(cell[1])
        for dx, dy, cost in (
            (1, 0, 1.0),
            (-1, 0, 1.0),
            (0, 1, 1.0),
            (0, -1, 1.0),
            (1, 1, 1.41421356),
            (-1, 1, 1.41421356),
            (1, -1, 1.41421356),
            (-1, -1, 1.41421356),
        ):
            nxt = (x + dx, y + dy)
            if not self._is_walkable(nxt):
                continue
            if dx != 0 and dy != 0:
                if (not self._is_walkable((x + dx, y))) or (not self._is_walkable((x, y + dy))):
                    continue
            yield nxt, cost

    def _reconstruct(self, came_from, current):
        out = [current]
        while current in came_from:
            current = came_from[current]
            out.append(current)
        out.reverse()
        return out

    def _a_star(self, start_cell, goal_cell):
        open_heap = []
        heapq.heappush(open_heap, (0.0, start_cell))
        came_from = {}
        g_score = {start_cell: 0.0}
        closed = set()

        while open_heap:
            _, current = heapq.heappop(open_heap)
            if current in closed:
                continue
            if current == goal_cell:
                return self._reconstruct(came_from, current)
            closed.add(current)

            for nxt, step_cost in self._neighbors(current):
                if nxt in closed:
                    continue
                tentative = g_score[current] + step_cost
                if tentative < g_score.get(nxt, 1e18):
                    came_from[nxt] = current
                    g_score[nxt] = tentative
                    f = tentative + self._heuristic(nxt, goal_cell)
                    heapq.heappush(open_heap, (f, nxt))
        return None

    def compute_guidance(self, current_pos, heading_deg=None):
        info = {
            "target": None,
            "goal": None,
            "distance_to_goal": None,
            "path_len": 0,
            "path_idx": None,
            "path_points": None,
            "heading_deg": heading_deg,
            "heading_error_to_path": None,
            "target_bearing": None,
            "target_distance": None,
            "path_heading_bearing": None,
            "cross_track_error": None,
            "closest_point": None,
        }
        if (not self.ready) or current_pos is None:
            return info

        if self.start_cell is None or self.goal_cell is None:
            return info
        if self.path_points is None or len(self.path_points) < 2:
            if not self._plan_selected_path():
                return info

        pts = self.path_points
        if not pts:
            return info
        self.follow_idx = int(np.clip(self.follow_idx, 0, len(pts) - 1))
        cur_arr = np.array(current_pos, dtype=np.float32)
        arr = np.array(pts, dtype=np.float32)
        d2 = np.sum((arr - cur_arr) ** 2, axis=1)

        if self.follow_idx <= 0:
            near_idx = int(np.argmin(d2))
            self.follow_idx = near_idx
        else:
            lo = max(0, self.follow_idx - ASTAR_PROGRESS_SEARCH_BACK)
            hi = min(len(pts), self.follow_idx + ASTAR_PROGRESS_SEARCH_AHEAD + 1)
            local = d2[lo:hi]
            if local.size == 0:
                near_idx = self.follow_idx
            else:
                near_idx = lo + int(np.argmin(local))
            max_jump = int(max(1, ASTAR_PROGRESS_MAX_JUMP))
            near_idx = min(near_idx, self.follow_idx + max_jump)
            self.follow_idx = max(self.follow_idx, near_idx)
            near_idx = self.follow_idx

        seg_i_a = int(np.clip(near_idx, 0, len(pts) - 2))
        seg_i_b = int(np.clip(max(0, near_idx - 1), 0, len(pts) - 2))
        seg_candidates = [seg_i_a] if seg_i_a == seg_i_b else [seg_i_b, seg_i_a]
        best_seg = seg_candidates[0]
        best_abs_signed = None
        best_signed = 0.0
        best_closest = None
        for si in seg_candidates:
            _, signed, closest = self._segment_projection_signed_dist(
                current_pos, pts[si], pts[si + 1]
            )
            cur_abs = abs(float(signed))
            if (best_abs_signed is None) or (cur_abs < best_abs_signed):
                best_abs_signed = cur_abs
                best_seg = si
                best_signed = float(signed)
                best_closest = closest

        p0 = pts[best_seg]
        p1 = pts[best_seg + 1]
        path_dx = float(p1[0] - p0[0])
        path_dy = float(p1[1] - p0[1])
        path_heading = _vector_to_bearing_deg(path_dx, path_dy)
        info["path_heading_bearing"] = path_heading
        info["cross_track_error"] = best_signed
        if best_closest is not None:
            info["closest_point"] = (int(round(best_closest[0])), int(round(best_closest[1])))

        goal = pts[-1]
        _, goal_dist = _astar1_angle_distance(current_pos, goal)

        deviation_px = abs(float(best_signed))
        lookahead_steps = ASTAR_LOOKAHEAD_STEPS
        if deviation_px >= 24.0:
            lookahead_steps = max(2, ASTAR_LOOKAHEAD_STEPS // 3)
        elif deviation_px >= 12.0:
            lookahead_steps = max(3, ASTAR_LOOKAHEAD_STEPS // 2)
        elif deviation_px <= 4.0:
            lookahead_steps = min(ASTAR_LOOKAHEAD_STEPS + 2, max(2, len(pts) - 1))
        if goal_dist <= float(ASTAR_FINAL_APPROACH_PX):
            target_idx = len(pts) - 1
            target = goal
            target_bearing, target_dist = _astar1_angle_distance(current_pos, target)
        else:
            target_idx = min(len(pts) - 1, near_idx + lookahead_steps)
            target = pts[target_idx]
            target_bearing, target_dist = _astar1_angle_distance(current_pos, target)
        info["target_bearing"] = target_bearing
        info["target_distance"] = target_dist
        if heading_deg is not None and goal_dist > float(ASTAR_FINAL_APPROACH_PX):
            heading_err = _angle_delta_deg(heading_deg, path_heading)
            info["heading_error_to_path"] = heading_err
            if heading_err > 110.0:
                target_idx = min(len(pts) - 1, near_idx + 1)
                target = pts[target_idx]
                target_bearing, target_dist = _astar1_angle_distance(current_pos, target)
                info["target_bearing"] = target_bearing
                info["target_distance"] = target_dist
            elif heading_err > 70.0:
                target_idx = min(len(pts) - 1, near_idx + 2)
                target = pts[target_idx]
                target_bearing, target_dist = _astar1_angle_distance(current_pos, target)
                info["target_bearing"] = target_bearing
                info["target_distance"] = target_dist
        info["target"] = target
        info["goal"] = goal
        info["distance_to_goal"] = goal_dist
        info["path_len"] = len(pts)
        info["path_idx"] = near_idx
        info["path_points"] = pts
        return info

    def draw_on(self, image, current_pos=None, guidance=None):
        if not self.ready:
            return image

        out = image
        overlay = out.copy()
        overlay[self.walkable_mask > 0] = (70, 135, 70)
        overlay[self.obstacle_mask > 0] = (30, 20, 80)
        cv2.addWeighted(
            overlay,
            ASTAR_OVERLAY_ALPHA,
            out,
            1.0 - ASTAR_OVERLAY_ALPHA,
            0,
            dst=out,
        )

        if self.path_points is not None and len(self.path_points) >= 2:
            path_arr = np.array(self.path_points, dtype=np.int32).reshape(-1, 1, 2)
            cv2.polylines(out, [path_arr], False, (0, 220, 255), 2, cv2.LINE_AA)

        if self.start_point is not None:
            cv2.circle(out, self.start_point, 6, (0, 200, 0), 2, cv2.LINE_AA)
            cv2.putText(
                out,
                "S",
                (self.start_point[0] + 8, self.start_point[1] - 8),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                (0, 255, 0),
                1,
                cv2.LINE_AA,
            )
        if self.goal_point is not None:
            cv2.circle(out, self.goal_point, 7, (0, 0, 255), 2, cv2.LINE_AA)
            cv2.putText(
                out,
                "E",
                (self.goal_point[0] + 8, self.goal_point[1] - 8),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                (0, 0, 255),
                1,
                cv2.LINE_AA,
            )

        if current_pos is not None:
            cv2.circle(
                out,
                (int(current_pos[0]), int(current_pos[1])),
                6,
                (255, 255, 0),
                2,
                cv2.LINE_AA,
            )
        return out


def sift_locate_target(template_path, target_path, min_match_count=10, ratio=0.75):
    matcher = SiftTemplateMatcher(
        template_path=template_path,
        min_match_count=min_match_count,
        ratio=ratio,
    )
    target_bgr = imread(target_path)
    if target_bgr is None:
        raise ValueError(f"Target image read failed: {target_path}")

    match = matcher.locate(target_bgr)
    if not match["found"]:
        print(
            f"Insufficient match points: good={match['good_matches']}, "
            f"required={min_match_count}"
        )
        return None, None, None

    return match["corners"], match["center"], match["result_img"]


class NullAStarProjector:
    def __init__(self, error="A* disabled"):
        self.ready = False
        self.error = error
        self.grid_w = 0
        self.grid_h = 0

    def on_mouse(self, event, x, y, flags, param):
        return None

    def reset_goal(self):
        return None

    def set_goal(self, point):
        return False

    def compute_guidance(self, current_pos=None, heading_deg=None):
        return {
            "target": None,
            "goal": None,
            "distance_to_goal": None,
            "path_len": 0,
            "path_idx": None,
            "path_points": None,
            "heading_deg": heading_deg,
            "heading_error_to_path": None,
            "target_bearing": None,
            "target_distance": None,
            "path_heading_bearing": None,
            "cross_track_error": None,
            "closest_point": None,
        }

    def draw_on(self, image, current_pos=None, guidance=None):
        return image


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
