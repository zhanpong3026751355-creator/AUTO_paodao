# -*- coding: utf-8 -*-

import os

# 必须在 import paddleocr 之前设置
# 用于规避 Windows/CPU 下 oneDNN / PIR 转换报错
os.environ.setdefault("FLAGS_use_mkldnn", "0")
os.environ.setdefault("FLAGS_use_onednn", "0")
os.environ.setdefault("GLOG_minloglevel", "2")
os.environ.setdefault("FLAGS_minloglevel", "2")

import argparse
import ctypes
import json
import re
import time
from pathlib import Path
from typing import Optional

try:
    import cv2
except ImportError:
    cv2 = None

try:
    import numpy as np
except ImportError:
    np = None

try:
    from paddleocr import PaddleOCR
except ImportError:
    PaddleOCR = None

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
RUNTIME_DIR = os.path.join(PROJECT_DIR, "__runtime__")
OCR_BEST_RESULT_PATH = os.path.join(RUNTIME_DIR, "ocr_best_score_result.json")
DEFAULT_TOP_RIGHT_WIDTH = 350
DEFAULT_TOP_RIGHT_HEIGHT = 100
ICON_FILTER_MIN_AREA = 12
ICON_FILTER_MAX_AREA = 900
ICON_FILTER_PAD = 5


def enable_windows_dpi_awareness():
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def require_cv2():
    if cv2 is None:
        raise SystemExit(
            "缺少 OpenCV 依赖，请先安装:\n"
            "py -3.11 -m pip install opencv-python -i https://pypi.org/simple"
        )


def require_numpy():
    if np is None:
        raise SystemExit(
            "缺少 numpy 依赖，请先安装:\n"
            "py -3.11 -m pip install numpy -i https://pypi.org/simple"
        )


def require_paddleocr():
    if PaddleOCR is None:
        raise SystemExit(
            "缺少 PaddleOCR 依赖，请先安装 paddleocr 和 paddlepaddle，或在已有 OCR 环境中运行本脚本。"
        )


def imread_unicode(path: str):
    """
    支持中文路径读取图片，避免 cv2.imread 中文路径失败。
    """
    require_cv2()
    require_numpy()
    path = str(path)
    data = np.fromfile(path, dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise FileNotFoundError(f"无法读取图片：{path}")
    return img


def imwrite_unicode(path: str, img):
    """
    支持中文路径保存图片。
    """
    require_cv2()
    path = str(path)
    ext = os.path.splitext(path)[1]
    if not ext:
        ext = ".png"
        path += ext

    ok, buf = cv2.imencode(ext, img)
    if not ok:
        raise RuntimeError(f"图片编码失败：{path}")

    buf.tofile(path)
    return path


def filter_currency_icons(img):
    """
    过滤右上角数字区域里的金色/灰色小圆形图标，避免 OCR 把图标纹理识别成数字。
    """
    require_cv2()
    require_numpy()
    if img is None or img.size == 0:
        return img

    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)

    # 金色图标：偏黄/棕，饱和度较高。
    gold_mask = cv2.inRange(hsv, (8, 45, 45), (45, 255, 255))
    # 银色图标：低饱和、中高亮度的小圆形纹理。
    silver_mask = cv2.inRange(hsv, (0, 0, 55), (179, 70, 235))
    mask = cv2.bitwise_or(gold_mask, silver_mask)

    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return img

    out = img.copy()
    h, w = out.shape[:2]
    for contour in contours:
        area = float(cv2.contourArea(contour))
        if area < ICON_FILTER_MIN_AREA or area > ICON_FILTER_MAX_AREA:
            continue

        x, y, bw, bh = cv2.boundingRect(contour)
        if bw <= 0 or bh <= 0:
            continue

        aspect = bw / max(1.0, float(bh))
        if aspect < 0.45 or aspect > 2.2:
            continue

        # 只清理小图标，避免把整段数字或 UI 边框误删。
        if bw > 42 or bh > 42:
            continue

        x0 = max(0, x - ICON_FILTER_PAD)
        y0 = max(0, y - ICON_FILTER_PAD)
        x1 = min(w, x + bw + ICON_FILTER_PAD)
        y1 = min(h, y + bh + ICON_FILTER_PAD)

        around = out[max(0, y0 - 4) : min(h, y1 + 4), max(0, x0 - 4) : min(w, x1 + 4)]
        if around.size:
            fill = np.median(around.reshape(-1, 3), axis=0).astype(np.uint8).tolist()
        else:
            fill = [18, 18, 18]
        out[y0:y1, x0:x1] = fill

    return out


