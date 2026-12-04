import cv2
from auto_paodao.vision.image_io import imread, imwrite

from auto_paodao import paths

ALLOWED_DIRECTIONS = {"东", "南", "西", "北", "东北", "东南", "西北", "西南"}

def load_direction_templates(txt_path):
    templates = []
    with open(txt_path, 'r', encoding='gb18030') as f:
        for line in f:
            s = line.strip().split('$')
            if len(s) < 4:
                continue

            pattern = s[0].strip()
            category = s[1].strip()
            score_str = s[2].strip()
            size = int(s[3].strip())

            # 只保留方向模板
            if category not in ALLOWED_DIRECTIONS:
                continue

            if score_str.count('.') > 1:
                score = float('0.' + score_str.split('.')[-1])
            else:
                score = float(score_str)

            templates.append({
                "pattern": pattern,
                "category": category,
                "score": score,
                "size": size,
            })
    return templates

def image_to_pattern(image, size):
    if image is None:
        raise ValueError("输入图片为空")

    # 如果是彩色图，转灰度
    if len(image.shape) == 3:
        im_gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    else:
        im_gray = image.copy()

    # 缩放到模板尺寸
    im_resize = cv2.resize(im_gray, (size, size), interpolation=cv2.INTER_NEAREST)

    # 二值化
    _, im_bin = cv2.threshold(im_resize, 127, 255, cv2.THRESH_BINARY)

    # 转 bit 串
    bits = ''.join('1' if x > 128 else '0' for x in im_bin.flatten())

    # 补到 4 的倍数，方便转 hex
    pad_len = (-len(bits)) % 4
    if pad_len:
        bits += '0' * pad_len

    # 4 bit -> 1 hex
    hexstr = ''.join(f'{int(bits[i:i+4], 2):X}' for i in range(0, len(bits), 4))
    return hexstr

def hamming_distance(a, b):
    return sum(c1 != c2 for c1, c2 in zip(a, b)) + abs(len(a) - len(b))

def detect_direction(image, templates):
    best = None
    best_dist = float("inf")

    for tpl in templates:
        candidate_pattern = image_to_pattern(image, tpl["size"])
        dist = hamming_distance(candidate_pattern, tpl["pattern"])

        if dist < best_dist:
            best_dist = dist
            best = tpl

    if best is None:
        return None

    return {
        "direction": best["category"],   # 最终识别出的方位
        "distance": best_dist,           # 越小越像
        "template_score": best["score"], # 模板原始分数
        "size": best["size"],
        "pattern": best["pattern"],
    }

def main():
    templates = load_direction_templates(paths.data_path("delta_directions.txt"))

    img = imread(paths.template_path("spawn.png"))
    result = detect_direction(img, templates)

    if result:
        print("识别方位:", result["direction"])
        print("匹配距离:", result["distance"])
        print("模板分数:", result["template_score"])
    else:
        print("未识别到方向")


if __name__ == "__main__":
    main()