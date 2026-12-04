import time
import ctypes
import os

import cv2
import numpy as np
import win32api
import win32gui
import win32con
import win32ui


from auto_paodao import paths


PROJECT_DIR = paths.PROJECT_ROOT
PNG_DIR = paths.TEMPLATES_DIR
进入仓库模板 = os.path.join(PNG_DIR, "enter_storage.png")
批量出售按钮模板 = os.path.join(PNG_DIR, "bulk_sell_button.png")
模板匹配阈值 = 0.72
点击间隔 = 0.15
物品合并距离 = 50
按钮点击后延迟 = 2.0


def enable_dpi_awareness():
    """
    防止 Windows 缩放比例导致截图坐标偏移。
    """
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def find_window_by_keyword(keyword="三角洲行动"):
    """
    通过窗口标题关键词查找窗口，优先选择面积最大的可见窗口。
    """
    windows = []

    def callback(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return

        title = win32gui.GetWindowText(hwnd)
        if keyword not in title:
            return

        try:
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            width = right - left
            height = bottom - top
            area = width * height

            if width > 100 and height > 100:
                windows.append((area, hwnd, title, (left, top, right, bottom)))
        except Exception:
            pass

    win32gui.EnumWindows(callback, None)

    if not windows:
        raise RuntimeError(f"没有找到窗口：{keyword}")

    windows.sort(reverse=True, key=lambda x: x[0])

    area, hwnd, title, rect = windows[0]

    print(f"[INFO] 找到窗口 hwnd={hwnd}")
    print(f"[INFO] title={title}")
    print(f"[INFO] rect={rect}")

    return hwnd


def activate_window(hwnd):
    """
    BitBlt 截的是屏幕实际像素，所以窗口需要在前台，不能被遮挡。
    """
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        time.sleep(0.2)

    try:
        win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
        win32gui.BringWindowToTop(hwnd)
        win32gui.SetForegroundWindow(hwnd)
        time.sleep(0.2)
    except Exception as e:
        print(f"[WARN] 窗口置前失败：{e}")


def get_client_screen_rect(hwnd):
    """
    获取窗口客户区在屏幕上的真实位置。
    """
    left, top, right, bottom = win32gui.GetClientRect(hwnd)

    client_w = right - left
    client_h = bottom - top

    if client_w <= 0 or client_h <= 0:
        raise RuntimeError("客户区尺寸异常")

    screen_left, screen_top = win32gui.ClientToScreen(hwnd, (0, 0))

    print(f"[DEBUG] client_size={client_w}x{client_h}")
    print(f"[DEBUG] client_screen_left_top=({screen_left}, {screen_top})")

    return screen_left, screen_top, client_w, client_h


def capture_screen_region_win32(left, top, width, height):
    """
    使用 Win32 BitBlt 截取屏幕区域。
    不使用 mss。
    """
    left = int(left)
    top = int(top)
    width = int(width)
    height = int(height)

    if width <= 0 or height <= 0:
        raise RuntimeError(f"截图区域尺寸异常: {width}x{height}")

    hdesktop = win32gui.GetDC(0)
    src_dc = win32ui.CreateDCFromHandle(hdesktop)

    mem_dc = src_dc.CreateCompatibleDC()

    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(src_dc, width, height)

    mem_dc.SelectObject(bmp)

    try:
        mem_dc.BitBlt(
            (0, 0),
            (width, height),
            src_dc,
            (left, top),
            win32con.SRCCOPY
        )

        bmp_info = bmp.GetInfo()
        bmp_bytes = bmp.GetBitmapBits(True)

        img = np.frombuffer(bmp_bytes, dtype=np.uint8)
        img = img.reshape((bmp_info["bmHeight"], bmp_info["bmWidth"], 4))

        # BGRA -> BGR
        img = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)

        return img

    finally:
        win32gui.DeleteObject(bmp.GetHandle())
        mem_dc.DeleteDC()
        src_dc.DeleteDC()
        win32gui.ReleaseDC(0, hdesktop)


def capture_client_win32(hwnd):
    """
    截取整个窗口客户区，用于全窗口模板匹配。
    """
    screen_left, screen_top, client_w, client_h = get_client_screen_rect(hwnd)
    return capture_screen_region_win32(
        screen_left,
        screen_top,
        client_w,
        client_h,
    )