def preprocess_binary_image(
    img,
    out_path: str,
    method: str = "adaptive",
    scale: float = 2.0,
    invert: bool = False,
    filter_icons: bool = False,
):
    """
    对内存图片做 OCR 预处理并保存。
    """
    require_cv2()
    if img is None or img.size == 0:
        raise RuntimeError("输入图片为空")

    work = filter_currency_icons(img) if filter_icons else img.copy()
    if scale and scale != 1.0:
        work = cv2.resize(
            work,
            None,
            fx=scale,
            fy=scale,
            interpolation=cv2.INTER_CUBIC,
        )

    gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)

    if method == "adaptive":
        binary = cv2.adaptiveThreshold(
            gray,
            255,
            cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
            cv2.THRESH_BINARY,
            31,
            8,
        )
    elif method == "otsu":
        _, binary = cv2.threshold(
            gray,
            0,
            255,
            cv2.THRESH_BINARY + cv2.THRESH_OTSU,
        )
    else:
        raise ValueError("method 只支持 adaptive 或 otsu")

    if invert:
        binary = cv2.bitwise_not(binary)

    imwrite_unicode(out_path, binary)
    return out_path


def preprocess_binary(
    image_path: str,
    out_path: Optional[str] = None,
    method: str = "adaptive",
    scale: float = 2.0,
    invert: bool = False,
    filter_icons: bool = False,
):
    """
    图片预处理：
    1. 读取图片
    2. 放大
    3. 灰度化
    4. 降噪
    5. 二值化
    6. 保存预处理图片

    method:
        adaptive：适合光照不均、截图、游戏界面、票据
        otsu：适合背景比较干净、黑白分明的图片
    """
    if out_path is None:
        p = Path(image_path)
        out_path = str(p.with_name(p.stem + "_binary.png"))

    img = imread_unicode(image_path)
    return preprocess_binary_image(
        img=img,
        out_path=out_path,
        method=method,
        scale=scale,
        invert=invert,
        filter_icons=filter_icons,
    )


def create_ocr(lang: str = "ch", device: str = "cpu"):
    """
    PaddleOCR 3.x 初始化。
    默认关闭文本行方向分类，避免额外加载 PP-LCNet_x1_0_textline_ori。
    如果你要识别旋转文字，再把 use_textline_orientation 改成 True。
    """
    require_paddleocr()
    return PaddleOCR(
        lang=lang,
        device=device,
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        text_detection_model_name="PP-OCRv5_mobile_det",
        text_recognition_model_name="PP-OCRv5_mobile_rec",
    )


def object_to_dict(obj):
    """
    尽量把 PaddleOCR 3.x 的结果对象转成 dict。
    不同小版本结果对象字段可能略有差异，所以这里做宽松兼容。
    """
    if isinstance(obj, dict):
        return obj

    for attr in ("json", "res"):
        if hasattr(obj, attr):
            value = getattr(obj, attr)
            if callable(value):
                value = value()
            if isinstance(value, dict):
                return value

    if hasattr(obj, "__dict__"):
        return obj.__dict__

    return {}


def parse_paddleocr_v3_result(raw_result):
    """
    解析 PaddleOCR 3.x predict() 结果。
    主要读取 rec_texts / rec_scores。
    """
    lines = []

    if raw_result is None:
        return lines

    for res in raw_result:
        data = object_to_dict(res)

        if "res" in data and isinstance(data["res"], dict):
            data = data["res"]

        texts = data.get("rec_texts", [])
        scores = data.get("rec_scores", [])

        for i, text in enumerate(texts):
            text = str(text).strip()
            if not text:
                continue

            score = None
            if i < len(scores):
                try:
                    score = float(scores[i])
                except Exception:
                    score = None

            lines.append(
                {
                    "text": text,
                    "score": score,
                }
            )

    return lines


