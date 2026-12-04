from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import onnxruntime as ort

os.environ.setdefault("ORT_LOGGING_LEVEL", "3")

COCO80_CLASS_NAMES = [
    "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck", "boat", "traffic light",
    "fire hydrant", "stop sign", "parking meter", "bench", "bird", "cat", "dog", "horse", "sheep", "cow",
    "elephant", "bear", "zebra", "giraffe", "backpack", "umbrella", "handbag", "tie", "suitcase", "frisbee",
    "skis", "snowboard", "sports ball", "kite", "baseball bat", "baseball glove", "skateboard", "surfboard", "tennis racket", "bottle",
    "wine glass", "cup", "fork", "knife", "spoon", "bowl", "banana", "apple", "sandwich", "orange",
    "broccoli", "carrot", "hot dog", "pizza", "donut", "cake", "chair", "couch", "potted plant", "bed",
    "dining table", "toilet", "tv", "laptop", "mouse", "remote", "keyboard", "cell phone", "microwave", "oven",
    "toaster", "sink", "refrigerator", "book", "clock", "vase", "scissors", "teddy bear", "hair drier", "toothbrush",
]


def _dim_to_int(value: Any) -> int | None:
    if isinstance(value, (int, np.integer)):
        iv = int(value)
        return iv if iv > 0 else None
    return None


def _resolve_layout_from_shape(shape) -> str:
    shape = list(shape or [])
    if len(shape) == 4:
        c1 = _dim_to_int(shape[1])
        c3 = _dim_to_int(shape[3])
        if c1 == 3:
            return "NCHW"
        if c3 == 3:
            return "NHWC"
    return "NCHW"


def _resolve_square_size_from_shape(shape, fallback_size: int | None = None) -> int:
    shape = list(shape or [])
    dims = [_dim_to_int(v) for v in shape]

    if len(dims) == 4:
        if dims[1] == 3 and dims[2] and dims[3]:
            if dims[2] != dims[3]:
                raise ValueError(f"Model input is not square: shape={shape}")
            return int(dims[2])
        if dims[3] == 3 and dims[1] and dims[2]:
            if dims[1] != dims[2]:
                raise ValueError(f"Model input is not square: shape={shape}")
            return int(dims[1])
        hw = [d for d in dims[1:] if d is not None]
        for d in hw:
            if hw.count(d) >= 2:
                return int(d)

    if fallback_size is not None and int(fallback_size) > 0:
        return int(fallback_size)
    raise ValueError(f"Cannot resolve model input size from shape={shape}")


def _parse_names_blob(raw: Any) -> list[str]:
    if raw is None:
        return []

    if isinstance(raw, dict):
        items = []
        for key, value in raw.items():
            try:
                idx = int(key)
            except Exception:
                continue
            items.append((idx, str(value).strip()))
        return [name for _, name in sorted(items) if name]

    if isinstance(raw, (list, tuple)):
        return [str(x).strip() for x in raw if str(x).strip()]

    text = str(raw).strip()
    if not text:
        return []

    for loader in (json.loads, ast.literal_eval):
        try:
            parsed = loader(text)
            names = _parse_names_blob(parsed)
            if names:
                return names
        except Exception:
            pass

    if "," in text:
        parts = [part.strip().strip("'\"") for part in text.split(",")]
        names = [p for p in parts if p]
        if len(names) > 1:
            return names

    return []


def _load_sidecar_class_names(model_path: str) -> tuple[list[str], str]:
    model = Path(model_path)
    stem = model.with_suffix("")
    candidates = [
        stem.with_suffix(".labels.txt"),
        stem.with_suffix(".names"),
        stem.with_suffix(".txt"),
        stem.with_suffix(".json"),
        stem.with_suffix(".yaml"),
        stem.with_suffix(".yml"),
    ]

    for path in candidates:
        if not path.exists():
            continue
        try:
            raw = path.read_text(encoding="utf-8")
        except Exception:
            try:
                raw = path.read_text(encoding="gbk")
            except Exception:
                continue

        if path.suffix.lower() in {".json", ".yaml", ".yml"}:
            names = _parse_names_blob(raw)
        else:
            lines = [line.strip() for line in raw.splitlines() if line.strip()]
            names = lines if len(lines) > 1 else _parse_names_blob(raw)

        if names:
            return names, f"sidecar:{path.name}"

    return [], ""