def capture_client_region_win32(hwnd, x, y, w, h):
    """
    截取窗口客户区内部指定区域。

    x, y, w, h 是相对于窗口内容左上角的坐标。
    """
    screen_left, screen_top, client_w, client_h = get_client_screen_rect(hwnd)

    x = int(x)
    y = int(y)
    w = int(w)
    h = int(h)

    if x < 0:
        x = 0
    if y < 0:
        y = 0

    if x + w > client_w:
        w = client_w - x
    if y + h > client_h:
        h = client_h - y

    if w <= 0 or h <= 0:
        raise RuntimeError(
            f"截图区域越界: x={x}, y={y}, w={w}, h={h}, "
            f"client={client_w}x{client_h}"
        )

    abs_left = screen_left + x
    abs_top = screen_top + y

    print(f"[DEBUG] region_in_client=({x}, {y}, {w}, {h})")
    print(f"[DEBUG] region_on_screen=({abs_left}, {abs_top}, {w}, {h})")

    img = capture_screen_region_win32(
        abs_left,
        abs_top,
        w,
        h
    )

    return img


def get_client_size(hwnd):
    _, _, width, height = win32gui.GetClientRect(int(hwnd))
    return int(width), int(height)


def click_client_point(hwnd, x, y):
    sx, sy = win32gui.ClientToScreen(int(hwnd), (int(x), int(y)))
    win32api.SetCursorPos((int(sx), int(sy)))
    time.sleep(0.03)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.03)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    return int(sx), int(sy)


def load_template_gray(path, name):
    if not os.path.exists(path):
        raise FileNotFoundError(f"{name} 模板不存在: {path}")

    raw = np.fromfile(path, dtype=np.uint8)
    image = cv2.imdecode(raw, cv2.IMREAD_GRAYSCALE)
    if image is None:
        raise FileNotFoundError(f"{name} 模板读取失败: {path}")

    h, w = image.shape[:2]
    print(f"[INFO] 模板加载成功: {name}, size={w}x{h}, path={path}")
    return image, (int(w), int(h))