def parse_paddleocr_v2_result(raw_result):
    """
    解析 PaddleOCR 2.x ocr() 结果。
    常见结构：
    [
        [
            [box, [text, score]],
            [box, [text, score]],
        ]
    ]
    或：
    [
        [box, [text, score]],
        [box, [text, score]],
    ]
    """
    lines = []

    if not raw_result:
        return lines

    # 兼容 result = [ [line1, line2, ...] ]
    if (
        isinstance(raw_result, list)
        and len(raw_result) == 1
        and isinstance(raw_result[0], list)
    ):
        candidates = raw_result[0]
    else:
        candidates = raw_result

    for item in candidates:
        if not item or len(item) < 2:
            continue

        rec = item[1]

        if isinstance(rec, (list, tuple)) and len(rec) >= 2:
            text = str(rec[0]).strip()
            try:
                score = float(rec[1])
            except Exception:
                score = None

            if text:
                lines.append(
                    {
                        "text": text,
                        "score": score,
                    }
                )

    return lines


def run_ocr(ocr, image_path: str):
    """
    PaddleOCR 3.x 只使用 predict()。
    不再调用 ocr.ocr(..., cls=True)，否则 3.x 会报 unexpected keyword argument 'cls'。
    """
    raw = ocr.predict(image_path)
    return parse_paddleocr_v3_result(raw)


def normalize_ocr_text(text):
    """
    OCR 文本归一化：字母数字保留，其它字符统一替换为英文逗号。
    """
    normalized = re.sub(r"[^0-9A-Za-z]+", ",", str(text or ""))
    normalized = re.sub(r",{2,}", ",", normalized)
    return normalized.strip(",")


def normalized_text_from_lines(lines):
    parts = []
    for item in lines:
        text = normalize_ocr_text(item.get("text", ""))
        if text:
            parts.append(text)
    return ",".join(parts)


def best_score_result_from_lines(lines):
    best = None
    best_score = None
    for item in lines:
        text = normalize_ocr_text(item.get("text", ""))
        if not text:
            continue

        score = item.get("score")
        try:
            score_value = float(score)
        except Exception:
            score_value = -1.0
            score = None

        if best is None or score_value > best_score:
            best = {
                "text": text,
                "score": score,
            }
            best_score = score_value

    return best


def write_best_ocr_result(lines, out_path=OCR_BEST_RESULT_PATH):
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    best = best_score_result_from_lines(lines)
    payload = {
        "text": "",
        "score": None,
        "updated_at": time.time(),
    }
    if best:
        payload.update(best)

    tmp_path = f"{out_path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    os.replace(tmp_path, out_path)
    return payload


def digits_from_lines(lines):
    normalized = normalized_text_from_lines(lines)
    return re.findall(r"\d+", normalized)


def capture_window_top_right(
    width=DEFAULT_TOP_RIGHT_WIDTH,
    height=DEFAULT_TOP_RIGHT_HEIGHT,
    hwnd=0,
    right_offset=0,
    top_offset=0,
):
    """
    捕获游戏窗口客户区右上角区域。
    """
    require_cv2()
    require_numpy()
    enable_windows_dpi_awareness()
    from autonav_config import (
        DEFAULT_GAME_WINDOW_KEYWORDS,
        GAME_PROCESS_NAME_KEYWORDS,
        GAME_WINDOW_CLASS_EXACT,
        GAME_WINDOW_TITLE_EXACT,
    )
    from windows_ops import capture_window_region_bgr_mss, wait_for_game_window
    import win32gui

    width = int(width)
    height = int(height)
    hwnd = int(hwnd or 0)
    right_offset = max(0, int(right_offset))
    top_offset = max(0, int(top_offset))

    if hwnd <= 0:
        window_info = wait_for_game_window(
            keywords=DEFAULT_GAME_WINDOW_KEYWORDS,
            timeout=8,
            strict_title=GAME_WINDOW_TITLE_EXACT,
            strict_class=GAME_WINDOW_CLASS_EXACT,
            process_name_keywords=GAME_PROCESS_NAME_KEYWORDS,
        )
        if window_info is None:
            raise TimeoutError("未找到游戏窗口")
        hwnd = int(window_info["hwnd"])
    elif not win32gui.IsWindow(hwnd):
        raise RuntimeError(f"窗口句柄无效: {hwnd}")

    client_rect = win32gui.GetClientRect(hwnd)
    client_w = int(client_rect[2] - client_rect[0])
    client_h = int(client_rect[3] - client_rect[1])
    if client_w < width + right_offset or client_h < height + top_offset:
        raise RuntimeError(
            f"窗口客户区过小: {client_w}x{client_h}, "
            f"需要 width={width}+right_offset={right_offset}, "
            f"height={height}+top_offset={top_offset}"
        )

    rel_x = int(client_w - width - right_offset)
    rel_y = int(top_offset)
    frame = capture_window_region_bgr_mss(hwnd, (rel_x, rel_y, width, height))
    return frame, {
        "hwnd": hwnd,
        "client_w": client_w,
        "client_h": client_h,
        "relative_rect": (rel_x, rel_y, width, height),
    }


