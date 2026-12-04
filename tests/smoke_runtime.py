# -*- coding: utf-8 -*-
"""Manual runtime smoke checks (models, templates, A* helper, direction data)."""

import glob
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import cv2
import onnxruntime as ort

from auto_paodao import config, paths
from auto_paodao.runtime import support
from auto_paodao.vision import image_processing
from auto_paodao.vision.image_io import imread


def check_models():
    combat = os.path.join(paths.MODELS_DIR, "combat_320.onnx")
    session = ort.InferenceSession(combat, providers=["CPUExecutionProvider"])
    print(f"[OK] combat model inputs={len(session.get_inputs())} outputs={len(session.get_outputs())}")

    superpoint = os.path.join(paths.MODELS_DIR, "superpoint.onnx")
    sp_session = ort.InferenceSession(superpoint, providers=["CPUExecutionProvider"])
    names = ", ".join(meta.name for meta in sp_session.get_outputs())
    print(f"[OK] superpoint model outputs: {names}")


def check_templates():
    files = glob.glob(os.path.join(paths.TEMPLATES_DIR, "*.png"))
    unreadable = []
    for path in files:
        if imread(path) is None:
            unreadable.append(os.path.basename(path))
    print(f"[OK] templates loaded: {len(files) - len(unreadable)}/{len(files)}")
    if unreadable:
        print(f"[WARN] unreadable templates: {unreadable}")
        return False
    return True


def check_direction_data():
    from auto_paodao.runtime.direction_tool import load_direction_templates

    templates = load_direction_templates(paths.data_path("delta_directions.txt"))
    print(f"[OK] direction data parsed, usable direction templates: {len(templates)}")
    return True


def check_astar():
    loaded_in_image_processing = image_processing.ASTAR1_EXT is not None
    loaded_in_support = support.ASTAR1_EXT is not None
    print(f"[OK] astar loader image_processing={loaded_in_image_processing} runtime_support={loaded_in_support}")
    return loaded_in_image_processing and loaded_in_support


def main():
    ok = True
    check_models()
    ok = check_templates() and ok
    ok = check_direction_data() and ok
    ok = check_astar() and ok
    print("[SMOKE]", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
