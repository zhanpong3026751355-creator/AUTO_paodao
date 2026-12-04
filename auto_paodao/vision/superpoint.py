# -*- coding: utf-8 -*-
"""Pure SuperPoint ONNX feature matcher for minimap -> template homography.

This module is intended to replace the runtime navigation SIFT layer while
keeping the existing ROI / query_point / homography / A* integration intact.

Supported model signatures:
1) explicit outputs: keypoints / scores / descriptors
2) original dense SuperPoint outputs: semi / desc
"""

from __future__ import annotations

import os
from typing import Any

import cv2
from auto_paodao.vision.image_io import imread, imwrite
import numpy as np
import onnxruntime as ort


_BAD_MODEL_NAME_TOKENS = (
    'matcher',
    'log_assignment',
    'assignment',
    'matching_scores',
    'matches',
    'superglue',
    'lightglue',
)


def _dim_to_int(value: Any) -> int | None:
    if isinstance(value, (int, np.integer)):
        iv = int(value)
        return iv if iv > 0 else None
    return None


def _resolve_square_size_from_shape(shape, fallback_size: int | None = None) -> int:
    shape = list(shape or [])
    dims = [_dim_to_int(v) for v in shape]
    if len(dims) == 4:
        if dims[1] == 1 and dims[2] and dims[3] and dims[2] == dims[3]:
            return int(dims[2])
        if dims[3] == 1 and dims[1] and dims[2] and dims[1] == dims[2]:
            return int(dims[1])
        hw = [d for d in dims[1:] if d is not None]
        for d in hw:
            if hw.count(d) >= 2:
                return int(d)
    if fallback_size is not None and int(fallback_size) > 0:
        return int(fallback_size)
    return 512


def _build_ort_providers(preference: str = 'cuda') -> list[str]:
    available = set(ort.get_available_providers())
    pref = str(preference or 'cuda').strip().lower()
    ordered: list[str] = []
    if pref in {'cuda', 'gpu', 'onnx-gpu'}:
        candidates = ['CUDAExecutionProvider', 'DmlExecutionProvider', 'CPUExecutionProvider']
    elif pref in {'dml', 'directml'}:
        candidates = ['DmlExecutionProvider', 'CUDAExecutionProvider', 'CPUExecutionProvider']
    else:
        candidates = ['CPUExecutionProvider']
    for name in candidates:
        if name in available:
            ordered.append(name)
    if not ordered:
        ordered = ['CPUExecutionProvider']
    return ordered


