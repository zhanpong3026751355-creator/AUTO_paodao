import math
import time
from collections import deque

import cv2
import numpy as np
import win32gui

from auto_paodao.flows import auto_run as ar


DISPLAY_NAME = "minimap_direction"
MASK_NAME = "minimap_arrow_mask"
FPS = 30.0
ANGLE_LOG_INTERVAL = 0.4
CENTER_ROI_SIZE = 70
GREEN_TRI_LOWER_HSV = (35, 60, 45)
GREEN_TRI_UPPER_HSV = (95, 255, 255)
TRI_AREA_MIN = 15
TRI_AREA_MAX = 2200


def _normalize_angle_deg(angle_deg):
    return (float(angle_deg) + 360.0) % 360.0


def _vector_to_bearing_deg(dx, dy):
    return _normalize_angle_deg(math.degrees(math.atan2(dx, -dy)))


class CircularAngleSmoother:
    def __init__(self, window=7):
        self.window = max(1, int(window))
        self._angles = deque(maxlen=self.window)

    def update(self, angle_deg):
        self._angles.append(_normalize_angle_deg(angle_deg))
        sins = [math.sin(math.radians(a)) for a in self._angles]
        coss = [math.cos(math.radians(a)) for a in self._angles]
        mean_sin = float(np.mean(sins))
        mean_cos = float(np.mean(coss))
        return _normalize_angle_deg(math.degrees(math.atan2(mean_sin, mean_cos)))


class MinimapDirectionEstimator:
    def __init__(self):
        self.hwnd = None
        self.smoother = CircularAngleSmoother(window=7)
        self.last_angle_log_time = 0.0

    def _acquire_window(self, timeout=20):
        win = ar.wait_for_game_window(
            keywords=ar.DEFAULT_GAME_WINDOW_KEYWORDS,
            timeout=timeout,
            strict_title=ar.GAME_WINDOW_TITLE_EXACT,
            strict_class=ar.GAME_WINDOW_CLASS_EXACT,
            process_name_keywords=ar.GAME_PROCESS_NAME_KEYWORDS,
        )
        if win is None:
            raise TimeoutError("Cannot find game window")
        self.hwnd = win["hwnd"]

    def _capture_minimap(self):
        if self.hwnd is None or not win32gui.IsWindow(self.hwnd):
            self._acquire_window(timeout=20)
        return ar.capture_window_region_bgr(self.hwnd, ar.MINIMAP_RELATIVE_RECT)

    def _detect_arrow(self, minimap_bgr):
        hsv = cv2.cvtColor(minimap_bgr, cv2.COLOR_BGR2HSV)
        h, w = minimap_bgr.shape[:2]
        cx0, cy0 = (w // 2, h // 2)
        half = CENTER_ROI_SIZE // 2
        x0 = max(0, cx0 - half)
        y0 = max(0, cy0 - half)
        x1 = min(w, cx0 + half)
        y1 = min(h, cy0 + half)
        roi_rect = (x0, y0, x1, y1)

        mask = cv2.inRange(hsv, GREEN_TRI_LOWER_HSV, GREEN_TRI_UPPER_HSV)
        roi_mask = np.zeros((h, w), dtype=np.uint8)
        roi_mask[y0:y1, x0:x1] = 255
        mask = cv2.bitwise_and(mask, roi_mask)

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
            if area < TRI_AREA_MIN or area > TRI_AREA_MAX:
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

            # Prefer triangle-like shapes.
            tri_penalty = abs(len(approx) - 3)

            pts = approx.reshape(-1, 2)
            d2 = np.sum((pts - np.array([cx, cy])) ** 2, axis=1)
            tip = pts[int(np.argmax(d2))]
            tip_x, tip_y = int(tip[0]), int(tip[1])
            vec_len = float(np.hypot(tip_x - cx, tip_y - cy))
            if vec_len < 4:
                continue

            dist_values = np.sqrt(d2)
            tip_sharp = float((np.max(dist_values) - np.median(dist_values)) / max(np.max(dist_values), 1.0))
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
                    "mask": mask,
                    "contour": contour,
                    "roi_rect": roi_rect,
                }

        if best is None:
            return None

        dx = best["tip"][0] - best["center"][0]
        dy = best["tip"][1] - best["center"][1]
        raw_angle = _vector_to_bearing_deg(dx, dy)
        smooth_angle = self.smoother.update(raw_angle)
        best["raw_angle"] = raw_angle
        best["angle"] = smooth_angle
        return best

    def run(self):
        frame_interval = 1.0 / FPS
        print("[INFO] press q/ESC to quit")
        while True:
            t0 = time.perf_counter()
            try:
                minimap = self._capture_minimap()
            except Exception as exc:
                print(f"[WARN] minimap capture failed: {exc}")
                self.hwnd = None
                time.sleep(0.2)
                continue

            view = minimap.copy()
            arrow = self._detect_arrow(minimap)
            h, w = view.shape[:2]
            if arrow is not None and arrow.get("roi_rect") is not None:
                x0, y0, x1, y1 = arrow["roi_rect"]
            else:
                cx0, cy0 = (w // 2, h // 2)
                half = CENTER_ROI_SIZE // 2
                x0 = max(0, cx0 - half)
                y0 = max(0, cy0 - half)
                x1 = min(w, cx0 + half)
                y1 = min(h, cy0 + half)
            cv2.rectangle(
                view,
                (x0, y0),
                (max(x0, x1 - 1), max(y0, y1 - 1)),
                (255, 255, 0),
                1,
                cv2.LINE_AA,
            )
            if arrow is not None:
                c = arrow["center"]
                p = arrow["tip"]
                cv2.drawContours(view, [arrow["contour"]], -1, (0, 255, 255), 1, cv2.LINE_AA)
                cv2.circle(view, c, 4, (0, 255, 0), 2, cv2.LINE_AA)
                cv2.arrowedLine(view, c, p, (0, 255, 0), 2, cv2.LINE_AA, tipLength=0.35)
                cv2.putText(
                    view,
                    f"bearing={arrow['angle']:.1f}deg",
                    (8, 24),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.6,
                    (0, 255, 0),
                    2,
                    cv2.LINE_AA,
                )
                now = time.time()
                if now - self.last_angle_log_time >= ANGLE_LOG_INTERVAL:
                    print(
                        f"[ANGLE] {arrow['angle']:.1f} deg "
                        f"(raw={arrow['raw_angle']:.1f}, center={c}, tip={p})"
                    )
                    self.last_angle_log_time = now
                cv2.imshow(MASK_NAME, arrow["mask"])
            else:
                cv2.putText(
                    view,
                    "ARROW NOT FOUND",
                    (8, 24),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.6,
                    (0, 0, 255),
                    2,
                    cv2.LINE_AA,
                )

            cv2.imshow(DISPLAY_NAME, view)
            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), 27):
                break

            dt = time.perf_counter() - t0
            sleep_left = frame_interval - dt
            if sleep_left > 0:
                time.sleep(sleep_left)

        cv2.destroyAllWindows()


if __name__ == "__main__":
    MinimapDirectionEstimator().run()
