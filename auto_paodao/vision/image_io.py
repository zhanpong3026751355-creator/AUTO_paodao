# -*- coding: utf-8 -*-
"""Unicode-safe image I/O helpers.

``cv2.imread`` / ``cv2.imwrite`` use ANSI file APIs on Windows and fail for
paths containing non-ASCII characters (for example a Chinese project folder).
Reading through ``numpy.fromfile`` and encoding through ``cv2.imencode`` keeps
the same return values while supporting any Unicode path.
"""

import os

import cv2
import numpy as np


def imread(path, flags=cv2.IMREAD_COLOR):
    try:
        data = np.fromfile(str(path), dtype=np.uint8)
    except (OSError, ValueError):
        return None
    if data.size == 0:
        return None
    try:
        return cv2.imdecode(data, flags)
    except cv2.error:
        return None


def imwrite(path, image, params=None):
    path = str(path)
    ext = os.path.splitext(path)[1] or ".png"
    try:
        ok, buffer = cv2.imencode(ext, image, params or [])
    except cv2.error:
        return False
    if not ok:
        return False
    try:
        buffer.tofile(path)
        return True
    except OSError:
        return False