def match_template(screen_bgr, template_gray):
    screen_gray = cv2.cvtColor(screen_bgr, cv2.COLOR_BGR2GRAY)
    sh, sw = screen_gray.shape[:2]
    th, tw = template_gray.shape[:2]
    if tw <= 0 or th <= 0 or tw > sw or th > sh:
        return 0.0, (0, 0)

    result = cv2.matchTemplate(screen_gray, template_gray, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(result)
    return float(max_val), (int(max_loc[0]), int(max_loc[1]))


def click_template(hwnd, template_path, name, threshold=模板匹配阈值):
    frame = capture_client_win32(hwnd)
    template_gray, template_size = load_template_gray(template_path, name)
    score, top_left = match_template(frame, template_gray)
    if score < float(threshold):
        raise RuntimeError(f"{name} 匹配失败: score={score:.3f}, threshold={threshold}")

    tw, th = template_size
    cx = int(top_left[0] + tw // 2)
    cy = int(top_left[1] + th // 2)
    sx, sy = click_client_point(hwnd, cx, cy)
    print(
        f"[CLICK] {name}: score={score:.3f}, "
        f"client=({cx},{cy}), screen=({sx},{sy})"
    )
    return True


def 过滤小mask区域(mask, min_pixels=100):
    """
    删除 mask 中像素面积小于 min_pixels 的连通区域。
    """
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(
        mask,
        connectivity=8,
    )

    filtered = np.zeros_like(mask)
    for label in range(1, num_labels):
        area = int(stats[label, cv2.CC_STAT_AREA])
        if area >= int(min_pixels):
            filtered[labels == label] = 255

    return filtered


def 检测并标注颜色物品(
    marked_img,
    hsv,
    lower,
    upper,
    box_color,
    center_color=(0, 255, 0),
    min_pixels=100,
    min_area=100,
    min_w=5,
    min_h=5,
    max_w=300,
    max_h=300
):
    """
    根据给定 HSV 范围检测候选物品色块。
    返回该颜色的 mask 和检测到的物品坐标。
    """
    mask = cv2.inRange(hsv, lower, upper)

    # 去除小噪点
    mask = 过滤小mask区域(mask, min_pixels=min_pixels)

    # 形态学处理
    kernel = np.ones((3, 3), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=1)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=1)

    contours, _ = cv2.findContours(
        mask,
        cv2.RETR_EXTERNAL,
        cv2.CHAIN_APPROX_SIMPLE
    )

    items = []

    for cnt in contours:
        area = cv2.contourArea(cnt)

        if area < min_area:
            continue

        x, y, w, h = cv2.boundingRect(cnt)

        if w < min_w or h < min_h:
            continue

        if w > max_w or h > max_h:
            continue

        cx = x + w // 2
        cy = y + h // 2

        print(
            f"[CANDIDATE] x={x}, y={y}, w={w}, h={h}, "
            f"center=({cx}, {cy}), area={int(area)}"
        )

        items.append(
            {
                "center": (int(cx), int(cy)),
                "rect": (int(x), int(y), int(w), int(h)),
                "area": float(area),
                "box_color": tuple(int(v) for v in box_color),
            }
        )

    return mask, items


def _合并矩形(rect_a, rect_b):
    ax, ay, aw, ah = rect_a
    bx, by, bw, bh = rect_b
    x1 = min(ax, bx)
    y1 = min(ay, by)
    x2 = max(ax + aw, bx + bw)
    y2 = max(ay + ah, by + bh)
    return int(x1), int(y1), int(x2 - x1), int(y2 - y1)


def 合并重复物品区域(items, merge_distance=物品合并距离):
    """
    将同一物品内多个颜色候选框合并为一个最终物品框。
    """
    groups = []
    for item in sorted(items, key=lambda data: data["area"], reverse=True):
        cx, cy = item["center"]
        matched_group = None

        for group in groups:
            for member in group["members"]:
                mx, my = member["center"]
                if abs(cx - mx) <= int(merge_distance) and abs(cy - my) <= int(merge_distance):
                    matched_group = group
                    break
            if matched_group is not None:
                break

        if matched_group is None:
            groups.append(
                {
                    "members": [item],
                    "rect": item["rect"],
                    "area": float(item["area"]),
                    "color": item.get("color", ""),
                    "box_color": item.get("box_color", (0, 255, 0)),
                }
            )
            continue

        matched_group["members"].append(item)
        matched_group["rect"] = _合并矩形(matched_group["rect"], item["rect"])
        matched_group["area"] += float(item["area"])
        if float(item["area"]) > float(max(m["area"] for m in matched_group["members"][:-1])):
            matched_group["color"] = item.get("color", matched_group["color"])
            matched_group["box_color"] = item.get("box_color", matched_group["box_color"])

    merged_items = []
    for group in groups:
        x, y, w, h = group["rect"]
        center = (int(x + w // 2), int(y + h // 2))
        merged_items.append(
            {
                "center": center,
                "rect": (int(x), int(y), int(w), int(h)),
                "area": float(group["area"]),
                "color": group["color"],
                "box_color": group["box_color"],
                "parts": len(group["members"]),
            }
        )

    merged_items.sort(key=lambda data: (data["center"][1], data["center"][0]))
    return merged_items


def 绘制最终物品区域(marked_img, items):
    for item in items:
        x, y, w, h = item["rect"]
        cx, cy = item["center"]
        box_color = item.get("box_color", (0, 255, 0))
        color_name = item.get("color", "")

        cv2.rectangle(marked_img, (x, y), (x + w, y + h), box_color, 2)
        cv2.circle(marked_img, (cx, cy), 4, (0, 255, 0), -1)
        cv2.putText(
            marked_img,
            f"{color_name}:{item.get('parts', 1)}",
            (x, max(14, y - 4)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            box_color,
            1,
            cv2.LINE_AA,
        )


def main():
    enable_dpi_awareness()

    hwnd = find_window_by_keyword("三角洲行动")
    activate_window(hwnd)

    print("[INFO] 先点击进入仓库，再获取物品区域图片")
    click_template(hwnd, 进入仓库模板, "进入仓库", threshold=模板匹配阈值)
    time.sleep(按钮点击后延迟)

    # 物品存放空间区域
    # 注意：这是窗口客户区内部坐标，不是桌面屏幕坐标
    x, y, w, h = 1015, 96, 500, 728

    img = capture_client_region_win32(hwnd, x, y, w, h)
    cv2.imshow("item_area", img)

    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)

    marked_img = img.copy()
    all_mask = np.zeros(hsv.shape[:2], dtype=np.uint8)

    # 使用你提供的 HSV 颜色范围
    color_rules = {
        "红": {
            "lower": np.array([159, 65, 0], dtype=np.uint8),
            "upper": np.array([178, 117, 76], dtype=np.uint8),
            "box_color": (0, 0, 255),       # 红色框
        },
        "金": {
            "lower": np.array([12, 18, 46], dtype=np.uint8),
            "upper": np.array([21, 101, 72], dtype=np.uint8),
            "box_color": (0, 215, 255),     # 金色框
        },
        "紫": {
            "lower": np.array([111, 59, 37], dtype=np.uint8),
            "upper": np.array([137, 85, 100], dtype=np.uint8),
            "box_color": (255, 0, 255),     # 紫色框
        },
        "蓝": {
            "lower": np.array([101, 95, 33], dtype=np.uint8),
            "upper": np.array([104, 125, 255], dtype=np.uint8),
            "box_color": (255, 0, 0),       # 蓝色框
        },
        "绿": {
            "lower": np.array([63, 67, 32], dtype=np.uint8),
            "upper": np.array([93, 104, 73], dtype=np.uint8),
            "box_color": (0, 255, 0),       # 绿色框
        },
        "白": {
            "lower": np.array([88, 31, 38], dtype=np.uint8),
            "upper": np.array([107, 46, 73], dtype=np.uint8),
            "box_color": (255, 255, 255),   # 白色框
        },
    }

    total_count = 0
    color_counts = {}
    detected_items = []

    for color_name, rule in color_rules.items():
        mask, items = 检测并标注颜色物品(
            marked_img=marked_img,
            hsv=hsv,
            lower=rule["lower"],
            upper=rule["upper"],
            box_color=rule["box_color"],
            center_color=(0, 255, 0),  # 中心点绿色
            min_pixels=100,
            min_area=100,
            min_w=5,
            min_h=5,
            max_w=300,
            max_h=300
        )

        all_mask = cv2.bitwise_or(all_mask, mask)
        for item in items:
            item["color"] = color_name
        detected_items.extend(items)
        color_counts[color_name] = len(items)

    detected_items = 合并重复物品区域(detected_items, merge_distance=物品合并距离)
    marked_img = img.copy()
    绘制最终物品区域(marked_img, detected_items)
    total_count = len(detected_items)
    color_counts = {}
    for item in detected_items:
        color_name = item.get("color", "")
        color_counts[color_name] = color_counts.get(color_name, 0) + 1

    for color_name, count in color_counts.items():
        print(f"[INFO] {color_name} 物品数量: {count}")

    print(f"[INFO] 总物品数量: {total_count}")

    cv2.imshow("mask", all_mask)
    cv2.imshow("marked_items", marked_img)
    cv2.waitKey(1)

    if not detected_items:
        print("[INFO] 未识别到可点击物品，停止鼠标操作")
        cv2.waitKey(0)
        cv2.destroyAllWindows()
        return

    print("[INFO] 颜色识别已完成，点击批量出售按钮")
    click_template(hwnd, 批量出售按钮模板, "批量出售按钮", threshold=模板匹配阈值)
    time.sleep(按钮点击后延迟)

    print("[INFO] 批量出售按钮已点击，开始依次点击物品")
    for index, item in enumerate(detected_items, start=1):
        cx, cy = item["center"]
        click_x = int(x + cx)
        click_y = int(y + cy)
        sx, sy = click_client_point(hwnd, click_x, click_y)
        print(
            f"[CLICK] item #{index}: color={item['color']}, "
            f"roi_center=({cx},{cy}), client=({click_x},{click_y}), screen=({sx},{sy})"
        )
        time.sleep(点击间隔)

    cv2.waitKey(0)
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