def _infer_class_count_from_output_shape(output_shape) -> int | None:
    shape = list(output_shape or [])
    dims = [_dim_to_int(v) for v in shape]
    valid = [d for d in dims if d is not None]
    if not valid:
        return None

    if len(dims) >= 2:
        for d in valid:
            if 5 <= d <= 512:
                return int(max(1, d - 4))
    return None


def _normalize_class_names(names: list[str], class_count: int | None = None) -> list[str]:
    cleaned = [str(name).strip() for name in (names or []) if str(name).strip()]
    if class_count is None:
        return cleaned
    if class_count <= 0:
        return []
    if not cleaned:
        if class_count == 80:
            return list(COCO80_CLASS_NAMES)
        return [f"class_{i}" for i in range(class_count)]
    if len(cleaned) < class_count:
        cleaned.extend(f"class_{i}" for i in range(len(cleaned), class_count))
    return cleaned[:class_count]


def _extract_model_profile(session: ort.InferenceSession, model_path: str, fallback_size: int | None = None) -> dict[str, Any]:
    input_meta = session.get_inputs()[0]
    output_metas = session.get_outputs()
    model_meta = session.get_modelmeta()
    metadata = getattr(model_meta, "custom_metadata_map", {}) or {}

    size = _resolve_square_size_from_shape(input_meta.shape, fallback_size=fallback_size)
    class_count = None
    if output_metas:
        class_count = _infer_class_count_from_output_shape(output_metas[0].shape)

    names: list[str] = []
    source = ""
    for key in ("names", "classes", "class_names", "labels"):
        if key in metadata:
            names = _parse_names_blob(metadata.get(key))
            if names:
                source = f"metadata:{key}"
                break

    if not names:
        names, source = _load_sidecar_class_names(model_path)

    if names:
        class_count = len(names)
    names = _normalize_class_names(names, class_count)
    if class_count is None:
        class_count = len(names)

    return {
        "size": int(size),
        "class_count": int(class_count or 0),
        "class_names": list(names),
        "class_source": source or ("default:coco80" if names == COCO80_CLASS_NAMES else "default:auto"),
        "metadata": dict(metadata),
    }


def detect_model_profile(model_path: str, fallback_size: int | None = None) -> dict[str, Any]:
    sess = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
    return _extract_model_profile(sess, model_path, fallback_size=fallback_size)


def detect_model_input_size(model_path: str, fallback_size: int | None = None) -> int:
    return int(detect_model_profile(model_path, fallback_size=fallback_size)["size"])


def detect_model_class_names(model_path: str) -> list[str]:
    return list(detect_model_profile(model_path).get("class_names", []))


def probe_cuda_toolkit() -> tuple[bool, str]:
    cuda_path = str(os.environ.get("CUDA_PATH", "")).strip()
    if cuda_path and os.path.isdir(cuda_path):
        return True, f"CUDA_PATH={cuda_path}"
    if shutil.which("nvcc"):
        return True, "nvcc found in PATH"
    return False, "CUDA Toolkit not detected (missing CUDA_PATH / nvcc)"