def build_ocr_preview(crop_bgr, lines, digits, meta):
    require_cv2()
    preview = crop_bgr.copy()
    cv2.rectangle(
        preview,
        (0, 0),
        (preview.shape[1] - 1, preview.shape[0] - 1),
        (0, 80, 255),
        2,
        cv2.LINE_AA,
    )
    cv2.putText(
        preview,
        "top-right 350x100 OCR",
        (8, 22),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (0, 255, 255),
        1,
        cv2.LINE_AA,
    )
    digits_text = ",".join(digits) if digits else "EMPTY"
    cv2.putText(
        preview,
        f"digits: {digits_text}",
        (8, 48),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (0, 255, 0) if digits else (0, 0, 255),
        1,
        cv2.LINE_AA,
    )
    raw_text = normalized_text_from_lines(lines) if lines else "no text"
    if len(raw_text) > 46:
        raw_text = raw_text[:43] + "..."
    cv2.putText(
        preview,
        raw_text,
        (8, 74),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.48,
        (255, 255, 255),
        1,
        cv2.LINE_AA,
    )
    rel_x, rel_y, width, height = meta["relative_rect"]
    cv2.putText(
        preview,
        f"rect=({rel_x},{rel_y},{width},{height})",
        (8, 94),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.42,
        (180, 220, 255),
        1,
        cv2.LINE_AA,
    )
    return preview