class SuperPointONNXMatcher:
    def __init__(
        self,
        template_path: str,
        model_path: str,
        min_match_count: int = 10,
        ratio: float = 0.75,
        provider_preference: str = 'cuda',
        input_size: int | None = None,
        fast_max_keypoints: int = 768,
        exact_max_keypoints: int = 1536,
        keypoint_threshold: float = 0.0035,
        target_downscale: float = 0.85,
        mask_crop_pad: int = 6,
        ransac_reproj_thresh: float = 4.0,
        exact_ransac_reproj_thresh: float = 4.5,
        mask_crop_enabled: bool = True,
        querypoint_disable_mask_crop: bool = False,
    ):
        self.template_path = str(template_path)
        self.model_path = str(model_path)
        self.min_match_count = int(min_match_count)
        self.ratio = float(ratio)
        self.fast_max_keypoints = max(64, int(fast_max_keypoints))
        self.exact_max_keypoints = max(self.fast_max_keypoints, int(exact_max_keypoints))
        self.keypoint_threshold = float(keypoint_threshold)
        self.target_downscale = float(target_downscale)
        self.mask_crop_pad = max(0, int(mask_crop_pad))
        self.ransac_reproj_thresh = float(ransac_reproj_thresh)
        self.exact_ransac_reproj_thresh = float(exact_ransac_reproj_thresh)
        self.mask_crop_enabled = bool(mask_crop_enabled)
        self.querypoint_disable_mask_crop = bool(querypoint_disable_mask_crop)
        self.requested_providers = _build_ort_providers(provider_preference)
        self.session: ort.InferenceSession | None = None
        self.active_provider = ''
        self.input_name = ''
        self.input_shape: list[Any] = []
        self.input_size = int(input_size) if input_size is not None else 512

        self.template_bgr = imread(self.template_path)
        if self.template_bgr is None:
            raise ValueError(f'Template image read failed: {self.template_path}')
        if not self.model_path or (not os.path.exists(self.model_path)):
            raise FileNotFoundError(
                f'SuperPoint ONNX model missing: {self.model_path}. '
                'Place a pure SuperPoint model such as ./superpoint.onnx next to the script.'
            )

        self._open_session_with_fallback(fallback_input_size=input_size)
        self.template_feats_exact = self._extract_features_from_bgr(
            self.template_bgr,
            mask=None,
            max_keypoints=self.exact_max_keypoints,
        )
        self.template_feats_fast = self._subset_features(self.template_feats_exact, self.fast_max_keypoints)
        if self.template_feats_exact['count'] < 4:
            raise ValueError(
                f"Template keypoints are too few: {self.template_feats_exact['count']} in {self.template_path}"
            )
        print(
            f"[SP] template features: exact={self.template_feats_exact['count']} fast={self.template_feats_fast['count']} "             f"input={self.input_size} provider={self.active_provider}"
        )
        self.bf = cv2.BFMatcher(cv2.NORM_L2, crossCheck=False)

    @staticmethod
    def _empty_result(query_point=None, good_matches=0, inliers=0, extra=None):
        result = {
            'found': False,
            'corners': None,
            'center': None,
            'good_matches': int(good_matches),
            'inliers': int(inliers),
            'result_img': None,
            'query_point': query_point,
            'homography': None,
            'inverse_homography': None,
            'crop_offset': (0, 0),
            'target_shape': None,
            'scaled_shape': None,
            'target_scale': 1.0,
            'match_engine': 'none',
        }
        if extra:
            result.update(extra)
        return result

    def _open_session_with_fallback(self, fallback_input_size: int | None):
        errors: list[str] = []
        for provider in self.requested_providers:
            try:
                sess = ort.InferenceSession(self.model_path, providers=[provider])
                input_metas = sess.get_inputs()
                output_metas = sess.get_outputs()
                self._validate_model_signature(input_metas, output_metas)
                self.session = sess
                self.active_provider = provider
                self.input_name = input_metas[0].name
                self.input_shape = list(getattr(input_metas[0], 'shape', []) or [])
                self.input_size = _resolve_square_size_from_shape(self.input_shape, fallback_input_size)
                # warmup parse
                dummy = np.zeros((1, 1, self.input_size, self.input_size), dtype=np.float32)
                outputs = self.session.run(None, {self.input_name: dummy})
                self._parse_outputs(outputs, output_metas, max_keypoints=32)
                return
            except Exception as exc:
                errors.append(f'{provider}: {exc}')
        raise RuntimeError('Failed to open SuperPoint ONNX session: ' + '; '.join(errors))

    def _validate_model_signature(self, input_metas, output_metas):
        input_names = [str(getattr(meta, 'name', '') or '').lower() for meta in (input_metas or [])]
        output_names = [str(getattr(meta, 'name', '') or '').lower() for meta in (output_metas or [])]
        all_names = input_names + output_names
        suspicious = [name for name in all_names if any(tok in name for tok in _BAD_MODEL_NAME_TOKENS)]
        if suspicious:
            raise ValueError(
                'Detected a matcher-style ONNX graph, not a pure SuperPoint feature extractor. '
                f'Suspicious IO names: {suspicious}. '
                'Please use a pure SuperPoint model whose outputs are keypoints/scores/descriptors or semi/desc.'
            )
        if len(input_metas) != 1:
            raise ValueError(
                'Pure SuperPoint extractor must have exactly 1 image input, '
                f'but this model has {len(input_metas)} inputs.'
            )
        input_shape = list(getattr(input_metas[0], 'shape', []) or [])
        if len(input_shape) != 4:
            raise ValueError(
                f'Unsupported SuperPoint input rank: shape={input_shape}. Expected 4D image tensor.'
            )

    @staticmethod
    def _subset_features(feats: dict[str, Any], limit: int) -> dict[str, Any]:
        limit = max(1, int(limit))
        count = int(feats.get('count', 0))
        if count <= limit:
            return {
                'keypoints': np.asarray(feats['keypoints'], dtype=np.float32).copy(),
                'scores': np.asarray(feats['scores'], dtype=np.float32).copy(),
                'descriptors': np.asarray(feats['descriptors'], dtype=np.float32).copy(),
                'count': count,
            }
        scores = np.asarray(feats['scores'], dtype=np.float32)
        idx = np.argsort(-scores)[:limit]
        return {
            'keypoints': np.asarray(feats['keypoints'], dtype=np.float32)[idx].copy(),
            'scores': scores[idx].copy(),
            'descriptors': np.asarray(feats['descriptors'], dtype=np.float32)[idx].copy(),
            'count': int(len(idx)),
        }

    @staticmethod
    def _normalize_desc(desc: np.ndarray) -> np.ndarray:
        desc = np.asarray(desc, dtype=np.float32)
        if desc.ndim == 1:
            desc = desc[None, :]
        norms = np.linalg.norm(desc, axis=1, keepdims=True)
        norms = np.maximum(norms, 1e-8)
        return desc / norms

    @staticmethod
    def _is_keypoint_tensor(arr: np.ndarray) -> bool:
        arr = np.asarray(arr)
        return arr.ndim in {2, 3} and arr.shape[-1] == 2 and arr.size >= 2

    @staticmethod
    def _is_descriptor_tensor(arr: np.ndarray) -> bool:
        arr = np.asarray(arr)
        return arr.ndim in {2, 3} and arr.shape[-1] >= 16

    def _parse_explicit_outputs(self, outputs, output_metas, max_keypoints: int):
        names = [str(getattr(meta, 'name', '') or '').lower() for meta in (output_metas or [])]
        arrays = [np.asarray(o) for o in outputs]

        kp = None
        scores = None
        desc = None
        for name, arr in zip(names, arrays):
            if kp is None and self._is_keypoint_tensor(arr) and any(tok in name for tok in ('keypoints', 'kpts', 'points')):
                kp = arr
            elif scores is None and arr.ndim in {1, 2, 3} and any(tok in name for tok in ('scores', 'score', 'confidence')):
                scores = arr
            elif desc is None and self._is_descriptor_tensor(arr) and any(tok in name for tok in ('desc', 'descriptor')):
                desc = arr

        if kp is None:
            for arr in arrays:
                if self._is_keypoint_tensor(arr):
                    kp = arr
                    break
        if desc is None:
            for arr in arrays:
                if self._is_descriptor_tensor(arr):
                    desc = arr
                    break

        if kp is None or desc is None:
            return None

        kp = np.asarray(kp, dtype=np.float32)
        desc = np.asarray(desc, dtype=np.float32)
        if kp.ndim == 3:
            kp = kp[0]
        if desc.ndim == 3:
            desc = desc[0]
        if desc.shape[0] != kp.shape[0] and desc.shape[1] == kp.shape[0]:
            desc = desc.T
        if desc.shape[0] != kp.shape[0]:
            return None

        if scores is None:
            scr = np.ones((kp.shape[0],), dtype=np.float32)
        else:
            scr = np.asarray(scores, dtype=np.float32)
            if scr.ndim == 3:
                scr = scr[0, :, 0] if scr.shape[-1] == 1 else scr[0, 0]
            elif scr.ndim == 2:
                if scr.shape[0] == 1:
                    scr = scr[0]
                elif scr.shape[1] == 1:
                    scr = scr[:, 0]
            scr = scr.reshape(-1)
            if scr.shape[0] != kp.shape[0]:
                scr = np.ones((kp.shape[0],), dtype=np.float32)

        if kp.size == 0:
            return {
                'keypoints': np.empty((0, 2), dtype=np.float32),
                'scores': np.empty((0,), dtype=np.float32),
                'descriptors': np.empty((0, desc.shape[-1]), dtype=np.float32),
                'count': 0,
            }

        if float(np.max(kp)) <= 2.0:
            kp[:, 0] *= float(self.input_size)
            kp[:, 1] *= float(self.input_size)

        order = np.argsort(-scr)
        if max_keypoints > 0:
            order = order[:max_keypoints]
        kp = kp[order]
        scr = scr[order]
        desc = desc[order]
        desc = self._normalize_desc(desc)
        return {
            'keypoints': kp.astype(np.float32),
            'scores': scr.astype(np.float32),
            'descriptors': desc.astype(np.float32),
            'count': int(len(kp)),
        }

    @staticmethod
    def _simple_nms(scores: np.ndarray, radius: int = 4) -> np.ndarray:
        if radius <= 0:
            return scores
        k = int(radius) * 2 + 1
        pooled = cv2.dilate(scores, np.ones((k, k), np.uint8))
        keep = scores >= pooled
        return scores * keep.astype(np.float32)

    @staticmethod
    def _sample_desc(desc_map: np.ndarray, keypoints_xy: np.ndarray) -> np.ndarray:
        # desc_map: [Hc, Wc, D], keypoints in full-res image coordinates.
        if keypoints_xy.size == 0:
            return np.empty((0, desc_map.shape[-1]), dtype=np.float32)
        h, w, d = desc_map.shape
        xs = np.asarray(keypoints_xy[:, 0], dtype=np.float32) / 8.0
        ys = np.asarray(keypoints_xy[:, 1], dtype=np.float32) / 8.0
        xs = np.clip(xs, 0.0, max(0.0, w - 1.001))
        ys = np.clip(ys, 0.0, max(0.0, h - 1.001))
        x0 = np.floor(xs).astype(np.int32)
        y0 = np.floor(ys).astype(np.int32)
        x1 = np.clip(x0 + 1, 0, w - 1)
        y1 = np.clip(y0 + 1, 0, h - 1)
        wx = xs - x0.astype(np.float32)
        wy = ys - y0.astype(np.float32)
        wa = (1.0 - wx) * (1.0 - wy)
        wb = wx * (1.0 - wy)
        wc = (1.0 - wx) * wy
        wd = wx * wy
        desc = (
            desc_map[y0, x0] * wa[:, None]
            + desc_map[y0, x1] * wb[:, None]
            + desc_map[y1, x0] * wc[:, None]
            + desc_map[y1, x1] * wd[:, None]
        )
        return desc.astype(np.float32)

    def _parse_dense_outputs(self, outputs, output_metas, max_keypoints: int):
        arrays = [np.asarray(o) for o in outputs]
        semi = None
        desc = None
        for arr in arrays:
            if arr.ndim == 4 and arr.shape[1] == 65:
                semi = arr
            elif arr.ndim == 4 and arr.shape[1] >= 64:
                desc = arr
        if semi is None or desc is None:
            return None
        semi = semi.astype(np.float32)
        desc = desc.astype(np.float32)
        semi = semi[0]  # [65, Hc, Wc]
        desc = desc[0]  # [D, Hc, Wc]
        desc = desc / np.maximum(np.linalg.norm(desc, axis=0, keepdims=True), 1e-8)
        dense = semi - np.max(semi, axis=0, keepdims=True)
        dense = np.exp(dense)
        dense = dense / np.maximum(np.sum(dense, axis=0, keepdims=True), 1e-8)
        nodust = dense[:64]
        hc, wc = nodust.shape[1], nodust.shape[2]
        heatmap = nodust.transpose(1, 2, 0).reshape(hc, wc, 8, 8).transpose(0, 2, 1, 3).reshape(hc * 8, wc * 8)
        heatmap = self._simple_nms(heatmap, radius=4)
        border = 4
        if heatmap.shape[0] > border * 2 and heatmap.shape[1] > border * 2:
            heatmap[:border, :] = 0.0
            heatmap[-border:, :] = 0.0
            heatmap[:, :border] = 0.0
            heatmap[:, -border:] = 0.0
        ys, xs = np.where(heatmap >= float(self.keypoint_threshold))
        if xs.size == 0:
            d = desc.shape[0]
            return {
                'keypoints': np.empty((0, 2), dtype=np.float32),
                'scores': np.empty((0,), dtype=np.float32),
                'descriptors': np.empty((0, d), dtype=np.float32),
                'count': 0,
            }
        scr = heatmap[ys, xs].astype(np.float32)
        order = np.argsort(-scr)
        if max_keypoints > 0:
            order = order[:max_keypoints]
        xs = xs[order].astype(np.float32)
        ys = ys[order].astype(np.float32)
        scr = scr[order]
        kps = np.stack([xs, ys], axis=1).astype(np.float32)
        desc_map = desc.transpose(1, 2, 0).astype(np.float32)
        descriptors = self._sample_desc(desc_map, kps)
        descriptors = self._normalize_desc(descriptors)
        return {
            'keypoints': kps,
            'scores': scr,
            'descriptors': descriptors,
            'count': int(len(kps)),
        }

    def _parse_outputs(self, outputs, output_metas, max_keypoints: int):
        parsed = self._parse_explicit_outputs(outputs, output_metas, max_keypoints=max_keypoints)
        if parsed is not None:
            return parsed
        parsed = self._parse_dense_outputs(outputs, output_metas, max_keypoints=max_keypoints)
        if parsed is not None:
            return parsed
        raise RuntimeError('Unsupported SuperPoint ONNX outputs. Expected explicit keypoints/scores/descriptors or dense semi/desc outputs.')

    def _extract_features_from_bgr(self, bgr: np.ndarray, mask: np.ndarray | None, max_keypoints: int):
        if bgr is None or bgr.size == 0:
            return {
                'keypoints': np.empty((0, 2), dtype=np.float32),
                'scores': np.empty((0,), dtype=np.float32),
                'descriptors': np.empty((0, 256), dtype=np.float32),
                'count': 0,
            }
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        if mask is not None and mask.shape[:2] != gray.shape[:2]:
            mask = cv2.resize(mask, (gray.shape[1], gray.shape[0]), interpolation=cv2.INTER_NEAREST)
        input_gray = cv2.resize(gray, (self.input_size, self.input_size), interpolation=cv2.INTER_AREA)
        inp = input_gray.astype(np.float32) * (1.0 / 255.0)
        inp = inp[None, None, :, :]
        outputs = self.session.run(None, {self.input_name: inp})
        parsed = self._parse_outputs(outputs, self.session.get_outputs(), max_keypoints=max_keypoints)
        kps = np.asarray(parsed['keypoints'], dtype=np.float32)
        if kps.size == 0:
            d = parsed['descriptors'].shape[-1] if parsed['descriptors'].ndim == 2 and parsed['descriptors'].size > 0 else 256
            return {
                'keypoints': np.empty((0, 2), dtype=np.float32),
                'scores': np.empty((0,), dtype=np.float32),
                'descriptors': np.empty((0, d), dtype=np.float32),
                'count': 0,
            }
        sx = float(gray.shape[1]) / float(self.input_size)
        sy = float(gray.shape[0]) / float(self.input_size)
        kps[:, 0] *= sx
        kps[:, 1] *= sy
        scores = np.asarray(parsed['scores'], dtype=np.float32).reshape(-1)
        desc = np.asarray(parsed['descriptors'], dtype=np.float32)

        if mask is not None:
            xi = np.clip(np.round(kps[:, 0]).astype(np.int32), 0, mask.shape[1] - 1)
            yi = np.clip(np.round(kps[:, 1]).astype(np.int32), 0, mask.shape[0] - 1)
            keep = mask[yi, xi] > 0
            kps = kps[keep]
            scores = scores[keep]
            desc = desc[keep]

        if kps.shape[0] == 0:
            d = desc.shape[-1] if desc.ndim == 2 and desc.size > 0 else 256
            return {
                'keypoints': np.empty((0, 2), dtype=np.float32),
                'scores': np.empty((0,), dtype=np.float32),
                'descriptors': np.empty((0, d), dtype=np.float32),
                'count': 0,
            }

        order = np.argsort(-scores)
        if max_keypoints > 0:
            order = order[:max_keypoints]
        kps = kps[order]
        scores = scores[order]
        desc = self._normalize_desc(desc[order])
        return {
            'keypoints': kps.astype(np.float32),
            'scores': scores.astype(np.float32),
            'descriptors': desc.astype(np.float32),
            'count': int(kps.shape[0]),
        }

    def locate(self, target_bgr, target_mask=None, query_point=None, build_debug=False):
        if target_bgr is None or target_bgr.size == 0:
            return self._empty_result(query_point=query_point)

        exact_query_mode = bool(query_point is not None)
        work_bgr = target_bgr
        work_mask = target_mask
        crop_offset_x = 0
        crop_offset_y = 0

        crop_allowed = self.mask_crop_enabled and not (exact_query_mode and self.querypoint_disable_mask_crop)
        if crop_allowed and target_mask is not None and int(np.count_nonzero(target_mask)) >= 16:
            ys, xs = np.where(target_mask > 0)
            if xs.size > 0 and ys.size > 0:
                pad = int(self.mask_crop_pad)
                x0 = max(0, int(xs.min()) - pad)
                y0 = max(0, int(ys.min()) - pad)
                x1 = min(target_bgr.shape[1], int(xs.max()) + pad + 1)
                y1 = min(target_bgr.shape[0], int(ys.max()) + pad + 1)
                if (x1 - x0) >= 24 and (y1 - y0) >= 24:
                    crop_offset_x = x0
                    crop_offset_y = y0
                    work_bgr = target_bgr[y0:y1, x0:x1]
                    work_mask = target_mask[y0:y1, x0:x1]

        scale = 1.0
        if not exact_query_mode:
            scale = float(np.clip(self.target_downscale, 0.5, 1.0))
            if scale < 0.999:
                scaled_w = max(32, int(round(work_bgr.shape[1] * scale)))
                scaled_h = max(32, int(round(work_bgr.shape[0] * scale)))
                work_bgr = cv2.resize(work_bgr, (scaled_w, scaled_h), interpolation=cv2.INTER_AREA)
                if work_mask is not None:
                    work_mask = cv2.resize(work_mask, (scaled_w, scaled_h), interpolation=cv2.INTER_NEAREST)
            match_engine = 'fast'
            template_feats = self.template_feats_fast
            max_keypoints = self.fast_max_keypoints
            ransac_thresh = self.ransac_reproj_thresh
        else:
            match_engine = 'exact_query'
            template_feats = self.template_feats_exact
            max_keypoints = self.exact_max_keypoints
            ransac_thresh = self.exact_ransac_reproj_thresh

        feats = self._extract_features_from_bgr(work_bgr, work_mask, max_keypoints=max_keypoints)
        if feats['count'] < 4:
            if build_debug:
                print(
                    f"[SP] feature-poor frame: engine={match_engine} target_kp={feats['count']} "
                    f"template_kp={template_feats['count']} crop=({crop_offset_x},{crop_offset_y}) shape={work_bgr.shape[1]}x{work_bgr.shape[0]}"
                )
            return self._empty_result(
                query_point=query_point,
                extra={
                    'crop_offset': (crop_offset_x, crop_offset_y),
                    'target_shape': work_bgr.shape[:2],
                    'scaled_shape': work_bgr.shape[:2],
                    'target_scale': scale,
                    'match_engine': match_engine,
                    'target_feature_count': int(feats['count']),
                    'template_feature_count': int(template_feats['count']),
                },
            )

        knn_matches = self.bf.knnMatch(feats['descriptors'], template_feats['descriptors'], k=2)
        good_matches = []
        for pair in knn_matches:
            if len(pair) < 2:
                continue
            m, n = pair
            if m.distance < self.ratio * n.distance:
                good_matches.append(m)

        if len(good_matches) < self.min_match_count:
            if build_debug:
                print(
                    f"[SP] insufficient matches: engine={match_engine} target_kp={feats['count']} "
                    f"template_kp={template_feats['count']} knn={len(knn_matches)} good={len(good_matches)} min={self.min_match_count} "
                    f"crop=({crop_offset_x},{crop_offset_y}) shape={work_bgr.shape[1]}x{work_bgr.shape[0]} crop_allowed={crop_allowed}"
                )
            return self._empty_result(
                query_point=query_point,
                good_matches=len(good_matches),
                extra={
                    'crop_offset': (crop_offset_x, crop_offset_y),
                    'target_shape': work_bgr.shape[:2],
                    'scaled_shape': work_bgr.shape[:2],
                    'target_scale': scale,
                    'match_engine': match_engine,
                    'target_feature_count': int(feats['count']),
                    'template_feature_count': int(template_feats['count']),
                    'knn_match_count': int(len(knn_matches)),
                },
            )

        src_pts = np.float32([feats['keypoints'][m.queryIdx] for m in good_matches]).reshape(-1, 1, 2)
        dst_pts = np.float32([template_feats['keypoints'][m.trainIdx] for m in good_matches]).reshape(-1, 1, 2)

        homography, inlier_mask = cv2.findHomography(src_pts, dst_pts, cv2.RANSAC, float(ransac_thresh))
        if homography is None or inlier_mask is None:
            if build_debug:
                print(
                    f"[SP] homography failed: engine={match_engine} target_kp={feats['count']} good={len(good_matches)} "
                    f"crop=({crop_offset_x},{crop_offset_y})"
                )
            return self._empty_result(
                query_point=query_point,
                good_matches=len(good_matches),
                extra={
                    'crop_offset': (crop_offset_x, crop_offset_y),
                    'target_shape': work_bgr.shape[:2],
                    'scaled_shape': work_bgr.shape[:2],
                    'target_scale': scale,
                    'match_engine': match_engine,
                    'target_feature_count': int(feats['count']),
                    'template_feature_count': int(template_feats['count']),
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
        try:
            inverse_homography = np.linalg.inv(global_homography)
        except np.linalg.LinAlgError:
            inverse_homography = None

        result_img = None
        if build_debug:
            result_img = self.template_bgr.copy()
            cv2.polylines(result_img, [template_corners_int], True, (0, 0, 255), 2, cv2.LINE_AA)
            cv2.drawMarker(result_img, center, (255, 0, 0), cv2.MARKER_CROSS, 20, 2)
            cv2.putText(
                result_img,
                f"{match_engine} good={len(good_matches)} inliers={inliers} scale={scale:.2f} prov={self.active_provider}",
                (10, 30),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                (0, 255, 0),
                2,
                cv2.LINE_AA,
            )

        return {
            'found': True,
            'corners': template_corners_int,
            'center': center,
            'good_matches': len(good_matches),
            'inliers': inliers,
            'result_img': result_img,
            'query_point': query_point,
            'fallback_center': fallback_center,
            'homography': global_homography,
            'inverse_homography': inverse_homography,
            'crop_offset': (crop_offset_x, crop_offset_y),
            'target_shape': work_bgr.shape[:2],
            'scaled_shape': work_bgr.shape[:2],
            'target_scale': scale,
            'match_engine': match_engine,
        }
