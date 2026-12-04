import os
import threading
import time

import cv2
from auto_paodao.vision.image_io import imread, imwrite
import numpy as np
import win32api
import win32con
import win32gui

from auto_paodao import paths
from auto_paodao.config import *
from auto_paodao.vision.capture import ScreenCapture
from auto_paodao.runtime.combat import AutoCombatController, _CAPTURE_MODULE_ERR
from auto_paodao.vision.image_processing import *
from auto_paodao.vision.image_processing import _angle_delta_deg, _build_astar_projector, _build_cached_match
from auto_paodao.runtime.support import (
    BloodNumberRecognizer,
    DirectionTemplateHeadingDetector,
    LatestSlot,
    _blend_bearing_deg,
    _build_threadsafed_mouse_callback,
)
from auto_paodao.control.windows import *
from auto_paodao.control.windows import _release_mss_context, _release_printwindow_context


BASE_DIR = paths.PROJECT_ROOT
RUNTIME_DIR = paths.RUNTIME_DIR
SIFT_UI_PREVIEW_PATH = os.path.join(RUNTIME_DIR, "sift_template_preview.png")
SIFT_UI_PREVIEW_TMP_PATH = os.path.join(RUNTIME_DIR, "sift_template_preview.tmp.png")
SIFT_UI_PREVIEW_MIN_INTERVAL_SEC = 0.10


def _write_ui_sift_preview(frame, last_write_ts):
    now = time.perf_counter()
    if frame is None or now - float(last_write_ts or 0.0) < SIFT_UI_PREVIEW_MIN_INTERVAL_SEC:
        return last_write_ts

    try:
        os.makedirs(RUNTIME_DIR, exist_ok=True)
        if imwrite(SIFT_UI_PREVIEW_TMP_PATH, frame):
            os.replace(SIFT_UI_PREVIEW_TMP_PATH, SIFT_UI_PREVIEW_PATH)
            return now
    except Exception as exc:
        if now - float(last_write_ts or 0.0) >= 2.0:
            print(f"[WARN] UI SIFT preview write failed: {exc}")
    return last_write_ts