def probe_nvidia_driver() -> tuple[bool, str]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        default_path = r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"
        if os.path.exists(default_path):
            exe = default_path
    try:
        if exe:
            proc = subprocess.run(
                [exe, "-L"],
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=3,
                text=True,
                encoding="utf-8",
                errors="ignore",
            )
            if proc.returncode == 0:
                return True, "NVIDIA driver available (nvidia-smi)"
        # Fallback: detect NVIDIA adapter name even if nvidia-smi is not in PATH.
        proc = subprocess.run(
            ["wmic", "path", "win32_videocontroller", "get", "name"],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=3,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        text = (proc.stdout or "") + "\n" + (proc.stderr or "")
        if "NVIDIA" in text.upper():
            return True, "NVIDIA adapter detected"
        if exe:
            return False, f"nvidia-smi probe failed (code={proc.returncode})"
        return False, "NVIDIA driver not detected"
    except Exception as exc:
        return False, f"NVIDIA probe failed: {exc}"



def detect_infer_mode_support() -> dict[str, Any]:
    providers = ort.get_available_providers()
    cuda_ok, cuda_reason = probe_cuda_toolkit()

    dml_ok = "DmlExecutionProvider" in providers

    return {
        "providers": list(providers),
        "cuda": {
            "ok": bool(cuda_ok and ("CUDAExecutionProvider" in providers)),
            "reason": cuda_reason if not cuda_ok else (
                "CUDAExecutionProvider available"
                if "CUDAExecutionProvider" in providers
                else "CUDAExecutionProvider missing"
            ),
        },
        "dml": {
            "ok": dml_ok,
            "reason": (
                "DML GPU available (DmlExecutionProvider)"
                if dml_ok
                else "DmlExecutionProvider missing"
            ),
        },
        "cpu": {"ok": True, "reason": "CPUExecutionProvider available"},
    }


class ONNXInfer:

    @staticmethod
    def _env_flag(name: str, default: bool = False) -> bool:
        raw = os.environ.get(name)
        if raw is None:
            return default
        return str(raw).strip().lower() in {"1", "true", "yes", "on"}

    @staticmethod
    def _cuda_provider_options(device_id: int, advanced: bool = True) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "device_id": int(device_id),
            "do_copy_in_default_stream": "1",
            "arena_extend_strategy": "kNextPowerOfTwo",
        }
        if advanced:
            opts.update({"cudnn_conv_use_max_workspace": "1", "cudnn_conv_algo_search": "EXHAUSTIVE"})
            # Graph capture is model/graph dependent. Keep it opt-in to avoid
            # startup failures on mixed CUDA+CPU partitioned graphs.
            if ONNXInfer._env_flag("AIM_ENABLE_CUDA_GRAPH", default=False):
                opts["enable_cuda_graph"] = "1"
        return opts

    @staticmethod
    def _normalize_infer_mode(mode: str | None) -> str:
        m = str(mode or "cuda").strip().lower()
        return m if m in {"cuda", "dml", "cpu", "auto"} else "cuda"

    
    @classmethod
    def _build_provider_candidates(
        cls,
        available: list[str],
        device_id: int,
        infer_mode: str,
        cuda_toolkit_ok: bool,
        nvidia_driver_ok: bool,
    ) -> tuple[list[list[Any]], list[str]]:
        mode = cls._normalize_infer_mode(infer_mode)
        notes: list[str] = []
    
        if mode in {"dml", "auto"}:
            if "DmlExecutionProvider" in available:
                return [[("DmlExecutionProvider", {"device_id": int(device_id)}), "CPUExecutionProvider"]], notes
            notes.append("DmlExecutionProvider missing")
            if mode == "dml":
                return [], notes
    
        if mode in {"cuda", "auto"}:
            if not cuda_toolkit_ok:
                notes.append("CUDA Toolkit not detected")
            elif "CUDAExecutionProvider" not in available:
                notes.append("CUDAExecutionProvider missing")
            else:
                cuda_advanced = cls._cuda_provider_options(device_id, advanced=True)
                cuda_safe = cls._cuda_provider_options(device_id, advanced=False)
                return [
                    [("CUDAExecutionProvider", cuda_advanced), "CPUExecutionProvider"],
                    [("CUDAExecutionProvider", cuda_safe), "CPUExecutionProvider"],
                ], notes
            if mode == "cuda":
                return [], notes
    
        return [["CPUExecutionProvider"]], notes
    
    def __init__(
        self,
        model_path: str,
        size: int | None = None,
        target_class: int | None = 0,
        max_candidates: int = 96,
        device_id: int = 0,
        selected_classes: list[int] | None = None,
        infer_mode: str = "cuda",
    ):
        self.target_class = target_class  # compatibility only; class filtering uses selected_classes
        self.max_candidates = int(max_candidates)
        self.device_id = int(device_id)
        self.infer_mode = self._normalize_infer_mode(infer_mode)
        self.inv255 = np.float32(1.0 / 255.0)

        so = ort.SessionOptions()
        so.log_severity_level = 3
        so.enable_mem_pattern = False
        so.enable_mem_reuse = True
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL

        if hasattr(ort, "preload_dlls"):
            try:
                ort.preload_dlls()
                print("[ONNX] preload_dlls() success")
            except Exception as e:
                print(f"[ONNX] preload_dlls() skipped: {e}")

        available = ort.get_available_providers()
        print("[ONNX] available providers:", available)
        if self._env_flag("AIM_ENABLE_CUDA_GRAPH", default=False):
            print("[ONNX] AIM_ENABLE_CUDA_GRAPH=1 (explicitly enabled)")

        cuda_toolkit_ok, cuda_toolkit_reason = probe_cuda_toolkit()
        nvidia_driver_ok, nvidia_driver_reason = probe_nvidia_driver()
        print(f"[ONNX] mode request={self.infer_mode}")
        print(f"[ONNX] CUDA Toolkit probe: {cuda_toolkit_reason}")
        print(f"[ONNX] NVIDIA driver probe: {nvidia_driver_reason}")

        self.session = None
        last_session_error: Exception | None = None
        provider_candidates, mode_notes = self._build_provider_candidates(
            available,
            self.device_id,
            self.infer_mode,
            cuda_toolkit_ok,
            nvidia_driver_ok,
        )

        if not provider_candidates:
            hint = "; ".join(mode_notes) if mode_notes else "No available candidates"
            raise RuntimeError(f"Infer mode '{self.infer_mode}' unavailable: {hint}")

        for candidate in provider_candidates:
            try:
                self.session = ort.InferenceSession(model_path, sess_options=so, providers=candidate)
                print(f"[ONNX] session initialized with providers: {candidate}")
                break
            except Exception as exc:
                last_session_error = exc
                print(f"[ONNX] provider init failed for {candidate}: {exc}")

        if self.session is None:
            hint = "; ".join(mode_notes) if mode_notes else ""
            raise RuntimeError(f"Failed to create ONNX session for mode '{self.infer_mode}': {last_session_error}; {hint}")
        self._run = self.session.run
        self.input_meta = self.session.get_inputs()[0]
        self.output_names = [out.name for out in self.session.get_outputs()]
        self.input_name = self.input_meta.name

        profile = _extract_model_profile(self.session, model_path, fallback_size=size)
        self.input_layout = _resolve_layout_from_shape(self.input_meta.shape)
        self.size = int(profile["size"])
        self.class_count = int(profile.get("class_count", 0))
        self.class_names = list(profile.get("class_names", []))
        self.class_source = str(profile.get("class_source", ""))
        if self.class_count <= 0 and self.class_names:
            self.class_count = len(self.class_names)

        if self.input_layout == "NHWC":
            self.input_buffer = np.empty((1, self.size, self.size, 3), dtype=np.float32)
        else:
            self.input_buffer = np.empty((1, 3, self.size, self.size), dtype=np.float32)
        self._input_feed = {self.input_name: self.input_buffer}

        self._resized = np.empty((self.size, self.size, 3), dtype=np.uint8)
        self._rgb = np.empty((self.size, self.size, 3), dtype=np.uint8)
        self._empty_dets = np.empty((0, 6), dtype=np.float32)
        self._empty_dets.setflags(write=False)
        self._range_cache: dict[int, np.ndarray] = {}
        self._row_index_cache: dict[int, np.ndarray] = {}
        self._transpose_hint_cache: dict[tuple[int, int], bool] = {}
        self._resolved_cxcywh_variant: str | None = None
        box_mode = str(os.environ.get("AIM_BOX_FORMAT", "center")).strip().lower()
        if box_mode not in {"auto", "center", "topleft"}:
            box_mode = "auto"
        self._box_format_mode = box_mode
        self._selected_class_ids = np.empty((0,), dtype=np.int32)
        self._selected_class_lut: np.ndarray | None = None
        self.set_selected_classes(selected_classes)

        active = self.session.get_providers()
        print("[ONNX] active providers:", active)
        print(
            f"[ONNX] input: name={self.input_meta.name}, "
            f"shape={self.input_meta.shape}, type={self.input_meta.type}, "
            f"layout={self.input_layout}, size={self.size}"
        )
        print(f"[ONNX] class_count={self.class_count}, class_source={self.class_source}")
        print(f"[ONNX] box_format_mode={self._box_format_mode}")
        if self._box_format_mode == "auto":
            print("[ONNX] box format auto-detect with center bias")
        elif self._box_format_mode == "center":
            print("[ONNX] box format forced to cxcywh(center)")
        else:
            print("[ONNX] box format forced to xywh(topleft)")

        if "CUDAExecutionProvider" in active:
            print(f"[ONNX] CUDA inference enabled, device_id={self.device_id}")
        elif "DmlExecutionProvider" in active:
            print(f"[ONNX] DirectML inference enabled, device_id={self.device_id}")
        else:
            print("[WARN] GPU provider not active, fallback to CPUExecutionProvider")
        print(f"[ONNX] effective providers={active}")

        self._warmup(rounds=2 if "CUDAExecutionProvider" in active else 1)

    def _warmup(self, rounds: int = 1):
        rounds = max(0, int(rounds))
        if rounds <= 0:
            return
        t0 = time.perf_counter()
        self.input_buffer.fill(0.0)
        for _ in range(rounds):
            self._run(self.output_names, self._input_feed)
        ms = (time.perf_counter() - t0) * 1000.0
        print(f"[ONNX] warmup {rounds} run(s): {ms:.2f} ms")

    def _range_indices(self, attr_count: int) -> np.ndarray:
        cached = self._range_cache.get(attr_count)
        if cached is None:
            cached = np.arange(attr_count, dtype=np.int32)
            self._range_cache[attr_count] = cached
        return cached

    def _row_indices(self, count: int) -> np.ndarray:
        cached = self._row_index_cache.get(count)
        if cached is None:
            cached = np.arange(count, dtype=np.int32)
            self._row_index_cache[count] = cached
        return cached

    def set_selected_classes(self, class_ids: list[int] | None):
        if class_ids is None:
            self.selected_classes = []
            self._selected_class_ids = np.empty((0,), dtype=np.int32)
            self._selected_class_lut = None
            return

        valid: list[int] = []
        limit = self.class_count if self.class_count > 0 else None
        for item in class_ids:
            try:
                iv = int(item)
            except Exception:
                continue
            if iv < 0:
                continue
            if limit is not None and iv >= limit:
                continue
            valid.append(iv)

        unique = np.asarray(sorted(set(valid)), dtype=np.int32)
        self.selected_classes = unique.tolist()
        self._selected_class_ids = unique

        if self.class_count > 0 and unique.size > 0:
            lut = np.zeros(self.class_count, dtype=bool)
            lut[unique] = True
            self._selected_class_lut = lut
        else:
            self._selected_class_lut = None

    def get_class_name(self, class_id: int) -> str:
        try:
            class_id = int(class_id)
        except Exception:
            return "class"
        if 0 <= class_id < len(self.class_names):
            return self.class_names[class_id]
        return f"class_{class_id}"

    def preprocess(self, frame: np.ndarray) -> np.ndarray:
        cv2.resize(frame, (self.size, self.size), dst=self._resized, interpolation=cv2.INTER_LINEAR)
        cv2.cvtColor(self._resized, cv2.COLOR_BGR2RGB, dst=self._rgb)

        if self.input_layout == "NHWC":
            np.multiply(self._rgb, self.inv255, out=self.input_buffer[0], casting="unsafe")
        else:
            np.multiply(self._rgb[:, :, 0], self.inv255, out=self.input_buffer[0, 0], casting="unsafe")
            np.multiply(self._rgb[:, :, 1], self.inv255, out=self.input_buffer[0, 1], casting="unsafe")
            np.multiply(self._rgb[:, :, 2], self.inv255, out=self.input_buffer[0, 2], casting="unsafe")
        return self.input_buffer

    def infer(self, frame: np.ndarray):
        self.preprocess(frame)
        return self._run(self.output_names, self._input_feed)

    def _resolve_active_class_indices(self, attr_count: int) -> np.ndarray:
        if attr_count <= 0:
            return np.empty((0,), dtype=np.int32)
        if self._selected_class_ids.size == 0:
            return self._range_indices(attr_count)
        if self.class_count > 0 and attr_count == self.class_count:
            return self._selected_class_ids
        active = self._selected_class_ids[(self._selected_class_ids >= 0) & (self._selected_class_ids < attr_count)]
        return active if active.size > 0 else self._range_indices(attr_count)

    def _normalize_output_2d(self, raw: np.ndarray) -> np.ndarray:
        out = np.asarray(raw)
        if out.ndim == 3:
            out = out[0]
        if out.ndim != 2:
            raise ValueError(f"Unexpected output ndim={out.ndim}, shape={np.shape(raw)}")

        shape_key = (int(out.shape[0]), int(out.shape[1]))
        transpose = self._transpose_hint_cache.get(shape_key)
        if transpose is None:
            attrs_hint = set()
            if self.class_count > 0:
                attrs_hint.add(4 + int(self.class_count))
                attrs_hint.add(5 + int(self.class_count))

            transpose = False
            if out.shape[0] in attrs_hint and out.shape[1] > out.shape[0]:
                transpose = True
            elif out.shape[0] <= 512 and out.shape[1] >= 256 and out.shape[1] > (out.shape[0] * 2):
                transpose = True
            elif out.shape[1] < 5 and out.shape[0] >= 5:
                transpose = True
            self._transpose_hint_cache[shape_key] = transpose

        if transpose:
            out = out.T
        if out.shape[1] < 5:
            raise ValueError(f"Unexpected output shape after transpose: {out.shape}")
        return out

    def _decode_output(self, raw: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, str, bool]:
        out = self._normalize_output_2d(raw)

        attrs_hint = set()
        if self.class_count > 0:
            attrs_hint.add(4 + int(self.class_count))
            attrs_hint.add(5 + int(self.class_count))

        raw_attr_hit = self.class_count > 0 and out.shape[1] in attrs_hint
        maybe_nms = (6 <= out.shape[1] <= 7) and (out.shape[0] <= 1000) and (not raw_attr_hit)
        if maybe_nms:
            maybe_score = out[:, 4]
            maybe_cls = out[:, 5]
            integerish = np.mean(np.isclose(maybe_cls, np.round(maybe_cls), atol=1e-3)) >= 0.98
            score_ok = np.all((maybe_score >= -1e-3) & (maybe_score <= 1.5))
            cls_ok = np.all(maybe_cls >= -1e-3)
            if self.class_count > 0:
                cls_limit = max(self.class_count - 1, 0)
                cls_range_ok = np.max(maybe_cls) <= (cls_limit + 0.5)
            else:
                cls_range_ok = np.max(maybe_cls) <= 256.0
            if integerish and score_ok and cls_ok and cls_range_ok:
                boxes = out[:, :4]
                scores = out[:, 4].astype(np.float32, copy=False)
                class_ids = np.round(out[:, 5]).astype(np.int32, copy=False)
                return boxes, scores, class_ids, "xyxy", True

        boxes = out[:, :4]
        attrs = out[:, 4:]

        if attrs.shape[1] == 1:
            scores = attrs[:, 0].astype(np.float32, copy=False)
            class_ids = np.zeros(scores.shape[0], dtype=np.int32)
        else:
            attr_count = attrs.shape[1]
            use_obj_conf = self.class_count > 0 and attr_count == (self.class_count + 1)

            if use_obj_conf:
                obj_conf = attrs[:, 0].astype(np.float32, copy=False)
                cls_attrs = attrs[:, 1:]
                active = self._resolve_active_class_indices(cls_attrs.shape[1])
                subset = cls_attrs[:, active].astype(np.float32, copy=False)
                best_pos = subset.argmax(axis=1)
                row_idx = self._row_indices(subset.shape[0])
                cls_best = subset[row_idx, best_pos].astype(np.float32, copy=False)
                scores = (obj_conf * cls_best).astype(np.float32, copy=False)
                class_ids = active[best_pos]
            else:
                active = self._resolve_active_class_indices(attr_count)
                subset = attrs[:, active].astype(np.float32, copy=False)
                best_pos = subset.argmax(axis=1)
                row_idx = self._row_indices(subset.shape[0])
                scores = subset[row_idx, best_pos].astype(np.float32, copy=False)
                class_ids = active[best_pos]

        box_format = self._guess_box_format(boxes)
        return boxes, scores, class_ids, box_format, False

    @staticmethod
    def _nms_xyxy(boxes: np.ndarray, scores: np.ndarray, iou_thres: float) -> np.ndarray:
        x1 = boxes[:, 0]
        y1 = boxes[:, 1]
        x2 = boxes[:, 2]
        y2 = boxes[:, 3]
        areas = np.maximum(1.0, x2 - x1) * np.maximum(1.0, y2 - y1)
        order = scores.argsort()[::-1]
        keep: list[int] = []

        while order.size > 0:
            i = int(order[0])
            keep.append(i)
            if order.size == 1:
                break
            xx1 = np.maximum(x1[i], x1[order[1:]])
            yy1 = np.maximum(y1[i], y1[order[1:]])
            xx2 = np.minimum(x2[i], x2[order[1:]])
            yy2 = np.minimum(y2[i], y2[order[1:]])
            w = np.maximum(0.0, xx2 - xx1)
            h = np.maximum(0.0, yy2 - yy1)
            inter = w * h
            iou = inter / (areas[i] + areas[order[1:]] - inter + 1e-6)
            order = order[1:][iou <= iou_thres]

        return np.asarray(keep, dtype=np.int32)

    @staticmethod
    def _guess_box_format(boxes: np.ndarray) -> str:
        if boxes.size == 0:
            return "cxcywh"
        x1 = boxes[:, 0]
        y1 = boxes[:, 1]
        x2 = boxes[:, 2]
        y2 = boxes[:, 3]
        valid_xyxy = np.mean((x2 > x1) & (y2 > y1))
        return "xyxy" if float(valid_xyxy) >= 0.9 else "cxcywh"

    @staticmethod
    def _cxcywh_to_xyxy_inplace(boxes: np.ndarray):
        cx = boxes[:, 0].copy()
        cy = boxes[:, 1].copy()
        boxes[:, 0] = cx - boxes[:, 2] * 0.5
        boxes[:, 1] = cy - boxes[:, 3] * 0.5
        boxes[:, 2] = cx + boxes[:, 2] * 0.5
        boxes[:, 3] = cy + boxes[:, 3] * 0.5

    @staticmethod
    def _xywh_topleft_to_xyxy_inplace(boxes: np.ndarray):
        boxes[:, 2] = boxes[:, 0] + boxes[:, 2]
        boxes[:, 3] = boxes[:, 1] + boxes[:, 3]

    @staticmethod
    def _plausibility_score_xyxy(x1: np.ndarray, y1: np.ndarray, x2: np.ndarray, y2: np.ndarray, size: int) -> float:
        wv = x2 - x1
        hv = y2 - y1
        valid = (wv > 1.0) & (hv > 1.0)
        if not np.any(valid):
            return -1.0

        x1v = x1[valid]
        y1v = y1[valid]
        x2v = x2[valid]
        y2v = y2[valid]
        overflow = (
            np.maximum(0.0, -x1v)
            + np.maximum(0.0, -y1v)
            + np.maximum(0.0, x2v - float(size))
            + np.maximum(0.0, y2v - float(size))
        )
        valid_ratio = float(np.mean(valid))
        inside_ratio = float(np.mean(overflow <= 1.0))
        overflow_penalty = float(np.mean(overflow) / max(float(size), 1.0))
        return (0.70 * valid_ratio) + (0.40 * inside_ratio) - (0.30 * overflow_penalty)

    def _normalize_boxes(self, boxes: np.ndarray, box_format: str) -> np.ndarray:
        if boxes.size == 0:
            return boxes

        if float(boxes.max()) <= 2.0:
            boxes *= float(self.size)

        if box_format == "xyxy":
            return boxes

        mode = self._box_format_mode
        if mode == "center":
            self._cxcywh_to_xyxy_inplace(boxes)
            return boxes
        if mode == "topleft":
            self._xywh_topleft_to_xyxy_inplace(boxes)
            return boxes

        if self._resolved_cxcywh_variant == "center":
            self._cxcywh_to_xyxy_inplace(boxes)
            return boxes
        if self._resolved_cxcywh_variant == "topleft":
            self._xywh_topleft_to_xyxy_inplace(boxes)
            return boxes

        x = boxes[:, 0]
        y = boxes[:, 1]
        w = boxes[:, 2]
        h = boxes[:, 3]

        score_center = self._plausibility_score_xyxy(
            x - w * 0.5,
            y - h * 0.5,
            x + w * 0.5,
            y + h * 0.5,
            self.size,
        )
        score_topleft = self._plausibility_score_xyxy(
            x,
            y,
            x + w,
            y + h,
            self.size,
        )

        # Bias to YOLO's common center-based format; only choose topleft when
        # it is clearly better to avoid persistent offset from ambiguous scenes.
        if score_topleft > (score_center + 0.10):
            chosen = "topleft"
            self._xywh_topleft_to_xyxy_inplace(boxes)
        else:
            chosen = "center"
            self._cxcywh_to_xyxy_inplace(boxes)

        if abs(score_topleft - score_center) >= 0.18:
            self._resolved_cxcywh_variant = chosen
        return boxes

    def _pack_dets(self, boxes: np.ndarray, scores: np.ndarray, class_ids: np.ndarray) -> np.ndarray:
        count = int(boxes.shape[0])
        if count <= 0:
            return self._empty_dets
        out = np.empty((count, 6), dtype=np.float32)
        out[:, :4] = boxes.astype(np.float32, copy=False)
        out[:, 4] = scores.astype(np.float32, copy=False)
        out[:, 5] = class_ids.astype(np.float32, copy=False)
        return out

    def postprocess(self, outputs, conf: float = 0.20, iou: float = 0.45) -> np.ndarray:
        boxes, scores, class_ids, box_format, skip_nms = self._decode_output(outputs[0])

        keep = scores >= float(conf)
        if self._selected_class_lut is not None and class_ids.size > 0:
            cls_keep = np.zeros(class_ids.shape[0], dtype=bool)
            in_range = (class_ids >= 0) & (class_ids < self._selected_class_lut.size)
            cls_keep[in_range] = self._selected_class_lut[class_ids[in_range]]
            if np.any(keep & cls_keep):
                keep &= cls_keep
        elif self._selected_class_ids.size > 0:
            cls_keep = np.isin(class_ids, self._selected_class_ids, assume_unique=True)
            if np.any(keep & cls_keep):
                keep &= cls_keep

        if not np.any(keep):
            return self._empty_dets

        boxes = boxes[keep]
        scores = scores[keep]
        class_ids = class_ids[keep]

        if boxes.shape[0] > self.max_candidates:
            top_idx = np.argpartition(scores, -self.max_candidates)[-self.max_candidates:]
            boxes = boxes[top_idx]
            scores = scores[top_idx]
            class_ids = class_ids[top_idx]

        boxes = np.ascontiguousarray(boxes, dtype=np.float32)
        scores = np.asarray(scores, dtype=np.float32)
        class_ids = np.asarray(class_ids, dtype=np.int32)

        boxes = self._normalize_boxes(boxes, box_format)
        boxes[:, [0, 2]] = np.clip(boxes[:, [0, 2]], 0, self.size - 1)
        boxes[:, [1, 3]] = np.clip(boxes[:, [1, 3]], 0, self.size - 1)

        if skip_nms or boxes.shape[0] <= 1:
            return self._pack_dets(boxes, scores, class_ids)

        keep_idx = self._nms_xyxy(boxes, scores, float(iou))
        if keep_idx.size == 0:
            return self._empty_dets
        return self._pack_dets(boxes[keep_idx], scores[keep_idx], class_ids[keep_idx])
