# -*- coding: utf-8 -*-
"""Shared runtime helpers extracted from the former monolithic auto_run.py."""

import importlib.util
import math
import os
import threading
import time

import cv2
from auto_paodao.vision.image_io import imread, imwrite
import numpy as np

from auto_paodao import paths
from auto_paodao.config import *
from auto_paodao.config import _resolve_existing_path
from auto_paodao.vision.image_processing import (
    CircularAngleSmoother,
    _angle_delta_deg,
    _normalize_angle_deg,
    _vector_to_bearing_deg,
)

class BloodNumberRecognizer:
    def __init__(
        self,
        template_path=BLOOD_TEMPLATE_PATH,
        parse_interval_sec=BLOOD_PARSE_INTERVAL_SEC,
        relocate_interval_sec=BLOOD_RELOCATE_INTERVAL_SEC,
        anchor_right_ratio=BLOOD_ANCHOR_RIGHT_RATIO,
        anchor_match_threshold=BLOOD_ANCHOR_MATCH_THRESHOLD,
        char_score_threshold=BLOOD_CHAR_SCORE_THRESHOLD,
        char_size=BLOOD_CHAR_SIZE,
    ):
        self.enabled = bool(BLOOD_OCR_ENABLED)
        self.template_path = template_path
        self.parse_interval_sec = max(0.03, float(parse_interval_sec))
        self.relocate_interval_sec = max(0.10, float(relocate_interval_sec))
        self.anchor_right_ratio = float(np.clip(anchor_right_ratio, 0.20, 0.85))
        self.anchor_match_threshold = float(anchor_match_threshold)
        self.char_score_threshold = float(char_score_threshold)
        self.char_size = (int(char_size[0]), int(char_size[1]))

        self.template_bgr = None
        self.template_gray = None
        self.template_w = 0
        self.template_h = 0
        self.anchor_gray = None
        self.anchor_w = 0
        self.anchor_h = 0
        self.anchor_x0 = 0
        self.anchor_y0 = 0
        self._char_templates = {}

        self._last_parse_ts = 0.0
        self._last_locate_ts = 0.0
        self._last_rect = None
        self._last_state = self._make_state(valid=False, reason="init")
        self._warned_missing_template = False

        self._load_template()
        self._char_templates = self._build_char_templates()

    def _make_state(
        self,
        valid=False,
        current=None,
        maximum=None,
        raw_text="",
        score=0.0,
        rect=None,
        reason="",
        matched=False,
        anchor_score=0.0,
    ):
        return {
            "ts": float(time.perf_counter()),
            "valid": bool(valid),
            "current": None if current is None else int(current),
            "maximum": None if maximum is None else int(maximum),
            "raw_text": str(raw_text or ""),
            "score": float(score),
            "rect": rect,
            "reason": str(reason or ""),
            "matched": bool(matched),
            "anchor_score": float(anchor_score),
        }

    def _load_template(self):
        if not self.enabled:
            return
        if not self.template_path or (not os.path.exists(self.template_path)):
            self.enabled = False
            return

        tpl = imread(self.template_path, cv2.IMREAD_COLOR)
        if tpl is None or tpl.size == 0:
            self.enabled = False
            return

        self.template_bgr = tpl
        self.template_gray = cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY)
        self.template_h, self.template_w = self.template_gray.shape[:2]

        # Use right-side anchor ("/max") so current-value changes on the left won't break location.
        self.anchor_w = max(12, int(round(float(self.template_w) * self.anchor_right_ratio)))
        self.anchor_h = int(self.template_h)
        self.anchor_x0 = max(0, self.template_w - self.anchor_w)
        self.anchor_y0 = 0
        self.anchor_gray = np.ascontiguousarray(
            self.template_gray[:, self.anchor_x0 : self.anchor_x0 + self.anchor_w]
        )

    def _build_char_templates(self):
        templates = {ch: [] for ch in "0123456789/"}
        target_w, target_h = self.char_size
        fonts = [
            cv2.FONT_HERSHEY_SIMPLEX,
            cv2.FONT_HERSHEY_DUPLEX,
            cv2.FONT_HERSHEY_COMPLEX,
            cv2.FONT_HERSHEY_TRIPLEX,
        ]
        scales = (0.65, 0.75, 0.85, 0.95, 1.05)
        thicknesses = (1, 2)

        for ch in templates.keys():
            for font in fonts:
                for scale in scales:
                    for thickness in thicknesses:
                        canvas = np.zeros((target_h, target_w), dtype=np.uint8)
                        (tw, th), baseline = cv2.getTextSize(ch, font, scale, thickness)
                        x = max(0, (target_w - tw) // 2)
                        y = max(th + 1, (target_h + th) // 2 - max(0, baseline // 2))
                        cv2.putText(
                            canvas,
                            ch,
                            (x, y),
                            font,
                            scale,
                            255,
                            thickness,
                            cv2.LINE_AA,
                        )
                        _, binary = cv2.threshold(canvas, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
                        if np.count_nonzero(binary) < 3:
                            continue
                        templates[ch].append(binary)

        return templates

    def _normalize_glyph(self, glyph_binary):
        if glyph_binary is None or glyph_binary.size == 0:
            return None
        ys, xs = np.where(glyph_binary > 0)
        if len(xs) == 0:
            return None
        x0, x1 = int(xs.min()), int(xs.max()) + 1
        y0, y1 = int(ys.min()), int(ys.max()) + 1
        crop = glyph_binary[y0:y1, x0:x1]
        if crop.size == 0:
            return None

        target_w, target_h = self.char_size
        inner_w = max(2, target_w - 4)
        inner_h = max(2, target_h - 4)
        h, w = crop.shape[:2]
        if w <= 0 or h <= 0:
            return None

        scale = min(inner_w / float(max(1, w)), inner_h / float(max(1, h)))
        rw = max(1, int(round(w * scale)))
        rh = max(1, int(round(h * scale)))
        resized = cv2.resize(crop, (rw, rh), interpolation=cv2.INTER_LINEAR)
        _, resized_bin = cv2.threshold(resized, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

        canvas = np.zeros((target_h, target_w), dtype=np.uint8)
        ox = (target_w - rw) // 2
        oy = (target_h - rh) // 2
        canvas[oy : oy + rh, ox : ox + rw] = resized_bin
        return canvas

    @staticmethod
    def _mask_score(a_binary, b_binary):
        a = (a_binary > 0)
        b = (b_binary > 0)
        inter = float(np.count_nonzero(a & b))
        union = float(np.count_nonzero(a | b))
        if union <= 0.0:
            return 0.0
        a_cnt = float(np.count_nonzero(a))
        b_cnt = float(np.count_nonzero(b))
        dice = (2.0 * inter) / max(1e-6, a_cnt + b_cnt)
        iou = inter / union
        return 0.5 * iou + 0.5 * dice

    def _recognize_glyph(self, glyph_binary):
        normalized = self._normalize_glyph(glyph_binary)
        if normalized is None:
            return "", 0.0
        best_char = ""
        best_score = 0.0
        for ch, variants in self._char_templates.items():
            for tpl in variants:
                score = self._mask_score(normalized, tpl)
                if score > best_score:
                    best_score = score
                    best_char = ch
        return best_char, float(best_score)

    def _extract_text_from_roi(self, roi_bgr):
        gray = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (3, 3), 0)
        _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

        # Prefer bright glyphs; invert when foreground occupies too much area.
        white_ratio = float(np.count_nonzero(binary)) / float(max(1, binary.size))
        if white_ratio > 0.50:
            binary = cv2.bitwise_not(binary)

        binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8), iterations=1)
        num_labels, _, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
        if num_labels <= 1:
            return "", 0.0

        roi_h, roi_w = binary.shape[:2]
        min_h = max(6, int(round(float(roi_h) * float(BLOOD_DIGIT_MIN_HEIGHT_RATIO))))
        glyphs = []
        for i in range(1, num_labels):
            x, y, w, h, area = stats[i]
            if h < min_h:
                continue
            if w <= 0 or h <= 0 or area < 6:
                continue
            if x <= 0 and w >= roi_w - 1:
                continue
            glyph = binary[y : y + h, x : x + w]
            ch, score = self._recognize_glyph(glyph)
            if not ch or score < self.char_score_threshold:
                continue
            glyphs.append((int(x), ch, float(score)))

        if not glyphs:
            return "", 0.0

        glyphs.sort(key=lambda item: item[0])
        text = "".join(item[1] for item in glyphs)
        score = float(np.mean([item[2] for item in glyphs]))
        return text, score

    def _locate_blood_rect(self, frame_gray, now_ts):
        h, w = frame_gray.shape[:2]
        if self.template_w <= 0 or self.template_h <= 0 or self.anchor_gray is None:
            return None, 0.0

        # Reuse last rect briefly to reduce expensive full-frame matching.
        if (
            self._last_rect is not None
            and (now_ts - float(self._last_locate_ts)) < self.relocate_interval_sec
        ):
            x, y, rw, rh = [int(v) for v in self._last_rect]
            if x >= 0 and y >= 0 and (x + rw) <= w and (y + rh) <= h:
                return (x, y, rw, rh), 1.0

        result = cv2.matchTemplate(frame_gray, self.anchor_gray, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(result)
        score = float(max_val)
        if score < self.anchor_match_threshold:
            return None, score

        ax, ay = int(max_loc[0]), int(max_loc[1])
        x = int(ax - self.anchor_x0)
        y = int(ay - self.anchor_y0)
        x = max(0, min(x, w - self.template_w))
        y = max(0, min(y, h - self.template_h))
        rect = (x, y, int(self.template_w), int(self.template_h))
        self._last_rect = rect
        self._last_locate_ts = float(now_ts)
        return rect, score

    @staticmethod
    def _parse_current_max_from_text(raw_text):
        if not raw_text:
            return None, None
        if "/" not in raw_text:
            return None, None

        left, right = raw_text.split("/", 1)
        left_digits = "".join(ch for ch in left if ch.isdigit())
        right_digits = "".join(ch for ch in right if ch.isdigit())
        if not left_digits or not right_digits:
            return None, None
        try:
            current = int(left_digits)
            maximum = int(right_digits)
        except Exception:
            return None, None
        if current < 0 or maximum <= 0:
            return None, None
        if current > 9999 or maximum > 9999:
            return None, None
        if current > maximum:
            return None, None
        return current, maximum

    def update(self, frame_bgr, now_ts=None):
        now_ts = float(time.perf_counter() if now_ts is None else now_ts)
        if (not self.enabled) or frame_bgr is None or frame_bgr.size == 0:
            self._last_state = self._make_state(valid=False, reason="disabled_or_empty")
            return self._last_state

        if (now_ts - float(self._last_parse_ts)) < self.parse_interval_sec:
            return self._last_state
        self._last_parse_ts = float(now_ts)

        if self.template_gray is None:
            if not self._warned_missing_template:
                print(f"[WARN] blood template unavailable: {self.template_path}")
                self._warned_missing_template = True
            self._last_state = self._make_state(valid=False, reason="missing_template")
            return self._last_state

        frame_gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        rect, anchor_score = self._locate_blood_rect(frame_gray, now_ts)
        if rect is None:
            self._last_state = self._make_state(
                valid=False,
                reason="anchor_not_found",
                matched=False,
                anchor_score=anchor_score,
            )
            return self._last_state

        x, y, w, h = [int(v) for v in rect]
        roi = frame_bgr[y : y + h, x : x + w]
        if roi.size == 0:
            self._last_state = self._make_state(
                valid=False,
                reason="roi_empty",
                rect=rect,
                matched=True,
                anchor_score=anchor_score,
            )
            return self._last_state

        raw_text, score = self._extract_text_from_roi(roi)
        current, maximum = self._parse_current_max_from_text(raw_text)
        self._last_state = self._make_state(
            valid=(current is not None and maximum is not None),
            current=current,
            maximum=maximum,
            raw_text=raw_text,
            score=score,
            rect=rect,
            reason="" if (current is not None and maximum is not None) else "parse_failed",
            matched=True,
            anchor_score=anchor_score,
        )
        return self._last_state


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
        # Prefer circles near center and slightly larger radius.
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
    """
    Use Visual-Astar astar1.py function for angle + distance when available.
    Fallback to local implementation.
    """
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
    # Game bearing: North=0/360, East=90, South=180, West=270 (clockwise).
    return _normalize_angle_deg(math.degrees(math.atan2(dx, -dy)))


def _angle_delta_deg(a, b):
    return abs(((float(a) - float(b) + 180.0) % 360.0) - 180.0)


def _blend_bearing_deg(primary_deg, secondary_deg, primary_weight=0.5):
    primary_weight = float(np.clip(float(primary_weight), 0.0, 1.0))
    secondary_weight = 1.0 - primary_weight
    if primary_weight <= 0.0:
        return _normalize_angle_deg(secondary_deg)
    if secondary_weight <= 0.0:
        return _normalize_angle_deg(primary_deg)

    p = math.radians(_normalize_angle_deg(primary_deg))
    s = math.radians(_normalize_angle_deg(secondary_deg))
    sin_v = (math.sin(p) * primary_weight) + (math.sin(s) * secondary_weight)
    cos_v = (math.cos(p) * primary_weight) + (math.cos(s) * secondary_weight)
    if abs(sin_v) < 1e-9 and abs(cos_v) < 1e-9:
        return _normalize_angle_deg(primary_deg)
    return _normalize_angle_deg(math.degrees(math.atan2(sin_v, cos_v)))

class DirectionTemplateHeadingDetector:
    def __init__(self):
        self.smoother = CircularAngleSmoother(window=DIRTPL_SMOOTH_WINDOW)
        self.template_path = _resolve_existing_path(*DIRTPL_TXT_CANDIDATES)
        self.templates = self._load_templates(self.template_path) if self.template_path else []
        self.available = bool(self.templates)
        self.last_direction = None

    @staticmethod
    def _load_templates(txt_path):
        templates = []
        if not txt_path or (not os.path.exists(txt_path)):
            return templates
        loaded = False
        for enc in ('gb18030', 'utf-8', 'utf-8-sig'):
            try:
                with open(txt_path, 'r', encoding=enc) as f:
                    for line in f:
                        s = line.strip().split('$')
                        if len(s) < 4:
                            continue
                        pattern = str(s[0]).strip().upper()
                        category = str(s[1]).strip()
                        if category not in DIRTPL_ALLOWED_DIRECTIONS:
                            continue
                        score_str = str(s[2]).strip()
                        if score_str.count('.') > 1:
                            score = float('0.' + score_str.split('.')[-1])
                        else:
                            score = float(score_str)
                        size = int(str(s[3]).strip())
                        templates.append({
                            'pattern': pattern,
                            'category': category,
                            'score': score,
                            'size': size,
                        })
                loaded = True
                break
            except Exception:
                continue
        if not loaded:
            return []
        return templates

    @staticmethod
    def _image_to_pattern(image, size):
        if image is None or image.size == 0:
            return None
        if len(image.shape) == 3:
            im_gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        else:
            im_gray = image.copy()
        size = int(max(4, size))
        im_resize = cv2.resize(im_gray, (size, size), interpolation=cv2.INTER_NEAREST)
        _, im_bin = cv2.threshold(im_resize, int(DIRTPL_BIN_THRESHOLD), 255, cv2.THRESH_BINARY)
        bits = ''.join('1' if x > 128 else '0' for x in im_bin.flatten())
        pad_len = (-len(bits)) % 4
        if pad_len:
            bits += '0' * pad_len
        return ''.join(f'{int(bits[i:i+4], 2):X}' for i in range(0, len(bits), 4))

    @staticmethod
    def _hamming_distance(a, b):
        if a is None or b is None:
            return 10**9
        return sum(c1 != c2 for c1, c2 in zip(a, b)) + abs(len(a) - len(b))

    @staticmethod
    def _extract_arrow_patch(minimap_bgr, valid_mask=None):
        hsv = cv2.cvtColor(minimap_bgr, cv2.COLOR_BGR2HSV)
        h, w = minimap_bgr.shape[:2]
        cx0, cy0 = (w // 2, h // 2)
        half = DIRTPL_CENTER_ROI_SIZE // 2
        x0 = max(0, cx0 - half)
        y0 = max(0, cy0 - half)
        x1 = min(w, cx0 + half)
        y1 = min(h, cy0 + half)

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
        best_contour = None
        best_score = None
        for contour in contours:
            area = cv2.contourArea(contour)
            if area < max(6, ARROW_AREA_MIN * 0.55) or area > (ARROW_AREA_MAX * 1.2):
                continue
            m = cv2.moments(contour)
            if m['m00'] == 0:
                continue
            cx = int(m['m10'] / m['m00'])
            cy = int(m['m01'] / m['m00'])
            dist = float(np.hypot(cx - cx0, cy - cy0))
            score = float(area) - (dist * 0.22)
            if best_score is None or score > best_score:
                best_score = score
                best_contour = contour

        if best_contour is not None:
            x, y, ww, hh = cv2.boundingRect(best_contour)
        else:
            ys, xs = np.where(mask > 0)
            if xs.size == 0 or ys.size == 0:
                return None
            x = int(xs.min())
            y = int(ys.min())
            ww = int(xs.max() - xs.min() + 1)
            hh = int(ys.max() - ys.min() + 1)

        pad = 2
        bx0 = max(0, x - pad)
        by0 = max(0, y - pad)
        bx1 = min(w, x + ww + pad)
        by1 = min(h, y + hh + pad)
        patch = mask[by0:by1, bx0:bx1]
        if patch.size == 0 or patch.shape[0] < 6 or patch.shape[1] < 6:
            return None
        return {
            'patch': patch,
            'roi_rect': (bx0, by0, bx1, by1),
            'mask': mask,
        }

    def detect(self, minimap_bgr, valid_mask=None):
        if (not DIRTPL_ENABLED) or (not self.available):
            return None
        patch_info = self._extract_arrow_patch(minimap_bgr, valid_mask=valid_mask)
        if patch_info is None:
            return None

        best = None
        best_dist = 10**9
        best_len = 1
        patch = patch_info['patch']
        for tpl in self.templates:
            candidate_pattern = self._image_to_pattern(patch, tpl['size'])
            dist = self._hamming_distance(candidate_pattern, tpl['pattern'])
            if dist < best_dist:
                best_dist = dist
                best = dict(tpl)
                best_len = max(1, len(str(tpl['pattern'])))

        if best is None:
            return None

        norm_dist = float(best_dist) / float(max(1, best_len))
        if best_dist > int(DIRTPL_MAX_DISTANCE) or norm_dist > float(DIRTPL_MAX_NORM_DISTANCE):
            return None

        direction = str(best['category'])
        bearing = float(DIRTPL_DIRECTION_TO_BEARING.get(direction, 0.0))
        angle = self.smoother.update(bearing)
        self.last_direction = direction
        return {
            'direction': direction,
            'bearing': bearing,
            'angle': angle,
            'distance': int(best_dist),
            'norm_distance': norm_dist,
            'template_score': float(best.get('score', 0.0)),
            'size': int(best.get('size', 0)),
            'roi_rect': patch_info['roi_rect'],
            'mask': patch_info['mask'],
            'pattern': best.get('pattern'),
        }

class LatestSlot:
    def __init__(self):
        self._lock = threading.Lock()
        self._value = None
        self._version = 0

    def write(self, value):
        with self._lock:
            self._version += 1
            self._value = value
            return self._version

    def read(self):
        with self._lock:
            return self._value, self._version

    def read_if_newer(self, last_version):
        with self._lock:
            if self._version <= int(last_version):
                return None, self._version
            return self._value, self._version


def _build_threadsafed_mouse_callback(astar_projector, projector_lock):
    def _callback(event, x, y, flags, param):
        with projector_lock:
            astar_projector.on_mouse(event, x, y, flags, param)
    return _callback