def _minimap_center_query_point(minimap_bgr, mask_center):
    if mask_center is not None:
        return (int(mask_center[0]), int(mask_center[1]))
    h, w = minimap_bgr.shape[:2]
    return (int(w // 2), int(h // 2))


def _template_roi_from_center(center, template_shape):
    if (not bool(MATCH_ROI_ENABLED)) or center is None:
        return None
    tpl_h, tpl_w = int(template_shape[0]), int(template_shape[1])
    radius = int(max(1, MATCH_ROI_RADIUS_PX))
    cx, cy = int(round(float(center[0]))), int(round(float(center[1])))
    x0 = max(0, cx - radius)
    y0 = max(0, cy - radius)
    x1 = min(tpl_w, cx + radius + 1)
    y1 = min(tpl_h, cy + radius + 1)
    if (x1 - x0) < 8 or (y1 - y0) < 8:
        return None
    return (int(x0), int(y0), int(x1), int(y1))


class SpawnRouteAutoPlanner:
    def __init__(self, template_path, template_bgr):
        self.template_path = template_path
        self.template_bgr = template_bgr
        self.template_gray = cv2.cvtColor(template_bgr, cv2.COLOR_BGR2GRAY)
        self.spawns = []
        self.goals = {}
        self.selected = None
        self._last_no_match_log_ts = 0.0
        self._goal_sift = None
        self._goal_roi_features = None
        self._load()

    @property
    def available(self):
        return bool(self.spawns) and ("left" in self.goals) and ("right" in self.goals)

    def reset(self):
        self.selected = None

    def _goal_search_roi_gray(self):
        h, _ = self.template_gray.shape[:2]
        y0 = int(h // 2)
        return self.template_gray[y0:h, :], 0, y0

    def _get_goal_roi_features(self):
        if self._goal_roi_features is not None:
            return self._goal_roi_features

        roi_gray, origin_x, origin_y = self._goal_search_roi_gray()
        if self._goal_sift is None:
            self._goal_sift = cv2.SIFT_create(nfeatures=0)
        kp_roi, des_roi = self._goal_sift.detectAndCompute(roi_gray, None)
        if des_roi is None or len(kp_roi) < 4:
            self._goal_roi_features = None
            return None

        des_roi = np.ascontiguousarray(des_roi, dtype=np.float32)
        flann = cv2.FlannBasedMatcher(
            dict(algorithm=1, trees=5),
            dict(checks=50),
        )
        flann.add([des_roi])
        flann.train()
        self._goal_roi_features = (origin_x, origin_y, kp_roi, flann)
        return self._goal_roi_features

    def _match_template_center(self, path, goal_lower_half=False):
        tpl = imread(path, cv2.IMREAD_GRAYSCALE)
        if tpl is None:
            return None
        th, tw = tpl.shape[:2]
        search_gray = self.template_gray
        origin_x = 0
        origin_y = 0
        if goal_lower_half:
            search_gray, origin_x, origin_y = self._goal_search_roi_gray()

        mh, mw = search_gray.shape[:2]
        if tw > mw or th > mh:
            return None
        result = cv2.matchTemplate(search_gray, tpl, cv2.TM_CCOEFF_NORMED)
        _, score, _, loc = cv2.minMaxLoc(result)
        center = (int(origin_x + loc[0] + tw // 2), int(origin_y + loc[1] + th // 2))
        return {
            "path": path,
            "score": float(score),
            "center": center,
            "size": (int(tw), int(th)),
        }

    def _locate_point_with_sift(self, path):
        if not path or (not os.path.exists(path)):
            return None
        point_bgr = imread(path)
        if point_bgr is None:
            return None
        try:
            point_gray = cv2.cvtColor(point_bgr, cv2.COLOR_BGR2GRAY)
            if self._goal_sift is None:
                self._goal_sift = cv2.SIFT_create(nfeatures=0)
            sift = self._goal_sift
            kp_point, des_point = sift.detectAndCompute(point_gray, None)
            roi_features = self._get_goal_roi_features()
            if roi_features is None:
                return None
            origin_x, origin_y, kp_roi, flann = roi_features
            if (
                des_point is None
                or len(kp_point) < 4
                or len(kp_roi) < 4
            ):
                return None

            des_point = np.ascontiguousarray(des_point, dtype=np.float32)
            pairs = flann.knnMatch(des_point, k=2)
            good = []
            for pair in pairs:
                if len(pair) < 2:
                    continue
                m, n = pair
                if m.distance < float(SPAWN_POINT_SIFT_RATIO) * n.distance:
                    good.append(m)

            if len(good) < int(SPAWN_POINT_MIN_MATCH_COUNT):
                print(
                    f"[SPAWN] point not located in lower half: {os.path.basename(path)} "
                    f"good={len(good)}"
                )
                return None

            src_pts = np.float32([kp_point[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
            dst_pts = np.float32([kp_roi[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
            homography, inlier_mask = cv2.findHomography(src_pts, dst_pts, cv2.RANSAC, 5.0)
            if homography is None or inlier_mask is None:
                return None

            inliers = int(inlier_mask.ravel().sum())
            if inliers < int(SPAWN_POINT_MIN_INLIERS):
                print(
                    f"[SPAWN] point lower-half SIFT rejected: {os.path.basename(path)} "
                    f"good={len(good)} inliers={inliers}"
                )
                return None

            ph, pw = point_gray.shape[:2]
            corners = np.float32(
                [[0, 0], [pw - 1, 0], [pw - 1, ph - 1], [0, ph - 1]]
            ).reshape(-1, 1, 2)
            projected = cv2.perspectiveTransform(corners, homography)
            center_roi = (
                int(np.mean(projected[:, 0, 0])),
                int(np.mean(projected[:, 0, 1])),
            )
            center = (int(origin_x + center_roi[0]), int(origin_y + center_roi[1]))
        except Exception as exc:
            print(f"[SPAWN] point lower-half SIFT locate failed for {path}: {exc}")
            return None

        return {
            "path": path,
            "center": center,
            "score": None,
            "good_matches": int(len(good)),
            "inliers": int(inliers),
        }

    def _load_spawn_templates(self):
        template_dir = SPAWN_TEMPLATE_DIR
        if not template_dir or (not os.path.isdir(template_dir)):
            print(f"[SPAWN] template dir missing: {template_dir}")
            return

        for name in sorted(os.listdir(template_dir)):
            lower = name.lower()
            if not lower.endswith(".png"):
                continue
            if lower.startswith("left"):
                side = "left"
            elif lower.startswith("right"):
                side = "right"
            else:
                continue

            path = os.path.join(template_dir, name)
            match = self._match_template_center(path)
            if match is None:
                print(f"[SPAWN] skip unreadable spawn template: {path}")
                continue
            if float(match["score"]) < float(SPAWN_TEMPLATE_MIN_SCORE):
                print(
                    f"[SPAWN] skip low-score spawn template: {name} "
                    f"score={float(match['score']):.3f}"
                )
                continue

            w, h = match["size"]
            radius = min(
                float(SPAWN_MATCH_MAX_DIST_PX),
                max(90.0, float(np.hypot(w, h)) * 0.70),
            )
            self.spawns.append({
                "name": name,
                "side": side,
                "path": path,
                "center": match["center"],
                "score": float(match["score"]),
                "radius": float(radius),
            })

    def _load_goals(self):
        for side, path in (("left", SPAWN_LEFT_POINT_PATH), ("right", SPAWN_RIGHT_POINT_PATH)):
            goal = self._locate_point_with_sift(path)
            if goal is not None:
                self.goals[side] = goal
                print(
                    f"[SPAWN] {side}_point lower-half located: center={goal['center']} "
                    f"good={goal.get('good_matches', 0)} inliers={goal.get('inliers', 0)}"
                )
                continue

            fallback = self._match_template_center(path, goal_lower_half=True) if path else None
            if fallback is not None:
                self.goals[side] = fallback
                print(
                    f"[SPAWN] {side}_point lower-half fallback match: center={fallback['center']} "
                    f"score={float(fallback['score']):.3f}"
                )

    def _load(self):
        if not bool(SPAWN_ROUTE_AUTO_ENABLE):
            print("[SPAWN] auto route disabled")
            return
        self._load_spawn_templates()
        self._load_goals()
        left_count = sum(1 for item in self.spawns if item["side"] == "left")
        right_count = sum(1 for item in self.spawns if item["side"] == "right")
        print(
            f"[SPAWN] loaded spawns: left={left_count}, right={right_count}; "
            f"goals={sorted(self.goals.keys())}; available={self.available}"
        )

    def _nearest_spawn(self, current_pos):
        if current_pos is None:
            return None, None
        cur = np.array(current_pos, dtype=np.float32)
        best = None
        best_dist = None
        for spawn in self.spawns:
            center = np.array(spawn["center"], dtype=np.float32)
            dist = float(np.linalg.norm(cur - center))
            if best_dist is None or dist < best_dist:
                best = spawn
                best_dist = dist
        if best is None or best_dist is None:
            return None, None
        if best_dist > float(best["radius"]):
            return None, best_dist
        return best, best_dist

    def ensure_route(self, astar_projector, current_pos):
        state = {
            "active": False,
            "spawn": None,
            "spawn_side": None,
            "goal_side": None,
            "goal": None,
            "distance": None,
        }
        if not self.available or astar_projector is None or (not getattr(astar_projector, "ready", False)):
            return state

        if self.selected is not None:
            if astar_projector.start_point is not None and astar_projector.goal_point is not None:
                state.update(self.selected)
                state["active"] = True
                return state
            self.selected = None

        spawn, dist = self._nearest_spawn(current_pos)
        if spawn is None:
            now = time.time()
            if now - self._last_no_match_log_ts >= 2.0:
                dist_text = "None" if dist is None else f"{dist:.1f}"
                print(f"[SPAWN] current position not near a known spawn, nearest_dist={dist_text}")
                self._last_no_match_log_ts = now
            return state

        goal_side = "right" if spawn["side"] == "left" else "left"
        goal = self.goals.get(goal_side)
        if goal is None:
            print(f"[SPAWN] missing {goal_side}_point, cannot set route")
            return state

        if not astar_projector.set_start_and_goal(spawn["center"], goal["center"]):
            print(
                f"[SPAWN] A* route failed: spawn={spawn['name']} "
                f"start={spawn['center']} goal={goal['center']}"
            )
            return state

        self.selected = {
            "spawn": spawn["name"],
            "spawn_side": spawn["side"],
            "goal_side": goal_side,
            "goal": goal["center"],
            "distance": float(dist),
        }
        print(
            f"[SPAWN] matched {spawn['name']} side={spawn['side']} "
            f"dist={float(dist):.1f}px -> {goal_side}_point {goal['center']}; "
            f"start={astar_projector.start_point} goal={astar_projector.goal_point}"
        )
        state.update(self.selected)
        state["active"] = True
        return state


def _capture_worker_loop(
    stop_event,
    hwnd_slot,
    capture_slot,
    minimap_relative_rect,
    frame_interval,
):
    shared_capture = None
    locked_minimap_relative_rect = tuple(int(v) for v in minimap_relative_rect)
    blood_recognizer = BloodNumberRecognizer()
    last_error_log_ts = 0.0
    try:
        while not stop_event.is_set():
            frame_t0 = time.perf_counter()
            hwnd, _ = hwnd_slot.read()
            if hwnd is None or (not win32gui.IsWindow(int(hwnd))):
                time.sleep(0.02)
                continue

            try:
                if shared_capture is None:
                    if ScreenCapture is None:
                        raise RuntimeError(f"capture import failed: {_CAPTURE_MODULE_ERR or 'ScreenCapture unavailable'}")
                    shared_capture = ScreenCapture(
                        size=None,
                        monitor_idx=AUTO_COMBAT_MONITOR_IDX,
                        hwnd=int(hwnd),
                        use_window_full=True,
                    )
                    print('[INFO] capture thread started: single full-window MSS frame shared across nav/combat')

                if hasattr(shared_capture, 'set_window_handle'):
                    shared_capture.set_window_handle(int(hwnd))

                capture_t0 = time.perf_counter()
                full_client_bgr = shared_capture.grab()
                minimap_bgr = crop_client_region_bgr(full_client_bgr, locked_minimap_relative_rect)
                combat_input_frame = resolve_combat_frame_from_client(
                    full_client_bgr,
                    region_size=AUTO_COMBAT_REGION_SIZE,
                    use_window_full=AUTO_COMBAT_USE_GAME_WINDOW_FULL,
                )
                blood_state = blood_recognizer.update(full_client_bgr, now_ts=time.perf_counter())
                perf_capture_ms = (time.perf_counter() - capture_t0) * 1000.0
                capture_slot.write({
                    'ts': time.perf_counter(),
                    'hwnd': int(hwnd),
                    'minimap_bgr': minimap_bgr,
                    'combat_input_frame': combat_input_frame,
                    'blood_state': blood_state,
                    'perf_capture_ms': float(perf_capture_ms),
                })
            except Exception as exc:
                now = time.time()
                if now - last_error_log_ts >= 1.0:
                    print(f'[WARN] capture thread failed: {exc}')
                    last_error_log_ts = now
                time.sleep(0.02)

            sleep_left = float(frame_interval) - (time.perf_counter() - frame_t0)
            if sleep_left > 0:
                time.sleep(sleep_left)
    finally:
        if shared_capture is not None:
            try:
                shared_capture.close()
            except Exception:
                pass


def _nav_worker_loop(
    stop_event,
    capture_slot,
    nav_slot,
    matcher,
    stabilizer,
    direction_detector,
    direction_template_detector,
    astar_projector,
    spawn_route_planner,
    projector_lock,
):
    minimap_mask = None
    minimap_match_mask = None
    mask_center = None
    mask_radius = None
    locked_circle_shape = None
    locked_green_center = None
    last_roi_center = None
    last_real_heading_deg = None
    heading_miss_frames = 0
    last_heading_update_time = 0.0
    last_exact_match = None
    last_exact_match_ts = 0.0
    last_exact_frame_idx = -10**9
    track_velocity = None
    last_track_center = None
    last_track_center_ts = 0.0
    track_speed_px_s = 0.0
    frame_idx = 0
    last_h_log_time = 0.0
    last_template_view = matcher.template_bgr.copy() if TEMPLATE_WINDOW_ENABLED else None
    last_capture_version = 0
    last_heading_source = None
    last_heading_label = None
    last_heading_extra = ''

    while not stop_event.is_set():
        capture_packet, capture_version = capture_slot.read_if_newer(last_capture_version)
        if capture_packet is None:
            time.sleep(0.0015)
            continue
        last_capture_version = capture_version

        minimap_bgr = capture_packet['minimap_bgr']
        perf_capture_ms = float(capture_packet.get('perf_capture_ms', 0.0))

        circle_ready = True
        if MINIMAP_CIRCLE_MASK_ENABLED:
            circle_ready = False
            size_changed = (
                minimap_mask is not None
                and (
                    minimap_mask.shape[0] != minimap_bgr.shape[0]
                    or minimap_mask.shape[1] != minimap_bgr.shape[1]
                )
            )
            if size_changed:
                locked_circle_shape = None
                minimap_mask = None
                minimap_match_mask = None

            auto_circle = None
            if (
                MINIMAP_CIRCLE_AUTO_DETECT
                and locked_circle_shape is None
            ):
                auto_center, auto_radius = detect_minimap_circle(minimap_bgr)
                if auto_center is not None:
                    auto_circle = (auto_center, auto_radius)
                    if MINIMAP_CIRCLE_LOCK_ONCE:
                        locked_circle_shape = auto_circle
                        print(
                            '[INFO] adaptive minimap circle locked: '
                            f'center={auto_center}, radius={auto_radius}'
                        )

            center_to_use = None
            radius_to_use = None
            if locked_circle_shape is not None:
                center_to_use, radius_to_use = locked_circle_shape
                circle_ready = True
            elif auto_circle is not None:
                center_to_use, radius_to_use = auto_circle
                circle_ready = True
            elif (
                MINIMAP_CIRCLE_CENTER is not None
                or MINIMAP_CIRCLE_RADIUS is not None
                or not MINIMAP_CIRCLE_AUTO_DETECT
            ):
                center_to_use = MINIMAP_CIRCLE_CENTER
                radius_to_use = MINIMAP_CIRCLE_RADIUS
                circle_ready = True

            if circle_ready:
                need_rebuild = (
                    minimap_mask is None
                    or auto_circle is not None
                    or size_changed
                )
                if need_rebuild:
                    minimap_mask, mask_center, mask_radius = build_minimap_circle_mask(
                        minimap_bgr,
                        center=center_to_use,
                        radius=radius_to_use,
                    )
                    if locked_circle_shape is not None:
                        print(
                            '[INFO] minimap circle using locked shape: '
                            f'center={mask_center}, radius={mask_radius}'
                        )
                    elif auto_circle is not None:
                        print(
                            '[INFO] minimap circle adaptive update: '
                            f'center={mask_center}, radius={mask_radius}'
                        )
                    else:
                        print(
                            '[INFO] minimap circle fallback shape: '
                            f'center={mask_center}, radius={mask_radius}'
                        )
                minimap_match_mask = build_minimap_match_mask(
                    minimap_bgr,
                    circle_mask=minimap_mask,
                    center=mask_center,
                    radius=mask_radius,
                )
                minimap_for_match = minimap_bgr
            else:
                minimap_mask = None
                minimap_match_mask = None
                mask_center = None
                mask_radius = None
                minimap_for_match = minimap_bgr
        else:
            minimap_mask = None
            mask_center = None
            mask_radius = None
            minimap_match_mask = build_minimap_match_mask(
                minimap_bgr,
                circle_mask=None,
                center=None,
                radius=None,
            )
            minimap_for_match = minimap_bgr

        green_binary = None
        if locked_green_center is None and circle_ready:
            detected_green_center, green_binary = detect_green_marker_center(
                minimap_bgr,
                valid_mask=minimap_mask if MINIMAP_CIRCLE_MASK_ENABLED else None,
            )
            if detected_green_center is not None and GREEN_CENTER_LOCK_ENABLED:
                locked_green_center = (
                    int(detected_green_center[0]),
                    int(detected_green_center[1]),
                )
                print(f'[INFO] green center locked at {locked_green_center}')

        position_query_point = (
            _minimap_center_query_point(minimap_bgr, mask_center)
            if circle_ready
            else None
        )
        target_mask_for_match = (
            minimap_match_mask
            if minimap_match_mask is not None
            else (minimap_mask if MINIMAP_CIRCLE_MASK_ENABLED else None)
        )
        template_search_roi = _template_roi_from_center(
            last_roi_center,
            matcher.template_bgr.shape[:2],
        )

        match_t0 = time.perf_counter()
        if position_query_point is None:
            match = {
                'found': False,
                'corners': None,
                'center': None,
                'good_matches': 0,
                'inliers': 0,
                'inlier_ratio': 0.0,
                'result_img': None,
                'query_point': None,
                'homography': None,
                'inverse_homography': None,
                'target_scale': float(SIFT_TARGET_DOWNSCALE),
                'match_engine': 'none',
                'template_search_roi': template_search_roi,
                'template_roi_used': False,
                'template_roi_keypoints': 0,
            }
        else:
            build_debug_match = (
                TEMPLATE_WINDOW_ENABLED
                and ((frame_idx % max(1, int(TEMPLATE_WINDOW_UPDATE_EVERY_N_FRAMES))) == 0)
            )
            now_match_ts = time.perf_counter()
            if False and track_speed_px_s >= (TRACK_SLOWDOWN_SPEED_PX_PER_SEC * 1.5):
                    exact_refresh_n = 1                   # ✅ 快速移动→2帧刷新
            elif track_speed_px_s >= (TRACK_SLOWDOWN_SPEED_PX_PER_SEC * 0.8):
                    exact_refresh_n = 2                   # ✅ 中等速度→3帧刷新
            else:
                    exact_refresh_n = 4                   # ✅ 静止状态→5帧刷
            if track_speed_px_s >= (TRACK_SLOWDOWN_SPEED_PX_PER_SEC * 1.5):
                exact_refresh_n = 1
            elif track_speed_px_s >= (TRACK_SLOWDOWN_SPEED_PX_PER_SEC * 0.8):
                exact_refresh_n = 2
            else:
                exact_refresh_n = 4

            cache_age = now_match_ts - float(last_exact_match_ts)
            can_use_cached_exact = (
                last_exact_match is not None
                and last_exact_match.get('homography') is not None
                and int(last_exact_match.get('inliers', 0)) >= int(SIFT_EXACT_CACHE_MIN_INLIERS)
                and float(last_exact_match.get('inlier_ratio', 0.0)) >= float(MATCH_FILTER_MIN_INLIER_RATIO)
                and cache_age <= float(SIFT_EXACT_CACHE_MAX_AGE_SEC)
                and (frame_idx - int(last_exact_frame_idx)) < int(exact_refresh_n)
            )
            if can_use_cached_exact:
                match = _build_cached_match(
                    last_exact_match,
                    position_query_point,
                    matcher.template_bgr,
                    build_debug=build_debug_match,
                )
            else:
                match = matcher.locate(
                    minimap_for_match,
                    target_mask=target_mask_for_match,
                    query_point=position_query_point,
                    build_debug=build_debug_match,
                    template_search_roi=template_search_roi,
                )
                if (
                    match.get('homography') is not None
                    and str(match.get('match_engine', '')).startswith('exact')
                    and int(match.get('inliers', 0)) >= int(SIFT_EXACT_CACHE_MIN_INLIERS)
                    and float(match.get('inlier_ratio', 0.0)) >= float(MATCH_FILTER_MIN_INLIER_RATIO)
                ):
                    last_exact_match = dict(match)
                    last_exact_match_ts = now_match_ts
                    last_exact_frame_idx = frame_idx
            if match.get('homography') is not None:
                now_h = time.time()
                if now_h - last_h_log_time >= 1.5:
                    h_mat = match['homography']
                    print(
                        '[H] minimap->template '
                        f'[[{h_mat[0,0]:.4f},{h_mat[0,1]:.4f},{h_mat[0,2]:.2f}],'
                        f'[{h_mat[1,0]:.4f},{h_mat[1,1]:.4f},{h_mat[1,2]:.2f}],'+
                        f'[{h_mat[2,0]:.6f},{h_mat[2,1]:.6f},{h_mat[2,2]:.4f}]]'
                    )
                    last_h_log_time = now_h
        perf_match_ms = (time.perf_counter() - match_t0) * 1000.0

        filtered = (
            stabilizer.update(match)
            if MATCH_FILTER_ENABLED
            else {
                'found': bool(match.get('found')),
                'center': match.get('center'),
                'state': 'raw',
                'raw_center': match.get('center'),
                'raw_found': bool(match.get('found')),
                'inlier_ratio': float(match.get('inlier_ratio', 0.0)),
                'stale_frames': 0,
            }
        )
        track_now_ts = time.perf_counter()
        filtered_center = filtered.get('center')
        if filtered_center is not None:
            last_roi_center = (int(filtered_center[0]), int(filtered_center[1]))
            cur_track_center = np.array(filtered_center, dtype=np.float32)
            if last_track_center is not None:
                dt_track = float(track_now_ts - last_track_center_ts)
                if 0.003 <= dt_track <= 0.25:
                    inst_vel = (cur_track_center - last_track_center) / dt_track
                    if track_velocity is None:
                        track_velocity = inst_vel
                    else:
                        alpha_vel = 0.42 if str(match.get('match_engine', '')) == 'exact_cache' else 0.30
                        track_velocity = ((1.0 - alpha_vel) * track_velocity) + (alpha_vel * inst_vel)
                    track_speed_px_s = float(np.linalg.norm(track_velocity))
            last_track_center = cur_track_center
            last_track_center_ts = track_now_ts
        elif track_velocity is not None:
            track_velocity *= 0.92
            track_speed_px_s = float(np.linalg.norm(track_velocity))

        template_heading_info = None
        template_strong = False
        if direction_template_detector is not None and getattr(direction_template_detector, 'available', False):
            if (frame_idx % max(1, int(DIRTPL_DETECT_EVERY_N_FRAMES))) == 0:
                template_heading_info = direction_template_detector.detect(
                    minimap_bgr,
                    valid_mask=minimap_mask if MINIMAP_CIRCLE_MASK_ENABLED else None,
                )
                if template_heading_info is not None:
                    template_strong = (
                        int(template_heading_info.get('distance', 10**9)) <= int(DIRTPL_PRIMARY_STRONG_DISTANCE)
                        and float(template_heading_info.get('norm_distance', 1.0)) <= float(DIRTPL_PRIMARY_STRONG_NORM_DISTANCE)
                    )

        arrow_info = direction_detector.detect(
            minimap_bgr,
            valid_mask=minimap_mask if MINIMAP_CIRCLE_MASK_ENABLED else None,
        )
        heading_source = None
        heading_label = None
        heading_extra = ''
        now_heading = time.perf_counter()
        accepted_arrow = False

        if bool(DIRTPL_PRIMARY_PREFER_TEMPLATE) and template_strong and template_heading_info is not None:
            template_candidate = float(template_heading_info['angle'])
            fused_heading = template_candidate
            fused_source = 'template'
            if arrow_info is not None:
                arrow_candidate = float(arrow_info['angle'])
                arrow_delta = _angle_delta_deg(template_candidate, arrow_candidate)
                if arrow_delta <= float(DIRTPL_PRIMARY_OVERRIDE_MAX_DELTA_DEG):
                    fused_heading = _blend_bearing_deg(
                        template_candidate,
                        arrow_candidate,
                        primary_weight=float(DIRTPL_PRIMARY_BLEND_WEIGHT),
                    )
                    fused_source = 'template+arrow'
            if (
                last_real_heading_deg is None
                or _angle_delta_deg(fused_heading, last_real_heading_deg) <= max(float(DIRTPL_ACCEPT_DELTA_DEG), 95.0)
                or heading_miss_frames >= HEADING_MISS_MAX_FRAMES
            ):
                last_real_heading_deg = fused_heading
                last_heading_update_time = now_heading
                heading_miss_frames = 0
                heading_source = fused_source
                heading_label = str(template_heading_info.get('direction', ''))
                heading_extra = (
                    f" d={int(template_heading_info.get('distance', 0))}"
                    f" nd={float(template_heading_info.get('norm_distance', 0.0)):.2f}"
                    f" tw={float(DIRTPL_PRIMARY_BLEND_WEIGHT):.2f}"
                )

        if heading_source is None and arrow_info is not None:
            candidate_heading = float(arrow_info['angle'])
            if (
                last_real_heading_deg is None
                or _angle_delta_deg(candidate_heading, last_real_heading_deg) <= 38.0
                or heading_miss_frames >= HEADING_MISS_MAX_FRAMES
            ):
                last_real_heading_deg = candidate_heading
                last_heading_update_time = now_heading
                heading_miss_frames = 0
                accepted_arrow = True
                heading_source = 'arrow'
            else:
                heading_miss_frames += 1
        elif heading_source is None:
            heading_miss_frames += 1

        if heading_source is None and template_heading_info is not None:
            candidate_heading = float(template_heading_info['angle'])
            if (
                last_real_heading_deg is None
                or _angle_delta_deg(candidate_heading, last_real_heading_deg) <= float(DIRTPL_ACCEPT_DELTA_DEG)
                or heading_miss_frames >= HEADING_MISS_MAX_FRAMES
            ):
                last_real_heading_deg = candidate_heading
                last_heading_update_time = now_heading
                heading_miss_frames = 0
                heading_source = 'template'
                heading_label = str(template_heading_info.get('direction', ''))
                heading_extra = (
                    f" d={int(template_heading_info.get('distance', 0))}"
                    f" nd={float(template_heading_info.get('norm_distance', 0.0)):.2f}"
                )

        if (
            last_real_heading_deg is None
            or heading_miss_frames >= HEADING_MISS_MAX_FRAMES
            or (now_heading - last_heading_update_time) > HEADING_MAX_STALE_SEC
        ):
            heading_deg = None
            if heading_source is None:
                last_heading_source = None
                last_heading_label = None
                last_heading_extra = ''
        else:
            heading_deg = last_real_heading_deg
            if heading_source is None:
                heading_source = 'hold'
                heading_label = last_heading_label
                heading_extra = last_heading_extra
            else:
                last_heading_source = heading_source
                last_heading_label = heading_label
                last_heading_extra = heading_extra

        filtered_state = str(filtered.get('state', ''))
        nav_track_ok = bool(filtered.get('found'))
        if AUTONAV_PAUSE_ON_HOLD_STATE and filtered_state.startswith('hold'):
            nav_track_ok = False
        if nav_track_ok:
            map_center = filtered['center']
            predict_allowed = (
                filtered_state in ('init_lock', 'stable_follow', 'switch_lock', 'raw')
                and bool(filtered.get('raw_found'))
                and int(filtered.get('stale_frames', 0)) == 0
            )
            if (
                TRACK_PREDICT_ENABLED
                and predict_allowed
                and track_velocity is not None
                and filtered.get('center') is not None
            ):
                # ✅ 方案5: 增加SIFT延迟补偿
                sift_latency_sec = (float(perf_match_ms) / 1000.0) + 0.005  # 5ms裕度
                base_predict_dt = min(
                    float(TRACK_PREDICT_MAX_SEC),
                    max(0.0, (float(perf_capture_ms) + float(perf_match_ms)) / 1000.0),
                )
                # 高速移动时增加补偿
                if track_speed_px_s >= 100.0:
                    predict_dt = base_predict_dt * 1.3
                elif track_speed_px_s >= 50.0:
                    predict_dt = base_predict_dt * 1.2
                else:
                    predict_dt = base_predict_dt

                if predict_dt > 1e-4 and track_speed_px_s >= 8.0:
                    pred_xy = np.array(filtered['center'], dtype=np.float32) + (track_velocity * predict_dt)
                    map_center = (int(round(pred_xy[0])), int(round(pred_xy[1])))

        else:
            map_center = None

        spawn_route_state = {}
        with projector_lock:
            if (
                bool(ASTAR_AUTO_GOAL_ENABLE)
                and bool(SPAWN_ROUTE_AUTO_ENABLE)
                and spawn_route_planner is not None
                and astar_projector.ready
                and map_center is not None
            ):
                spawn_route_state = spawn_route_planner.ensure_route(astar_projector, map_center)
            guidance = (
                astar_projector.compute_guidance(map_center, heading_deg=heading_deg)
                if astar_projector.ready
                else {}
            )
        if guidance is None:
            guidance = {}
        if spawn_route_state:
            guidance['spawn_route'] = spawn_route_state

        total_track_latency_ms = float(perf_capture_ms + perf_match_ms)
        if TRACK_SLOWDOWN_ENABLED and guidance.get('target') is not None:
            latency_over = max(0.0, total_track_latency_ms - float(TRACK_SLOWDOWN_LATENCY_MS)) / max(1.0, float(TRACK_SLOWDOWN_LATENCY_MS))
            speed_over = max(0.0, float(track_speed_px_s) - float(TRACK_SLOWDOWN_SPEED_PX_PER_SEC)) / max(1.0, float(TRACK_SLOWDOWN_SPEED_PX_PER_SEC))
            forward_scale = 1.0 / (1.0 + 0.85 * latency_over + 0.65 * speed_over)
            forward_scale = float(np.clip(forward_scale, float(TRACK_SLOWDOWN_MIN_SCALE), 1.0))
        else:
            forward_scale = 1.0
        guidance['tracking_speed_scale'] = forward_scale
        guidance['tracking_speed_px_s'] = float(track_speed_px_s)
        guidance['tracking_latency_ms'] = total_track_latency_ms

        preview = minimap_bgr.copy()
        preview_mask = minimap_match_mask if minimap_match_mask is not None else minimap_mask
        if preview_mask is not None:
            dimmed = (preview // 4).astype(np.uint8)
            preview[preview_mask == 0] = dimmed[preview_mask == 0]
        if MINIMAP_CIRCLE_MASK_ENABLED and minimap_mask is not None:
            cv2.circle(
                preview,
                mask_center,
                mask_radius,
                (255, 255, 255),
                1,
                cv2.LINE_AA,
            )
        if position_query_point is not None:
            cv2.drawMarker(
                preview,
                position_query_point,
                (0, 255, 255),
                cv2.MARKER_TILTED_CROSS,
                14,
                1,
                cv2.LINE_AA,
            )
        if locked_green_center is not None:
            cv2.circle(preview, locked_green_center, 5, (0, 255, 0), 2, cv2.LINE_AA)
            cv2.drawMarker(
                preview,
                locked_green_center,
                (0, 255, 0),
                cv2.MARKER_CROSS,
                14,
                1,
                cv2.LINE_AA,
            )
            cv2.putText(
                preview,
                f'GREEN LOCK {locked_green_center}',
                (8, 48),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.5,
                (0, 255, 0),
                1,
                cv2.LINE_AA,
            )
        elif not circle_ready:
            cv2.putText(
                preview,
                'WAIT CIRCLE DETECT',
                (8, 48),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                (0, 255, 255),
                1,
                cv2.LINE_AA,
            )
        elif green_binary is not None:
            cv2.putText(
                preview,
                'NO GREEN MARKER',
                (8, 48),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                (0, 255, 255),
                1,
                cv2.LINE_AA,
            )
        if filtered.get('raw_center') is not None:
            raw_cx, raw_cy = filtered['raw_center']
            cv2.circle(preview, (int(raw_cx), int(raw_cy)), 3, (0, 165, 255), -1, cv2.LINE_AA)
        if filtered.get('center') is not None:
            cv2.drawMarker(
                preview,
                filtered['center'],
                (255, 255, 0),
                cv2.MARKER_CROSS,
                16,
                1,
                cv2.LINE_AA,
            )
        cv2.putText(
            preview,
            f"cap={perf_capture_ms:.1f}ms sift={perf_match_ms:.1f}ms scale={match.get('target_scale', 1.0):.2f}",
            (8, preview.shape[0] - 24),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (255, 255, 255),
            1,
            cv2.LINE_AA,
        )
        cv2.putText(
            preview,
            f"spd={track_speed_px_s:.0f}px/s slow={guidance.get('tracking_speed_scale', 1.0):.2f} eng={match.get('match_engine', '-')}",
            (8, preview.shape[0] - 8),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.42,
            (255, 255, 255),
            1,
            cv2.LINE_AA,
        )


        heading_line = 'heading=-- src=none'
        if heading_deg is not None:
            heading_line = f"heading={heading_deg:.1f} src={heading_source or 'hold'}"
            if heading_label:
                heading_line += f" dir={heading_label}"
            if heading_extra:
                heading_line += str(heading_extra)
        cv2.putText(
            preview,
            heading_line,
            (8, 66),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (255, 255, 0),
            1,
            cv2.LINE_AA,
        )

        if filtered['found']:
            msg = (
                f"LOCK map={filtered['center']} "
                f"query={position_query_point} "
                f"raw_map={filtered.get('raw_center')} "
                f"good={match['good_matches']} inliers={match['inliers']} "
                f"ratio={float(match.get('inlier_ratio', 0.0)):.2f} "
                f"roi={'Y' if match.get('template_roi_used') else 'N'} "
                f"state={filtered['state']}"
            )
            cv2.putText(
                preview,
                msg,
                (8, 24),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                (0, 255, 0),
                1,
                cv2.LINE_AA,
            )
        else:
            if not circle_ready:
                msg = 'NO LOCK wait_circle_detect'
            elif position_query_point is None:
                msg = f"NO LOCK query=None state={filtered['state']}"
            else:
                msg = (
                    f"NO LOCK query={position_query_point} "
                    f"good={match['good_matches']} inliers={match['inliers']} "
                    f"ratio={float(match.get('inlier_ratio', 0.0)):.2f} "
                    f"roi={'Y' if match.get('template_roi_used') else 'N'} "
                    f"state={filtered['state']}"
                )
            cv2.putText(
                preview,
                msg,
                (8, 24),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.5,
                (0, 0, 255),
                1,
                cv2.LINE_AA,
            )

        if TEMPLATE_WINDOW_ENABLED:
            refresh_template_view = (frame_idx % max(1, int(TEMPLATE_WINDOW_UPDATE_EVERY_N_FRAMES))) == 0
            if refresh_template_view:
                template_view = (
                    match['result_img'].copy()
                    if match['result_img'] is not None
                    else matcher.template_bgr.copy()
                )
                with projector_lock:
                    if astar_projector.ready:
                        template_view = astar_projector.draw_on(
                            template_view,
                            current_pos=map_center,
                            guidance=guidance,
                        )
                if match.get('center') is not None:
                    qx, qy = [int(round(v)) for v in match['center']]
                    cv2.drawMarker(
                        template_view,
                        (qx, qy),
                        (0, 255, 255),
                        cv2.MARKER_TILTED_CROSS,
                        22,
                        2,
                        cv2.LINE_AA,
                    )
                else:
                    cv2.putText(
                        template_view,
                        f"NO MATCH engine={match.get('match_engine', '-')}",
                        (10, 30),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.75,
                        (0, 0, 255),
                        2,
                        cv2.LINE_AA,
                    )
                cv2.putText(
                    template_view,
                    f"filter_state={filtered['state']} cap={perf_capture_ms:.1f}ms sift={perf_match_ms:.1f}ms",
                    (10, 58),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (0, 255, 255),
                    2,
                    cv2.LINE_AA,
                )
                last_template_view = template_view
        else:
            last_template_view = None

        nav_slot.write({
            'ts': time.perf_counter(),
            'frame_idx': frame_idx,
            'perf_capture_ms': float(perf_capture_ms),
            'perf_match_ms': float(perf_match_ms),
            'preview_frame': preview,
            'template_view': last_template_view.copy() if last_template_view is not None else None,
            'locked_green_center': locked_green_center,
            'circle_ready': bool(circle_ready),
            'green_binary_present': bool(green_binary is not None),
            'match': match,
            'filtered': filtered,
            'guidance': guidance,
            'map_center': map_center,
            'heading_deg': heading_deg,
            'heading_source': heading_source,
            'heading_label': heading_label,
            'template_heading_info': template_heading_info,
            'track_speed_px_s': float(track_speed_px_s),
            'msg': msg,
        })
        frame_idx += 1


def _combat_worker_loop(stop_event, hwnd_slot, capture_slot, combat_slot):
    autocombat = AutoCombatController(enabled=AUTO_COMBAT_ENABLED)
    if autocombat.enabled:
        print(f"[INFO] auto combat enabled: mode={AUTO_COMBAT_INFER_MODE}, model={autocombat.model_path}, full_window={AUTO_COMBAT_USE_GAME_WINDOW_FULL}")
    else:
        print(f"[WARN] auto combat disabled: {autocombat.error}")

    last_capture_version = 0
    try:
        while not stop_event.is_set():
            capture_packet, capture_version = capture_slot.read_if_newer(last_capture_version)
            if capture_packet is None:
                time.sleep(0.0025)
                continue
            last_capture_version = capture_version
            hwnd, _ = hwnd_slot.read()
            if hwnd is None:
                time.sleep(0.01)
                continue
            combat_state = autocombat.update(
                int(hwnd),
                allow_fire=True,
                frame=capture_packet.get('combat_input_frame'),
            )
            combat_slot.write({
                'ts': time.perf_counter(),
                'state': combat_state,
                'preview_frame': autocombat.get_preview_frame(),
            })
    finally:
        try:
            autocombat.close()
        except Exception:
            pass


def _apply_combat_mouse_move(dx, dy):
    dx = int(dx)
    dy = int(dy)
    if dx == 0 and dy == 0:
        return
    win32api.mouse_event(win32con.MOUSEEVENTF_MOVE, dx, dy, 0, 0)


def _apply_combat_left_click():
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(float(AUTO_COMBAT_CLICK_HOLD_SEC))
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def _tap_virtual_key_once(vk_code, hold_sec):
    hold_sec = float(max(0.0, hold_sec))
    vk_code = int(vk_code)
    win32api.keybd_event(vk_code, 0, 0, 0)
    try:
        if hold_sec > 0.0:
            time.sleep(hold_sec)
    finally:
        win32api.keybd_event(vk_code, 0, win32con.KEYEVENTF_KEYUP, 0)


def _tap_space_once(hold_sec):
    _tap_virtual_key_once(win32con.VK_SPACE, hold_sec)


def _tap_space_twice(hold_sec, interval_sec):
    interval_sec = float(max(0.0, interval_sec))
    _tap_space_once(hold_sec)
    if interval_sec > 0.0:
        time.sleep(interval_sec)
    _tap_space_once(hold_sec)


def _control_worker_loop(stop_event, hwnd_slot, capture_slot, nav_slot, combat_slot, control_slot, nav_enabled_slot):
    automove = AutoMoveController(enabled=AUTONAV_ENABLED)
    if not automove.enabled:
        automove.release_all()
    x_pressed = False
    last_capture_version = 0
    cached_blood_state = {}
    last_nav_version = 0
    cached_nav_packet = None
    last_combat_version = 0
    cached_combat_packet = None
    combat_lock_until = 0.0
    combat_nav_suppress_until = 0.0
    last_combat_num1_tap_ts = 0.0
    last_low_speed_double_space_ts = 0.0

    while not stop_event.is_set():
        hwnd, _ = hwnd_slot.read()
        nav_enabled, _ = nav_enabled_slot.read()
        nav_enabled = bool(AUTONAV_ENABLED if nav_enabled is None else nav_enabled)
        prev_enabled = bool(automove.enabled)
        automove.enabled = bool(nav_enabled)
        if prev_enabled and not automove.enabled:
            automove.release_all()

        capture_packet_new, capture_version = capture_slot.read_if_newer(last_capture_version)
        if capture_packet_new is not None:
            last_capture_version = capture_version
            cached_blood_state = dict(capture_packet_new.get('blood_state') or {})
        blood_state = cached_blood_state

        nav_packet_new, nav_version = nav_slot.read_if_newer(last_nav_version)
        nav_packet_fresh = nav_packet_new is not None
        if nav_packet_fresh:
            cached_nav_packet = nav_packet_new
            last_nav_version = nav_version
        nav_packet = cached_nav_packet

        combat_packet_new, combat_version = combat_slot.read_if_newer(last_combat_version)
        combat_packet_fresh = combat_packet_new is not None
        if combat_packet_fresh:
            cached_combat_packet = combat_packet_new
            last_combat_version = combat_version
        combat_packet = cached_combat_packet
        combat_state = (combat_packet or {}).get('state') or {}
        now_ts = time.perf_counter()
        game_window_valid = bool(hwnd is not None and win32gui.IsWindow(int(hwnd)))
        combat_runtime_active = bool(combat_state.get('enabled'))
        if (
            game_window_valid
            and bool(AUTO_COMBAT_NUM1_TAP_ENABLED)
            and combat_runtime_active
            and (now_ts - float(last_combat_num1_tap_ts)) >= float(AUTO_COMBAT_NUM1_TAP_INTERVAL_SEC)
        ):
            _tap_virtual_key_once(AUTO_COMBAT_NUM1_TAP_VK, AUTO_COMBAT_NUM1_TAP_HOLD_SEC)
            last_combat_num1_tap_ts = time.perf_counter()
        elif not combat_runtime_active:
            last_combat_num1_tap_ts = 0.0

        combat_target_now = bool(combat_state.get('enemy_found'))
        if combat_target_now:
            combat_lock_until = max(float(combat_lock_until), float(now_ts) + float(AUTO_COMBAT_LOCK_HOLD_SEC))
            combat_nav_suppress_until = max(float(combat_nav_suppress_until), float(now_ts) + float(AUTO_COMBAT_NAV_SUPPRESS_SEC))
        combat_has_target = bool(combat_target_now or (now_ts < float(combat_lock_until)))
        combat_mouse_exclusive = bool(combat_target_now or (now_ts < float(combat_nav_suppress_until)))

        if not game_window_valid:
            automove.release_all()
            nav_state = {
                'active': False,
                'reached_goal': False,
                'combat_pause': False,
                'mouse_dx': 0,
                'track_hold_w': False,
                'recovery_mode': None,
                'recovery_backoff': False,
                'recovery_jump': False,
                'sidestep_dir': 0,
                'heading_deg': None,
                'heading_error_deg': None,
                'angle_error_deg': None,
                'stuck_detected': False,
            }
        elif combat_mouse_exclusive:
            automove.release_all()
            if combat_target_now and bool(combat_packet_fresh) and (bool(combat_state.get('fresh_infer')) or bool(combat_state.get('continuation_move'))):
                _apply_combat_mouse_move(combat_state.get('aim_dx', 0), combat_state.get('aim_dy', 0))
                if bool(combat_state.get('fire_request')):
                    _apply_combat_left_click()
                    combat_state['fired'] = True
            nav_state = {
                'active': False,
                'reached_goal': False,
                'combat_pause': True,
                'combat_lock_active': bool(now_ts < float(combat_lock_until)),
                'combat_mouse_exclusive': True,
                'mouse_dx': 0,
                'track_hold_w': False,
                'recovery_mode': None,
                'recovery_backoff': False,
                'recovery_jump': False,
                'sidestep_dir': 0,
                'heading_deg': None if nav_packet is None else nav_packet.get('heading_deg'),
                'heading_error_deg': None,
                'angle_error_deg': None,
                'stuck_detected': False,
            }
        elif nav_packet is None:
            automove.release_all()
            nav_state = {
                'active': False,
                'reached_goal': False,
                'combat_pause': False,
                'mouse_dx': 0,
                'track_hold_w': False,
                'recovery_mode': None,
                'recovery_backoff': False,
                'recovery_jump': False,
                'sidestep_dir': 0,
                'heading_deg': None,
                'heading_error_deg': None,
                'angle_error_deg': None,
                'stuck_detected': False,
            }
        else:
            nav_packet_ts = float(nav_packet.get('ts', time.perf_counter()))
            nav_packet_age_sec = max(0.0, time.perf_counter() - nav_packet_ts)
            # Use heading/position exactly once per fresh navigation packet.
            # Re-emitting turns from the same cached packet can over-steer and create circles
            # because the control loop is much faster than heading refresh.
            nav_state = automove.update(
                int(hwnd),
                nav_packet.get('map_center'),
                dict(nav_packet.get('guidance') or {}),
                heading_deg=nav_packet.get('heading_deg'),
                allow_mouse_turn=bool(nav_packet_fresh),
            )
            nav_state['combat_pause'] = False
            nav_state['nav_packet_fresh'] = bool(nav_packet_fresh)
            nav_state['nav_packet_age_ms'] = float(nav_packet_age_sec * 1000.0)

        low_speed_double_space_triggered = False
        if (
            bool(AUTONAV_LOW_SPEED_DOUBLE_SPACE_ENABLED)
            and bool(nav_packet_fresh)
            and (nav_packet is not None)
            and bool(nav_enabled)
            and (not combat_mouse_exclusive)
            and (not bool(nav_state.get('reached_goal')))
            and (nav_state.get('recovery_mode') is None)
            and (not bool(getattr(automove, 'space_pressed', False)))
        ):
            speed_value = nav_packet.get('track_speed_px_s')
            if speed_value is None:
                guidance_value = nav_packet.get('guidance') or {}
                if isinstance(guidance_value, dict):
                    speed_value = guidance_value.get('tracking_speed_px_s')
            speed_px_s = None
            try:
                if speed_value is not None:
                    speed_px_s = float(speed_value)
            except (TypeError, ValueError):
                speed_px_s = None

            if (
                speed_px_s is not None
                and speed_px_s < float(AUTONAV_LOW_SPEED_DOUBLE_SPACE_THRESHOLD_PX_S)
                and bool(nav_state.get('active') or nav_state.get('track_hold_w'))
                and (now_ts - float(last_low_speed_double_space_ts)) >= float(AUTONAV_LOW_SPEED_DOUBLE_SPACE_COOLDOWN_SEC)
            ):
                _tap_space_twice(
                    AUTONAV_LOW_SPEED_DOUBLE_SPACE_HOLD_SEC,
                    AUTONAV_LOW_SPEED_DOUBLE_SPACE_INTERVAL_SEC,
                )
                last_low_speed_double_space_ts = time.perf_counter()
                low_speed_double_space_triggered = True
                print(f"[NAV] low speed={speed_px_s:.2f}px/s < {AUTONAV_LOW_SPEED_DOUBLE_SPACE_THRESHOLD_PX_S:.1f}, tap SPACE x2")

        should_hold_x = False
        try:
            hwnd_valid_for_x = (hwnd is not None) and win32gui.IsWindow(int(hwnd))
        except Exception:
            hwnd_valid_for_x = False

        if hwnd_valid_for_x and bool(BLOOD_OCR_ENABLED):
            current_value = blood_state.get('current') if isinstance(blood_state, dict) else None
            if bool(blood_state.get('valid')) and (current_value is not None):
                try:
                    should_hold_x = int(current_value) < int(BLOOD_TRIGGER_CURRENT_LT)
                except Exception:
                    should_hold_x = False

        if should_hold_x and (not x_pressed):
            win32api.keybd_event(BLOOD_X_KEY_VK, 0, 0, 0)
            x_pressed = True
            print(
                f"[BLOOD] current={blood_state.get('current')}/{blood_state.get('maximum')} "
                f"< {int(BLOOD_TRIGGER_CURRENT_LT)}, hold X"
            )
        elif (not should_hold_x) and x_pressed:
            win32api.keybd_event(BLOOD_X_KEY_VK, 0, win32con.KEYEVENTF_KEYUP, 0)
            x_pressed = False
            if isinstance(blood_state, dict) and blood_state.get('valid'):
                print(
                    f"[BLOOD] current={blood_state.get('current')}/{blood_state.get('maximum')} "
                    f">= {int(BLOOD_TRIGGER_CURRENT_LT)}, release X"
                )
            else:
                print("[BLOOD] state unavailable, release X")

        nav_state['blood_x_hold'] = bool(x_pressed)
        if isinstance(blood_state, dict):
            nav_state['blood_current'] = blood_state.get('current')
            nav_state['blood_maximum'] = blood_state.get('maximum')
            nav_state['blood_valid'] = bool(blood_state.get('valid'))
        nav_state['low_speed_double_space'] = bool(low_speed_double_space_triggered)

        control_slot.write({
            'ts': time.perf_counter(),
            'enabled': bool(automove.enabled),
            'nav_state': nav_state,
            'combat_state': dict(combat_state),
            'blood_state': dict(blood_state) if isinstance(blood_state, dict) else {},
        })
        time.sleep(0.010)

    automove.release_all()
    if x_pressed:
        win32api.keybd_event(BLOOD_X_KEY_VK, 0, win32con.KEYEVENTF_KEYUP, 0)


def run_realtime_minimap_matching(
    template_path,
    astar_map_path=ASTAR_MAP_IMAGE,
    route_source_path=VISUAL_ASTAR_ROUTE_SOURCE,
    route_binarize_threshold=VISUAL_ASTAR_BIN_THRESHOLD,
    window_keywords=None,
    minimap_relative_rect=MINIMAP_RELATIVE_RECT,
    min_match_count=10,
    ratio=0.75,
    search_timeout=45,
    frame_interval=(1.0 / PREVIEW_TARGET_FPS),
):
    matcher = SiftTemplateMatcher(
        template_path=template_path,
        min_match_count=min_match_count,
        ratio=ratio,
    )
    stabilizer = MatchStabilizer()
    astar_projector, astar_map_path = _build_astar_projector(
        astar_map_path=astar_map_path,
        route_source_path=route_source_path,
        route_binarize_threshold=route_binarize_threshold,
        template_shape=matcher.template_bgr.shape[:2],
    )
    direction_detector = MinimapArrowDirectionDetector()
    direction_template_detector = DirectionTemplateHeadingDetector()
    spawn_route_planner = SpawnRouteAutoPlanner(template_path, matcher.template_bgr)
    projector_lock = threading.RLock()

    print(f"[INFO] template loaded: {template_path}")
    if astar_projector.ready:
        print(
            '[INFO] A* grid loaded: '
            f'{astar_map_path}, grid={astar_projector.grid_w}x{astar_projector.grid_h}, '
            f'cell={ASTAR_GRID_CELL_SIZE}px'
        )
        print(
            '[INFO] A* grid params: '
            f'white_walkable={ASTAR_WHITE_IS_WALKABLE}, '
            f'walkable_min_ratio={ASTAR_WALKABLE_MIN_RATIO:.3f}, '
            f'obstacle_inflate={ASTAR_OBSTACLE_INFLATE_PX}, '
            f'open_kernel={ASTAR_WALKABLE_OPEN_KERNEL}'
        )
    else:
        print(f'[WARN] A* disabled: {astar_projector.error}')
    print(f"[INFO] realtime target = game client left-top rect {minimap_relative_rect} (relative)")
    print('[INFO] positioning point = locked minimap center projected by Homography')
    print('[INFO] minimap circle mode: adaptive detect + lock once, no shape/crop change after lock')
    print(
        '[INFO] SIFT gate: '
        f"good>={int(MATCH_FILTER_MIN_GOOD_MATCHES)}, "
        f"inliers>={int(MATCH_FILTER_MIN_INLIERS)}, "
        f"ratio>={float(MATCH_FILTER_MIN_INLIER_RATIO):.2f}, "
        f"max_jump={float(MATCH_FILTER_MAX_JUMP_PX):.1f}px, "
        f"ema_alpha={float(MATCH_FILTER_EMA_ALPHA):.2f}"
    )
    print(
        '[INFO] map ROI: '
        f"enabled={bool(MATCH_ROI_ENABLED)}, radius={int(MATCH_ROI_RADIUS_PX)}px, "
        f"min_keypoints={int(MATCH_ROI_MIN_KEYPOINTS)}"
    )
    print('[INFO] order: capture thread -> nav thread -> control thread, combat thread parallel')
    print(f'[INFO] preview target fps={1.0 / max(frame_interval, 1e-6):.2f}')
    print(f'[INFO] match filter enabled={MATCH_FILTER_ENABLED}')
    print(f"[INFO] auto navigation enabled={AUTONAV_ENABLED} (press 'p' to toggle)")
    if BLOOD_OCR_ENABLED and BLOOD_TEMPLATE_PATH and os.path.exists(BLOOD_TEMPLATE_PATH):
        print(
            f"[INFO] blood OCR enabled: template={os.path.basename(BLOOD_TEMPLATE_PATH)}, "
            f"trigger current<{int(BLOOD_TRIGGER_CURRENT_LT)} -> hold X"
        )
    else:
        print("[WARN] blood OCR disabled: missing PNG/blood.png or feature turned off")
    print('[INFO] control thread interval=10ms, latest-only slots enabled')
    print(f'[INFO] direction template priority={"HIGH" if DIRTPL_PRIMARY_PREFER_TEMPLATE else "NORMAL"}, blend={float(DIRTPL_PRIMARY_BLEND_WEIGHT):.2f}')
    print(f"[INFO] astar1 angle/distance bridge={'ON' if ASTAR1_EXT is not None else 'OFF(fallback)'}")
    direction_template_path = direction_template_detector.template_path
    if direction_template_detector.available and direction_template_path:
        print(
            '[INFO] direction template fallback=ON '
            f"file={os.path.basename(direction_template_path)} "
            f"templates={len(direction_template_detector.templates)}"
        )
    else:
        print('[WARN] direction template fallback=OFF (template txt missing or invalid)')

    window_info = wait_for_game_window(
        keywords=window_keywords,
        timeout=search_timeout,
        strict_title=GAME_WINDOW_TITLE_EXACT,
        strict_class=GAME_WINDOW_CLASS_EXACT,
        process_name_keywords=GAME_PROCESS_NAME_KEYWORDS,
    )
    if window_info is None:
        raise TimeoutError(
            f'Game window not found in {search_timeout}s, keywords={window_keywords}'
        )

    hwnd = window_info['hwnd']
    print(
        f"[INFO] game window found: hwnd={hwnd}, title='{window_info['title']}', "
        f"size={window_info['width']}x{window_info['height']}, "
        f"pid={window_info.get('pid')}, process={window_info.get('process_name')}, "
        f"class={window_info.get('class_name')}"
    )

    if TEMPLATE_WINDOW_ENABLED:
        cv2.namedWindow('template_match_result', cv2.WINDOW_NORMAL)
        cv2.setMouseCallback('template_match_result', _build_threadsafed_mouse_callback(astar_projector, projector_lock))
    if AUTO_COMBAT_PREVIEW_ENABLED:
        cv2.namedWindow(AUTO_COMBAT_PREVIEW_WINDOW_NAME, cv2.WINDOW_NORMAL)

    print("[INFO] Press 'q' or ESC in OpenCV window to quit.")

    stop_event = threading.Event()
    hwnd_slot = LatestSlot()
    capture_slot = LatestSlot()
    nav_slot = LatestSlot()
    combat_slot = LatestSlot()
    control_slot = LatestSlot()
    nav_enabled_slot = LatestSlot()

    hwnd_slot.write(int(hwnd))
    nav_enabled_slot.write(bool(AUTONAV_ENABLED and astar_projector.ready))

    workers = [
        threading.Thread(
            target=_capture_worker_loop,
            name='capture_worker',
            daemon=True,
            args=(stop_event, hwnd_slot, capture_slot, minimap_relative_rect, frame_interval),
        ),
        threading.Thread(
            target=_nav_worker_loop,
            name='nav_worker',
            daemon=True,
            args=(stop_event, capture_slot, nav_slot, matcher, stabilizer, direction_detector, direction_template_detector, astar_projector, spawn_route_planner, projector_lock),
        ),
        threading.Thread(
            target=_combat_worker_loop,
            name='combat_worker',
            daemon=True,
            args=(stop_event, hwnd_slot, capture_slot, combat_slot),
        ),
        threading.Thread(
            target=_control_worker_loop,
            name='control_worker',
            daemon=True,
            args=(stop_event, hwnd_slot, capture_slot, nav_slot, combat_slot, control_slot, nav_enabled_slot),
        ),
    ]

    for worker in workers:
        worker.start()

    last_log_time = 0.0
    last_perf_log_time = 0.0
    last_nav_packet = None
    last_combat_packet = None
    last_control_packet = None
    last_ui_sift_preview_write_ts = 0.0

    try:
        while True:
            ui_t0 = time.perf_counter()
            hwnd_value, _ = hwnd_slot.read()
            if hwnd_value is None or (not win32gui.IsWindow(int(hwnd_value))):
                print('[WARN] window handle invalid, reacquiring...')
                window_info = wait_for_game_window(
                    keywords=window_keywords,
                    timeout=search_timeout,
                    strict_title=GAME_WINDOW_TITLE_EXACT,
                    strict_class=GAME_WINDOW_CLASS_EXACT,
                    process_name_keywords=GAME_PROCESS_NAME_KEYWORDS,
                )
                if window_info is None:
                    raise TimeoutError('Window lost and reacquire timed out.')
                hwnd = window_info['hwnd']
                hwnd_slot.write(int(hwnd))
                print(f"[INFO] reacquired window: hwnd={hwnd}, title='{window_info['title']}'")

            nav_packet, _ = nav_slot.read()
            combat_packet, _ = combat_slot.read()
            control_packet, _ = control_slot.read()
            if nav_packet is not None:
                last_nav_packet = nav_packet
            if combat_packet is not None:
                last_combat_packet = combat_packet
            if control_packet is not None:
                last_control_packet = control_packet

            nav_view = last_nav_packet or {}
            combat_view = last_combat_packet or {}
            control_view = last_control_packet or {}
            combat_state = combat_view.get('state') or {}
            nav_state = control_view.get('nav_state') or {}
            nav_enabled = bool((nav_enabled_slot.read()[0]))

            preview_frame = nav_view.get('preview_frame')
            if preview_frame is not None:
                cv2.imshow('minimap_live_300x300', preview_frame)

            if TEMPLATE_WINDOW_ENABLED:
                template_view = nav_view.get('template_view')
                if template_view is not None:
                    template_vis = template_view.copy()
                    combat_line = (
                        f"combat={'ON' if combat_state.get('enabled') else 'OFF'} "
                        f"enemy={'Y' if combat_state.get('enemy_found') else 'N'} "
                        f"fire={'Y' if combat_state.get('fired') else 'N'} "
                        f"cls={combat_state.get('target_class_name') or '-'} "
                        f"conf={combat_state.get('target_conf', 0.0):.2f} "
                        f"aim=({combat_state.get('aim_dx', 0)},{combat_state.get('aim_dy', 0)})"
                    )
                    cv2.putText(
                        template_vis,
                        combat_line,
                        (10, 114),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.62,
                        (0, 80, 255) if combat_state.get('enemy_found') else ((0, 200, 200) if combat_state.get('enabled') else (100, 100, 100)),
                        2,
                        cv2.LINE_AA,
                    )
                    guidance = nav_view.get('guidance') or {}
                    nav_line = (
                        f"autonav={'ON' if nav_enabled else 'OFF'} "
                        f"active={'Y' if nav_state.get('active') else 'N'} "
                        f"holdW={'Y' if nav_state.get('track_hold_w') else 'N'} "
                        f"rec={nav_state.get('recovery_mode') or '-'} "
                        f"side={'R' if nav_state.get('sidestep_dir', 0) > 0 else ('L' if nav_state.get('sidestep_dir', 0) < 0 else '-')} "
                        f"bck={'Y' if nav_state.get('recovery_backoff') else 'N'} "
                        f"jmp={'Y' if nav_state.get('recovery_jump') else 'N'} "
                        f"head={0.0 if nav_state.get('heading_deg') is None else nav_state.get('heading_deg'):.1f}deg "
                        f"idx={-1 if guidance.get('path_idx') is None else guidance.get('path_idx')} "
                        f"path_h={0.0 if guidance.get('path_heading_bearing') is None else guidance.get('path_heading_bearing'):.1f}deg "
                        f"tgt_b={0.0 if guidance.get('target_bearing') is None else guidance.get('target_bearing'):.1f}deg "
                        f"tgt_d={0.0 if guidance.get('target_distance') is None else guidance.get('target_distance'):.1f} "
                        f"cte={0.0 if guidance.get('cross_track_error') is None else guidance.get('cross_track_error'):.1f}px "
                        f"herr={0.0 if nav_state.get('heading_error_deg') is None else nav_state.get('heading_error_deg'):.1f}deg "
                        f"err={0.0 if nav_state.get('angle_error_deg') is None else nav_state.get('angle_error_deg'):.1f}deg "
                        f"dx={nav_state.get('mouse_dx', 0)} "
                        f"lim={'Y' if nav_state.get('near_route_turn_limited') else 'N'} "
                        f"spc2={'Y' if nav_state.get('low_speed_double_space') else 'N'}"
                    )
                    if guidance.get('distance_to_goal') is not None:
                        nav_line += f" goal_d={guidance['distance_to_goal']:.1f}"
                    spawn_route = guidance.get('spawn_route') or {}
                    if spawn_route.get('active'):
                        nav_line += (
                            f" spawn={spawn_route.get('spawn')}"
                            f"->{spawn_route.get('goal_side')}"
                        )
                    if guidance.get('heading_error_to_path') is not None:
                        nav_line += f" path_err={guidance['heading_error_to_path']:.1f}"
                    if nav_state.get('stuck_detected'):
                        nav_line += (
                            f" stuck={0.0 if nav_state.get('stuck_disp_px') is None else nav_state.get('stuck_disp_px'):.1f}px"
                            f" fwd={0.0 if nav_state.get('stuck_forward_progress_px') is None else nav_state.get('stuck_forward_progress_px'):.1f}px"
                            f" lat={0.0 if nav_state.get('stuck_lateral_disp_px') is None else nav_state.get('stuck_lateral_disp_px'):.1f}px"
                        )
                    cv2.putText(
                        template_vis,
                        nav_line,
                        (10, 86),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.58,
                        (0, 255, 0) if nav_enabled else (160, 160, 160),
                        2,
                        cv2.LINE_AA,
                    )
                    last_ui_sift_preview_write_ts = _write_ui_sift_preview(
                        template_vis,
                        last_ui_sift_preview_write_ts,
                    )
                    cv2.imshow('template_match_result', template_vis)

            if AUTO_COMBAT_PREVIEW_ENABLED:
                combat_preview_frame = combat_view.get('preview_frame')
                if combat_preview_frame is not None:
                    cv2.imshow(AUTO_COMBAT_PREVIEW_WINDOW_NAME, combat_preview_frame)

            key = cv2.waitKey(1) & 0xFF
            if key in (ord('q'), 27):
                break
            if key == ord('p'):
                nav_enabled = not nav_enabled
                nav_enabled_slot.write(nav_enabled)
                print(f"[INFO] auto navigation -> {'ON' if nav_enabled else 'OFF'}")
            if key == ord('r'):
                with projector_lock:
                    astar_projector.reset_goal()
                    if spawn_route_planner is not None:
                        spawn_route_planner.reset()
                print('[INFO] A* start/end reset')

            now = time.time()
            if now - last_log_time >= 0.8 and last_nav_packet is not None:
                filtered = nav_view.get('filtered') or {}
                msg = nav_view.get('msg') or ''
                suppress_log = (
                    (not filtered.get('found'))
                    and (filtered.get('state') == 'lost')
                )
                if not suppress_log and msg:
                    guidance = nav_view.get('guidance') or {}
                    nav_log = ''
                    if nav_enabled and guidance.get('target') is not None:
                        nav_log = (
                            f" | nav target={guidance['target']} "
                            f"goal={guidance.get('goal')} "
                            f"goal_d={guidance.get('distance_to_goal', 0.0):.1f} "
                            f"path_len={guidance.get('path_len', 0)} "
                            f"holdW={'Y' if nav_state.get('track_hold_w') else 'N'} "
                            f"rec={nav_state.get('recovery_mode') or '-'} "
                            f"bck={'Y' if nav_state.get('recovery_backoff') else 'N'} "
                            f"jmp={'Y' if nav_state.get('recovery_jump') else 'N'} "
                            f"heading={0.0 if nav_state.get('heading_deg') is None else nav_state.get('heading_deg'):.1f}deg "
                            f"path_err={0.0 if guidance.get('heading_error_to_path') is None else guidance.get('heading_error_to_path'):.1f}deg "
                            f"err={0.0 if nav_state.get('angle_error_deg') is None else nav_state.get('angle_error_deg'):.1f}deg"
                        )
                        spawn_route = guidance.get('spawn_route') or {}
                        if spawn_route.get('active'):
                            nav_log += (
                                f" spawn={spawn_route.get('spawn')}"
                                f"->{spawn_route.get('goal_side')}"
                            )
                    print(msg + nav_log)
                if now - last_perf_log_time >= PERF_LOG_INTERVAL_SEC:
                    match = nav_view.get('match') or {}
                    print(
                        f"[PERF] cap={nav_view.get('perf_capture_ms', 0.0):.2f}ms "
                        f"sift={nav_view.get('perf_match_ms', 0.0):.2f}ms "
                        f"engine={match.get('match_engine', '-')} scale={match.get('target_scale', 1.0):.2f} "
                        f"speed={nav_view.get('track_speed_px_s', 0.0):.1f}px/s slow={(nav_view.get('guidance') or {}).get('tracking_speed_scale', 1.0):.2f} "
                        f"found={bool(match.get('found'))} "
                        f"good={match.get('good_matches', 0)} "
                        f"inliers={match.get('inliers', 0)} "
                        f"ratio={float(match.get('inlier_ratio', 0.0)):.2f} "
                        f"roi={'Y' if match.get('template_roi_used') else 'N'} "
                        f"combat={'Y' if combat_state.get('enemy_found') else 'N'} fired={'Y' if combat_state.get('fired') else 'N'}"
                    )
                    last_perf_log_time = now
                last_log_time = now

            sleep_left = min(0.01, max(0.0, frame_interval - (time.perf_counter() - ui_t0)))
            if sleep_left > 0:
                time.sleep(sleep_left)
    finally:
        stop_event.set()
        for worker in workers:
            worker.join(timeout=1.5)
        _release_printwindow_context()
        _release_mss_context()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    TEMPLATE_IMG = paths.template_path("sift_main.png")

    if not os.path.exists(TEMPLATE_IMG):
        print(f"[ERROR] template does not exist: {TEMPLATE_IMG}")
    else:
        run_realtime_minimap_matching(
            template_path=TEMPLATE_IMG,
            astar_map_path=ASTAR_MAP_IMAGE,
            route_source_path=VISUAL_ASTAR_ROUTE_SOURCE,
            route_binarize_threshold=VISUAL_ASTAR_BIN_THRESHOLD,
            window_keywords=DEFAULT_GAME_WINDOW_KEYWORDS,
            minimap_relative_rect=MINIMAP_RELATIVE_RECT,
            min_match_count=10,
            ratio=0.75,
            search_timeout=45,
            frame_interval=(1.0 / PREVIEW_TARGET_FPS),
        )