def run_window_top_right_ocr(args):
    os.makedirs(RUNTIME_DIR, exist_ok=True)

    crop_bgr, meta = capture_window_top_right(
        width=args.region_width,
        height=args.region_height,
        hwnd=args.hwnd,
        right_offset=args.region_right_offset,
        top_offset=args.region_top_offset,
    )

    crop_path = args.crop_out or os.path.join(RUNTIME_DIR, "ocr_top_right_crop.png")
    binary_path = args.binary_out or os.path.join(RUNTIME_DIR, "ocr_top_right_binary.png")
    preview_path = args.preview_out or os.path.join(RUNTIME_DIR, "ocr_top_right_preview.png")

    ocr_bgr = filter_currency_icons(crop_bgr) if args.filter_icons else crop_bgr
    imwrite_unicode(crop_path, ocr_bgr)
    preprocess_binary_image(
        img=ocr_bgr,
        out_path=binary_path,
        method=args.method,
        scale=args.scale,
        invert=args.invert,
        filter_icons=False,
    )

    print(
        "[INFO] 已截取窗口右上角区域: "
        f"hwnd={meta['hwnd']} client={meta['client_w']}x{meta['client_h']} "
        f"rect={meta['relative_rect']}"
    )
    print(f"[INFO] 裁剪图已保存: {crop_path}")
    print(f"[INFO] 二值化图片已保存: {binary_path}")

    ocr = create_ocr(
        lang=args.lang,
        device=args.device,
    )
    lines = run_ocr(ocr, binary_path)
    best_result = write_best_ocr_result(lines)
    normalized_text = normalized_text_from_lines(lines)
    digits = digits_from_lines(lines)
    preview = build_ocr_preview(ocr_bgr, lines, digits, meta)
    imwrite_unicode(preview_path, preview)
    print(f"[INFO] OCR预览图已保存: {preview_path}")

    print("\n--------- 数字识别结果 ---------")
    if digits:
        print("digits=" + ",".join(digits))
    else:
        print("[EMPTY] 未识别到数字")

    print("\n--------- OCR 原始文本 ---------")
    if not lines:
        print("[EMPTY] 未识别到文本")
    else:
        for i, item in enumerate(lines, start=1):
            text = normalize_ocr_text(item["text"])
            score = item.get("score")
            if score is None:
                print(f"{i}. {text}")
            else:
                print(f"{i}. {text}    score={score:.4f}")
        print(f"normalized={normalized_text}")
    if best_result["text"]:
        score = best_result.get("score")
        score_text = "" if score is None else f" score={float(score):.4f}"
        print(f"best_score_result={best_result['text']}{score_text}")
    else:
        print("best_score_result=")

    if args.save_txt:
        with open(args.save_txt, "w", encoding="utf-8") as f:
            f.write(normalized_text)
        print(f"\n[INFO] 文本已保存: {args.save_txt}")

    if args.show_preview:
        cv2.imshow("ocr_top_right_preview", preview)
        cv2.waitKey(0)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--image",
        default=None,
        help="输入图片路径",
    )
    parser.add_argument(
        "--window-top-right",
        action="store_true",
        help="截取游戏窗口客户区右上角区域进行数字识别",
    )
    parser.add_argument(
        "--hwnd",
        type=int,
        default=0,
        help="可选：指定窗口句柄；不填则自动查找游戏窗口",
    )
    parser.add_argument(
        "--region-width",
        type=int,
        default=DEFAULT_TOP_RIGHT_WIDTH,
        help="窗口右上角识别区域宽度",
    )
    parser.add_argument(
        "--region-height",
        type=int,
        default=DEFAULT_TOP_RIGHT_HEIGHT,
        help="窗口右上角识别区域高度",
    )
    parser.add_argument(
        "--region-right-offset",
        type=int,
        default=0,
        help="窗口区域模式：识别框距离客户区右边的像素偏移",
    )
    parser.add_argument(
        "--region-top-offset",
        type=int,
        default=0,
        help="窗口区域模式：识别框距离客户区顶部的像素偏移",
    )
    parser.add_argument(
        "--crop-out",
        default=None,
        help="窗口区域模式：保存原始裁剪图路径",
    )
    parser.add_argument(
        "--binary-out",
        default=None,
        help="窗口区域模式：保存二值化图路径",
    )
    parser.add_argument(
        "--preview-out",
        default=None,
        help="窗口区域模式：保存带识别结果的预览图路径",
    )
    parser.add_argument(
        "--show-preview",
        action="store_true",
        help="窗口区域模式：弹出 OpenCV 预览窗口",
    )
    parser.add_argument(
        "--lang",
        default="ch",
        help="识别语言，中文用 ch，英文用 en",
    )
    parser.add_argument(
        "--device",
        default="cpu",
        help="推理设备，CPU 用 cpu，GPU 可尝试 gpu:0",
    )
    parser.add_argument(
        "--method",
        default="adaptive",
        choices=["adaptive", "otsu"],
        help="二值化方法：adaptive 或 otsu",
    )
    parser.add_argument(
        "--scale",
        type=float,
        default=2.0,
        help="预处理放大倍数，小字建议 2.0 或 3.0",
    )
    parser.add_argument(
        "--invert",
        action="store_true",
        help="是否黑白反转。白字黑底时可以加这个参数",
    )
    parser.add_argument(
        "--filter-icons",
        action="store_true",
        help="过滤右上角区域内的金色/灰色小圆形图标",
    )
    parser.add_argument(
        "--save-txt",
        default=None,
        help="可选：保存识别文本到 txt 文件",
    )
    args = parser.parse_args()

    if args.window_top_right:
        run_window_top_right_ocr(args)
        return

    if not args.image:
        parser.error("图片模式需要 --image；窗口右上角识别请使用 --window-top-right")

    binary_path = preprocess_binary(
        image_path=args.image,
        method=args.method,
        scale=args.scale,
        invert=args.invert,
        filter_icons=args.filter_icons,
    )

    print(f"[INFO] 二值化图片已保存：{binary_path}")

    ocr = create_ocr(
        lang=args.lang,
        device=args.device,
    )

    lines = run_ocr(ocr, binary_path)
    best_result = write_best_ocr_result(lines)

    print("\n--------- OCR 识别结果 ---------")

    if not lines:
        print("[EMPTY] 未识别到文本")
        print("best_score_result=")
        return

    text_lines = []

    for i, item in enumerate(lines, start=1):
        text = normalize_ocr_text(item["text"])
        if not text:
            continue
        score = item.get("score")

        if score is None:
            line = f"{i}. {text}"
        else:
            line = f"{i}. {text}    score={score:.4f}"

        print(line)
        text_lines.append(text)

    final_text = ",".join(text_lines)
    print(f"normalized={final_text}")
    if best_result["text"]:
        score = best_result.get("score")
        score_text = "" if score is None else f" score={float(score):.4f}"
        print(f"best_score_result={best_result['text']}{score_text}")
    else:
        print("best_score_result=")

    if args.save_txt:
        with open(args.save_txt, "w", encoding="utf-8") as f:
            f.write(final_text)
        print(f"\n[INFO] 文本已保存：{args.save_txt}")


if __name__ == "__main__":
    main()
