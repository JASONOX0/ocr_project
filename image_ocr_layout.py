"""识别一张普通图片中位于不同位置的多个字符串。"""

import argparse
import csv
import json
import statistics
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from ocr_core import (
    OCRPrediction,
    accept_prediction,
    binarize,
    classify_text_patch,
    load_charset,
    load_model,
    predict_image,
    preprocess,
)
from symbol_postprocess import _to_subscript, _to_superscript, postprocess_detailed


ROOT = Path(__file__).resolve().parent

# Large geological maps are trusted local inputs. Pillow's generic archive-bomb
# threshold is replaced below with an explicit, user-visible project limit.
Image.MAX_IMAGE_PIXELS = None

LATIN_CONFUSABLES = {
    "Α": "A", "А": "A", "а": "a",
    "Β": "B", "В": "B",
    "С": "C", "Ϲ": "C", "с": "c",
    "Ε": "E", "Е": "E", "е": "e",
    "Η": "H", "Н": "H",
    "Ι": "I", "І": "I", "і": "i",
    "Κ": "K", "К": "K",
    "Μ": "M", "М": "M",
    "Ν": "N", "И": "N",
    "Ο": "O", "О": "O", "ο": "o", "о": "o",
    "Ρ": "P", "Р": "P", "р": "p",
    "Τ": "T", "Т": "T",
    "Χ": "X", "Х": "X", "х": "x",
    "Υ": "Y", "у": "y",
    "Ζ": "Z", "з": "z",
    "⋅": ".",
}


class ImageBox:
    __slots__ = (
        "index", "x0", "y0", "x1", "y1", "center_x", "center_y",
        "width", "height", "ink_area",
    )

    def __init__(self, index, x0, y0, x1, y1, ink_area=0):
        self.index = int(index)
        self.x0 = float(x0)
        self.y0 = float(y0)
        self.x1 = float(x1)
        self.y1 = float(y1)
        self.center_x = (self.x0 + self.x1) / 2.0
        self.center_y = (self.y0 + self.y1) / 2.0
        self.width = self.x1 - self.x0
        self.height = self.y1 - self.y0
        self.ink_area = int(ink_area)

    @property
    def bbox(self):
        return int(self.x0), int(self.y0), int(self.x1), int(self.y1)


class DisjointSet:
    def __init__(self):
        self.parent = []

    def add(self):
        index = len(self.parent)
        self.parent.append(index)
        return index

    def find(self, value):
        while self.parent[value] != value:
            self.parent[value] = self.parent[self.parent[value]]
            value = self.parent[value]
        return value

    def union(self, left, right):
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root != right_root:
            self.parent[right_root] = left_root


def parse_region(text, image_width, image_height):
    if not text:
        return 0, 0, image_width, image_height
    parts = [int(round(float(value))) for value in text.replace(",", " ").split()]
    if len(parts) != 4:
        raise SystemExit("--region 格式应为 x0,y0,x1,y1，例如 --region 100,50,800,500")
    x0, y0, x1, y1 = parts
    x0, x1 = sorted((max(0, x0), min(image_width, x1)))
    y0, y1 = sorted((max(0, y0), min(image_height, y1)))
    if x1 <= x0 or y1 <= y0:
        raise SystemExit("--region 不在图片有效范围内")
    return x0, y0, x1, y1


def make_ink_mask(
    image,
    threshold=None,
    invert="auto",
    include_colored=False,
    max_color_spread=45,
    threshold_mode="auto",
    local_radius=15,
    local_contrast=25,
):
    """生成黑字白底识别图和二值墨迹 mask。"""
    rgb = np.asarray(image.convert("RGB"), dtype=np.uint8)
    processed = preprocess(image)
    gray = np.asarray(processed, dtype=np.uint8)
    spread = rgb.max(axis=2).astype(np.int16) - rgb.min(axis=2).astype(np.int16)

    if invert == "yes":
        use_invert = True
    elif invert == "no":
        use_invert = False
    else:
        # 用整体亮度而不是 Otsu 前景占比判断极性。彩色底图可能有一半
        # 区域低于全局阈值，但这不代表它是黑底白字。
        use_invert = float(np.median(gray)) < 127

    if threshold is not None:
        selected_mode = "otsu"
        dark = gray < int(threshold)
        ink = ~dark if use_invert else dark
    else:
        colored_fraction = float((spread > max_color_spread).mean())
        selected_mode = threshold_mode
        if selected_mode == "auto":
            selected_mode = "adaptive" if colored_fraction >= 0.08 else "otsu"

        if selected_mode == "adaptive":
            background = np.asarray(
                processed.filter(ImageFilter.GaussianBlur(radius=max(1, local_radius))),
                dtype=np.int16,
            )
            values = gray.astype(np.int16)
            if use_invert:
                ink = values >= background + int(local_contrast)
            else:
                ink = values <= background - int(local_contrast)
        else:
            dark = binarize(processed)
            ink = ~dark if use_invert else dark

    if not include_colored:
        ink &= spread <= max_color_spread

    cleaned = 255 - gray if use_invert else gray.copy()
    cleaned[~ink] = 255
    return Image.fromarray(cleaned.astype(np.uint8)), ink, selected_mode


def _square_neighbor_count(mask, radius=1):
    padded = np.pad(mask.astype(np.uint8), radius)
    result = np.zeros(mask.shape, dtype=np.uint16)
    size = radius * 2 + 1
    for y_offset in range(size):
        for x_offset in range(size):
            result += padded[
                y_offset:y_offset + mask.shape[0],
                x_offset:x_offset + mask.shape[1],
            ]
    return result


def _dilate_mask(mask, radius=1):
    return _square_neighbor_count(mask, radius=radius) > 0


def refine_text_ink(ink, min_neighbors=4, support_radius=2):
    """用粗笔画核心保留字符附近墨迹，截断远离字符的一像素地图线。"""
    core = ink & (_square_neighbor_count(ink, radius=1) >= min_neighbors)
    supported = _dilate_mask(core, radius=max(1, support_radius))
    return ink & supported, core


def _row_runs(row):
    columns = np.flatnonzero(row)
    if columns.size == 0:
        return []
    starts = [int(columns[0])]
    ends = []
    for previous, current in zip(columns[:-1], columns[1:]):
        if current > previous + 1:
            ends.append(int(previous))
            starts.append(int(current))
    ends.append(int(columns[-1]))
    return list(zip(starts, ends))


def connected_components(ink, connect_x=0):
    """用逐行游程和并查集寻找八邻域连通区域，不依赖 OpenCV。"""
    dsu = DisjointSet()
    all_runs = []
    previous_runs = []

    for y, row in enumerate(ink):
        current_runs = []
        previous_cursor = 0
        for start, end in _row_runs(row):
            label = dsu.add()
            while previous_cursor < len(previous_runs) and previous_runs[previous_cursor][1] < start - 1 - connect_x:
                previous_cursor += 1
            cursor = previous_cursor
            while cursor < len(previous_runs) and previous_runs[cursor][0] <= end + 1 + connect_x:
                dsu.union(label, previous_runs[cursor][3])
                cursor += 1
            run = (start, end, y, label)
            current_runs.append(run)
            all_runs.append(run)
        previous_runs = current_runs

    components = {}
    for start, end, y, label in all_runs:
        root = dsu.find(label)
        if root not in components:
            components[root] = [start, y, end + 1, y + 1, 0]
        item = components[root]
        item[0] = min(item[0], start)
        item[1] = min(item[1], y)
        item[2] = max(item[2], end + 1)
        item[3] = max(item[3], y + 1)
        item[4] += end - start + 1

    return [
        ImageBox(index, *values[:4], ink_area=values[4])
        for index, values in enumerate(components.values())
    ]


def _axis_gap(a0, a1, b0, b1):
    if a1 < b0:
        return b0 - a1
    if b1 < a0:
        return a0 - b1
    return 0.0


def _overlap_ratio(a0, a1, b0, b1):
    overlap = max(0.0, min(a1, b1) - max(a0, b0))
    return overlap / max(1.0, min(a1 - a0, b1 - b0))


def merge_character_parts(boxes, detached_gap_factor=0.5):
    """合并 i/j 的点、冒号、等号等属于同一字符的分离部件。"""
    if len(boxes) < 2:
        return boxes
    dsu = DisjointSet()
    for _ in boxes:
        dsu.add()

    ordered = sorted(enumerate(boxes), key=lambda pair: pair[1].x0)
    for order_index, (left_index, left) in enumerate(ordered):
        for right_index, right in ordered[order_index + 1:]:
            if right.x0 > left.x1 + max(left.height, right.height):
                break
            x_overlap = _overlap_ratio(left.x0, left.x1, right.x0, right.x1)
            y_gap = _axis_gap(left.y0, left.y1, right.y0, right.y1)
            smaller_area = min(left.ink_area, right.ink_area)
            larger_area = max(left.ink_area, right.ink_area)
            small_part = smaller_area <= 0.32 * max(1, larger_area)
            larger_height = max(left.height, right.height)

            left_bar = left.width >= 2.5 * max(1.0, left.height)
            right_bar = right.width >= 2.5 * max(1.0, right.height)
            paired_bars = left_bar and right_bar and x_overlap >= 0.65
            paired_dots = (
                max(left.width, right.width, left.height, right.height) <= 6
                and x_overlap >= 0.4
            )

            if x_overlap >= 0.3 and (
                (small_part and y_gap <= detached_gap_factor * larger_height)
                or (paired_bars and y_gap <= max(4.0, 2.0 * max(left.height, right.height)))
                or (paired_dots and y_gap <= 8.0)
            ):
                dsu.union(left_index, right_index)

    merged = {}
    for index, box in enumerate(boxes):
        root = dsu.find(index)
        if root not in merged:
            merged[root] = [box.x0, box.y0, box.x1, box.y1, 0]
        item = merged[root]
        item[0] = min(item[0], box.x0)
        item[1] = min(item[1], box.y0)
        item[2] = max(item[2], box.x1)
        item[3] = max(item[3], box.y1)
        item[4] += box.ink_area

    result = [
        ImageBox(index, *values[:4], ink_area=values[4])
        for index, values in enumerate(merged.values())
    ]
    return sorted(result, key=lambda box: (box.y0, box.x0))


def filter_components(boxes, min_area=6, min_width=1, min_height=2, max_area_ratio=0.2, image_area=1):
    result = []
    for box in boxes:
        if box.ink_area < min_area or box.width < min_width or box.height < min_height:
            continue
        if box.width * box.height > max_area_ratio * image_area:
            continue
        result.append(box)
    for index, box in enumerate(result):
        box.index = index
    return result


def filter_diagonal_lines(boxes, ink, eigen_ratio=45.0):
    """移除细长直斜线；横线和竖线留给后面的非字符规则判断。"""
    kept = []
    rejected = []
    for box in boxes:
        x0, y0, x1, y1 = box.bbox
        rows, columns = np.where(ink[y0:y1, x0:x1])
        if len(rows) < 3:
            kept.append(box)
            continue
        points = np.column_stack((columns.astype(np.float64), rows.astype(np.float64)))
        covariance = np.cov(points, rowvar=False)
        values, vectors = np.linalg.eigh(covariance)
        major = float(values[-1])
        minor = max(float(values[0]), 1e-6)
        direction = vectors[:, -1]
        angle = abs(float(np.degrees(np.arctan2(direction[1], direction[0])))) % 180
        diagonal_angle = 12 <= angle <= 78 or 102 <= angle <= 168
        looks_like_line = (
            diagonal_angle
            and major / minor >= eigen_ratio
            and max(box.width, box.height) >= 8
        )
        if looks_like_line:
            rejected.append(box)
        else:
            kept.append(box)
    return kept, rejected


def filter_adaptive_layout_noise(boxes):
    """按重复出现的字符尺度移除彩色底图中的长曲线和孤立控制点。"""
    if len(boxes) < 3:
        return boxes, []

    seed_samples = []
    for box in boxes:
        density = box.ink_area / max(1.0, box.width * box.height)
        aspect = box.width / max(1.0, box.height)
        if (
            box.ink_area >= 60
            and density >= 0.12
            and 0.12 <= aspect <= 1.25
            and box.height >= 8
        ):
            seed_samples.append((box.height, box.ink_area))
    if len(seed_samples) < 3:
        return boxes, []

    # 地质图的虚线边界可能产生大量 9x9 左右的小点。按候选数量取中位数
    # 会把这些点误当成字符尺度，再删除真正的 60-100 px 字符。用墨迹面积
    # 加权后，完整字形的有效像素会主导尺度估计，而不是小点的数量。
    ordered_samples = sorted(seed_samples)
    total_weight = sum(weight for _, weight in ordered_samples)
    cumulative_weight = 0.0
    glyph_height = float(ordered_samples[-1][0])
    for height, weight in ordered_samples:
        cumulative_weight += weight
        if cumulative_weight >= total_weight / 2:
            glyph_height = float(height)
            break
    cores = []
    for box in boxes:
        density = box.ink_area / max(1.0, box.width * box.height)
        if (
            0.35 * glyph_height <= box.height <= 2.0 * glyph_height
            and box.width <= 1.5 * glyph_height
            and density >= 0.12
            and box.ink_area >= max(30.0, 0.04 * glyph_height * glyph_height)
        ):
            cores.append(box)

    if len(cores) < 2:
        return boxes, []

    kept = list(cores)
    core_ids = {id(box) for box in cores}
    for box in boxes:
        if id(box) in core_ids:
            continue
        is_small_part = (
            box.ink_area >= 8
            and box.width <= 0.9 * glyph_height
            and box.height <= 0.9 * glyph_height
        )
        if not is_small_part:
            continue
        for core in cores:
            x_gap = _axis_gap(box.x0, box.x1, core.x0, core.x1)
            y_gap = _axis_gap(box.y0, box.y1, core.y0, core.y1)
            if x_gap <= 0.35 * glyph_height and y_gap <= 0.45 * glyph_height:
                kept.append(box)
                break

    kept_ids = {id(box) for box in kept}
    rejected = [box for box in boxes if id(box) not in kept_ids]
    kept.sort(key=lambda box: (box.y0, box.x0))
    for index, box in enumerate(kept):
        box.index = index
    return kept, rejected


def _dice_template_map(ink, template):
    """返回二值模板在整图每个有效左上角的 Dice 相似度。"""
    image_values = ink.astype(np.float64)
    template_values = template.astype(np.float64)
    image_h, image_w = image_values.shape
    template_h, template_w = template_values.shape
    fft_shape = (image_h + template_h - 1, image_w + template_w - 1)
    correlation = np.fft.irfftn(
        np.fft.rfftn(image_values, fft_shape, axes=(0, 1))
        * np.fft.rfftn(template_values[::-1, ::-1], fft_shape, axes=(0, 1)),
        fft_shape,
        axes=(0, 1),
    )[template_h - 1:image_h, template_w - 1:image_w]
    integral = np.pad(image_values.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    local_ink = (
        integral[template_h:, template_w:]
        - integral[:-template_h, template_w:]
        - integral[template_h:, :-template_w]
        + integral[:-template_h, :-template_w]
    )
    return 2.0 * correlation / (template_values.sum() + local_ink + 1e-9)


def _box_iou(left, right):
    x0 = max(left[0], right[0])
    y0 = max(left[1], right[1])
    x1 = min(left[2], right[2])
    y1 = min(left[3], right[3])
    intersection = max(0, x1 - x0) * max(0, y1 - y0)
    if intersection == 0:
        return 0.0
    left_area = max(1, (left[2] - left[0]) * (left[3] - left[1]))
    right_area = max(1, (right[2] - right[0]) * (right[3] - right[1]))
    return intersection / (left_area + right_area - intersection)


def recover_repeated_glyphs(ink, char_rows, offset_x=0, offset_y=0, threshold=0.9):
    """用同图中至少四次高置信度字形找回被地图线连接而漏检的副本。"""
    occurrences = {}
    for row in char_rows:
        char = row.get("char", "")
        if row.get("accepted") and row.get("confidence", 0.0) >= 0.9 and char.isalnum():
            occurrences.setdefault(char, []).append(row)

    existing_boxes = [
        (row["x0"], row["y0"], row["x1"], row["y1"])
        for row in char_rows
    ]
    recovered = []
    for char, rows in occurrences.items():
        if len(rows) < 4:
            continue
        for row in rows:
            x0 = row["x0"] - offset_x
            y0 = row["y0"] - offset_y
            x1 = row["x1"] - offset_x
            y1 = row["y1"] - offset_y
            template = ink[y0:y1, x0:x1]
            if template.size == 0 or template.sum() < 20:
                continue
            scores = _dice_template_map(ink, template)
            ys, xs = np.where(scores >= threshold)
            ranked = sorted(
                ((float(scores[y, x]), int(x), int(y)) for y, x in zip(ys, xs)),
                reverse=True,
            )
            height, width = template.shape
            for score, local_x, local_y in ranked[:100]:
                candidate = (
                    local_x + offset_x,
                    local_y + offset_y,
                    local_x + offset_x + width,
                    local_y + offset_y + height,
                )
                if any(_box_iou(candidate, box) >= 0.25 for box in existing_boxes):
                    continue
                if any(_box_iou(candidate, item[1]) >= 0.25 for item in recovered):
                    continue
                recovered.append((char, candidate, score))
                existing_boxes.append(candidate)
    return recovered


def _vertical_overlap(box, line):
    line_y0 = min(item.y0 for item in line)
    line_y1 = max(item.y1 for item in line)
    return _overlap_ratio(box.y0, box.y1, line_y0, line_y1)


def cluster_lines(boxes, gap_factor=0.85):
    """图片坐标 y 向下；按中心高度、字符高度和垂直重叠聚行。"""
    lines = []
    for box in sorted(boxes, key=lambda item: (item.center_y, item.center_x)):
        best_line = None
        best_distance = None
        for line in lines:
            line_center = statistics.median(item.center_y for item in line)
            line_height = statistics.median(item.height for item in line)
            distance = abs(box.center_y - line_center)
            compatible = (
                distance <= gap_factor * max(box.height, line_height)
                or _vertical_overlap(box, line) >= 0.35
            )
            if compatible and (best_distance is None or distance < best_distance):
                best_line = line
                best_distance = distance
        if best_line is None:
            lines.append([box])
        else:
            best_line.append(box)

    for line in lines:
        line.sort(key=lambda item: (item.x0, item.center_y))
    lines.sort(key=lambda line: statistics.median(item.center_y for item in line))
    return lines


def split_line_into_strings(line, gap_factor=1.2):
    if not line:
        return []
    ordered = sorted(line, key=lambda item: (item.x0, item.center_x))
    median_height = statistics.median(item.height for item in ordered)
    max_gap = max(2.0, gap_factor * median_height)
    groups = [[ordered[0]]]
    right_edge = ordered[0].x1
    for box in ordered[1:]:
        gap = box.x0 - right_edge
        if gap > max_gap:
            groups.append([box])
            right_edge = box.x1
        else:
            groups[-1].append(box)
            right_edge = max(right_edge, box.x1)
    return groups


def cluster_strings(boxes, line_gap_factor=0.85, string_gap_factor=1.2):
    groups = []
    for line_number, line in enumerate(cluster_lines(boxes, line_gap_factor), start=1):
        for string_number, group in enumerate(split_line_into_strings(line, string_gap_factor), start=1):
            groups.append((line_number, string_number, group))
    return groups


def group_bbox(group):
    return (
        int(min(box.x0 for box in group)),
        int(min(box.y0 for box in group)),
        int(max(box.x1 for box in group)),
        int(max(box.y1 for box in group)),
    )


def should_prefer_latin(predictions, mode):
    if mode == "latin":
        return True
    if mode == "none":
        return False
    raw_chars = [prediction.char for prediction in predictions if prediction is not None]
    latin_letters = sum(char.isascii() and char.isalpha() for char in raw_chars)
    confusable_letters = sum(char in LATIN_CONFUSABLES for char in raw_chars)
    return latin_letters >= 2 or (latin_letters >= 1 and confusable_letters >= 1)


def aggregate_latin_confusables(prediction, prefer_latin):
    """在拉丁上下文中合并 a/а、o/ο/о、B/Β/В 等形近类别概率。"""
    if not prefer_latin:
        return prediction
    totals = {}
    circle_case = None
    if prediction.char in {"ο", "о", "o"}:
        circle_case = "lower"
    elif prediction.char in {"Ο", "О", "O"}:
        circle_case = "upper"
    for char, confidence in prediction.topk or []:
        canonical = LATIN_CONFUSABLES.get(char, char)
        if circle_case == "lower" and canonical == "O":
            canonical = "o"
        elif circle_case == "upper" and canonical == "o":
            canonical = "O"
        totals[canonical] = totals.get(canonical, 0.0) + confidence
    choices = sorted(totals.items(), key=lambda item: item[1], reverse=True)
    if not choices:
        return prediction
    return OCRPrediction(
        char=choices[0][0],
        confidence=choices[0][1],
        box=prediction.box,
        topk=choices,
    )


def correct_sequence_context(predictions, prefer_latin):
    chars = [item["char"] for item in predictions]
    if prefer_latin:
        for index, char in enumerate(chars):
            previous = chars[index - 1] if index else ""
            previous_previous = chars[index - 2] if index >= 2 else ""
            following = chars[index + 1] if index + 1 < len(chars) else ""
            # 大 O 复杂度常写成 O(...), 花体 O 容易被单字符模型认成 ∅/Φ/0。
            if index == 0 and following == "(" and char in {"∅", "Φ", "Ф", "⊙", "0", "o"}:
                predictions[index]["char"] = "O"
                chars[index] = "O"
            # data.sort 中点号后的方法名通常是小写。
            elif (
                char.isascii() and char.isupper()
                and previous == "." and previous_previous.islower() and following.islower()
            ):
                predictions[index]["char"] = char.lower()
                chars[index] = char.lower()

    # 地质标签常写成 δoPt 或 δoβPt。圆形字符和 P 在三种字母表中
    # 外观相同，仅靠单字符图无法消歧，因此在这个局部结构中统一为拉丁 o/P。
    round_chars = {"O", "o", "Ο", "О", "ο", "о", "0"}
    p_chars = {"P", "Ρ", "Р"}
    for index in range(len(predictions) - 2):
        if chars[index] != "δ" or chars[index + 1] not in round_chars:
            continue
        following = chars[index + 2]
        if following in p_chars or following == "β":
            predictions[index + 1]["char"] = "o"
            chars[index + 1] = "o"
            if following in p_chars:
                predictions[index + 2]["char"] = "P"
                chars[index + 2] = "P"
            elif index + 3 < len(chars) and chars[index + 3] in p_chars:
                predictions[index + 3]["char"] = "P"
                chars[index + 3] = "P"

    # 地质图中的 πγδ：低分辨率 γ 可能被切成一至三个窄小部件，
    # CNN 常把它们认成 ^、}、] 或 ⟩。只在紧邻 π...δ 的结构中合并。
    gamma_fragments = {
        "γ", "ψ", "y", "^", "}", "]", ")", "⟩", "↑",
        "_", "I", "l", ",", "'", "’", "‘",
    }
    for index, char in enumerate(chars):
        if char != "π":
            continue
        for delta_index in range(index + 2, min(len(chars), index + 5)):
            if chars[delta_index] != "δ":
                continue
            raw_fragments = [
                predictions[position].get("raw_char", chars[position])
                for position in range(index + 1, delta_index)
            ]
            pi_box = predictions[index]["bbox"]
            delta_box = predictions[delta_index]["bbox"]
            delta_height = max(1, delta_box[3] - delta_box[1])
            close_enough = delta_box[0] - pi_box[2] <= 1.6 * delta_height
            if close_enough and raw_fragments and all(
                fragment in gamma_fragments for fragment in raw_fragments
            ):
                predictions[index + 1]["char"] = "γ"
                fragment_boxes = [
                    predictions[position]["bbox"]
                    for position in range(index + 1, delta_index)
                ]
                predictions[index + 1]["bbox"] = (
                    pi_box[2],
                    min(box[1] for box in fragment_boxes),
                    delta_box[0],
                    max(box[3] for box in fragment_boxes),
                )
                chars[index + 1] = "γ"
                for position in range(index + 2, delta_index):
                    predictions[position]["char"] = ""
                    chars[position] = ""
                break

    if len(predictions) < 2:
        return
    heights = [item["bbox"][3] - item["bbox"][1] for item in predictions]
    median_height = float(statistics.median(heights))
    baseline_bottom = float(statistics.median(item["bbox"][3] for item in predictions))
    for index, item in enumerate(predictions):
        raw_char = item.get("raw_char", item["char"])
        height = heights[index]
        bottom = item["bbox"][3]
        previous = chars[index - 1] if index else ""
        previous_box = predictions[index - 1]["bbox"] if index else None
        near_formula_suffix = previous in {"t", "P", "1", "3", "□", "}"}
        if (
            raw_char in {"l", "I", "Ι", "|", "1"}
            and previous == "3"
            and previous_box is not None
            and bottom < previous_box[3] - 0.15 * max(1, previous_box[3] - previous_box[1])
        ):
            item["char"] = "1"
            chars[index] = "1"
        elif (
            near_formula_suffix
            and raw_char in {"}", "з", "З", "3"}
            and height < 0.9 * median_height
            and bottom > baseline_bottom + 0.12 * median_height
        ):
            item["char"] = "3"
            chars[index] = "3"
        elif (
            near_formula_suffix
            and raw_char in {"l", "I", "Ι", "|", "1"}
            and height < 0.9 * median_height
            and bottom < baseline_bottom - 0.12 * median_height
        ):
            item["char"] = "1"
            chars[index] = "1"


def format_layout_expression(predictions, space_gap_factor=0.25):
    """保留空格和上下标；无 Unicode 下标的 B 写成 _B。"""
    detailed = postprocess_detailed(predictions, y_axis="down")
    characters = [item for item in detailed["characters"] if item["char"]]
    if not characters:
        return ""
    median_height = statistics.median(item["height"] for item in characters)
    parts = []
    for index, item in enumerate(characters):
        char = item["char"]
        if index:
            previous = characters[index - 1]
            gap = item["bbox"][0] - previous["bbox"][2]
            previous_char = previous["char"]
            punctuation_join = (
                char in ")]},.;:"
                or previous_char in "([{"
                or (
                    previous_char == "."
                    and index >= 2
                    and characters[index - 2]["char"].isalpha()
                    and char.isalpha()
                )
            )
            script_join = item["position_type"] != "normal"
            if gap > space_gap_factor * median_height and not punctuation_join and not script_join:
                parts.append(" ")

        if item["position_type"] == "superscript":
            converted = _to_superscript(char)
            parts.append(converted if converted != char else f"^{char}")
        elif item["position_type"] == "subscript":
            converted = _to_subscript(char)
            parts.append(converted if converted != char else f"_{char}")
        else:
            parts.append(char)
    return "".join(parts)


def padded_bbox(box, width, height, padding):
    return (
        max(0, int(box.x0) - padding),
        max(0, int(box.y0) - padding),
        min(width, int(box.x1) + padding),
        min(height, int(box.y1) + padding),
    )


def make_gray_recognition_crop(gray_crop, ink_crop, edge_radius=2):
    """保留二值核心周围的灰度抗锯齿，并把局部底色归一化为白色。"""
    gray = np.asarray(gray_crop.convert("L"), dtype=np.float32)
    if gray.size == 0 or not np.any(ink_crop):
        return gray_crop.convert("L")

    size = max(3, edge_radius * 2 + 1)
    expanded = np.asarray(
        Image.fromarray((ink_crop.astype(np.uint8) * 255)).filter(ImageFilter.MaxFilter(size)),
        dtype=np.uint8,
    ) > 0
    background_values = gray[~expanded]
    if background_values.size:
        background = float(np.median(background_values))
    else:
        border = np.concatenate((gray[0], gray[-1], gray[:, 0], gray[:, -1]))
        background = float(np.median(border))
    foreground_values = gray[ink_crop]
    black = float(np.percentile(foreground_values, 5))
    contrast = max(20.0, background - black)
    normalized = (gray - black) * (255.0 / contrast)
    normalized = np.clip(normalized, 0, 255)
    normalized[~expanded] = 255
    return Image.fromarray(normalized.astype(np.uint8))


def load_debug_font(size=16):
    candidates = [
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default()


def save_detection_overlay(image, groups, group_texts, output_path):
    canvas = image.convert("RGB").copy()
    draw = ImageDraw.Draw(canvas)
    font = load_debug_font(max(12, min(24, canvas.width // 80)))
    colors = ["#e31a1c", "#1f78b4", "#33a02c", "#ff7f00", "#6a3d9a", "#b15928"]
    for group_number, ((_, _, group), text) in enumerate(zip(groups, group_texts), start=1):
        color = colors[(group_number - 1) % len(colors)]
        for box in group:
            draw.rectangle(box.bbox, outline=color, width=1)
        x0, y0, x1, y1 = group_bbox(group)
        draw.rectangle((x0, y0, x1, y1), outline=color, width=2)
        label = f"S{group_number}: {text}" if text else f"S{group_number}"
        try:
            draw.text((x0, max(0, y0 - font.size - 2)), label, fill=color, font=font)
        except UnicodeEncodeError:
            draw.text((x0, max(0, y0 - 14)), f"S{group_number}", fill=color)
    canvas.save(output_path)


def main():
    parser = argparse.ArgumentParser(description="识别普通图片中不同位置的多个字符串。")
    parser.add_argument("image", help="输入 PNG/JPG 等图片")
    parser.add_argument("--out-dir", default=None, help="输出目录，默认 analysis_debug/image_layout_<图片名>")
    parser.add_argument("--region", default=None, help="只处理像素区域 x0,y0,x1,y1，图片 y 轴向下")
    parser.add_argument("--model", default=str(ROOT / "models" / "character_cnn.pt"))
    parser.add_argument("--chars", default=str(ROOT / "chars.json"))
    parser.add_argument("--allowed", default=None, help="可选字符白名单，例如 '0123456789πγδPt'")
    parser.add_argument(
        "--prefer-script", choices=["auto", "latin", "none"], default="auto",
        help="形近字符消歧；auto 在拉丁字符串中合并 a/а、o/ο/о、B/Β/В 等概率",
    )
    parser.add_argument("--normalize", choices=["fit", "stretch"], default="fit")
    parser.add_argument(
        "--recognition-source", choices=["gray", "masked"], default="masked",
        help="CNN 输入来源；gray 保留灰度抗锯齿并归一化局部背景，masked 使用旧的阈值掩膜",
    )
    parser.add_argument("--threshold", type=int, default=None, help="手动二值化阈值 0-255；指定后覆盖自动模式")
    parser.add_argument(
        "--threshold-mode", choices=["auto", "otsu", "adaptive"], default="auto",
        help="二值化方式；auto 遇到大面积彩色背景时自动使用局部自适应阈值",
    )
    parser.add_argument("--local-radius", type=int, default=15, help="局部背景估计半径，默认 15")
    parser.add_argument("--local-contrast", type=int, default=25, help="笔画与局部背景的最小亮度差，默认 25")
    parser.add_argument("--invert", choices=["auto", "yes", "no"], default="auto")
    parser.add_argument("--include-colored", action="store_true", help="也检测彩色笔画；默认优先深色中性文字")
    parser.add_argument("--max-color-spread", type=int, default=45, help="中性颜色最大 RGB 通道差")
    parser.add_argument("--connect-x", type=int, default=0, help="连通域横向容差，默认 0")
    parser.add_argument("--min-area", type=int, default=6, help="最小墨迹像素数")
    parser.add_argument("--min-width", type=int, default=1)
    parser.add_argument("--min-height", type=int, default=2)
    parser.add_argument("--max-area-ratio", type=float, default=0.8, help="单个候选框最大面积占图片比例")
    parser.add_argument(
        "--stroke-core", action="store_true",
        help="用粗笔画核心截断与字符相连的一像素地图线；会额外保存 binary_raw.png",
    )
    parser.add_argument("--stroke-core-neighbors", type=int, default=4)
    parser.add_argument("--stroke-support-radius", type=int, default=2)
    parser.add_argument("--keep-diagonal-lines", action="store_true", help="保留细长斜线字符，例如 / 和 \\")
    parser.add_argument(
        "--keep-layout-noise", action="store_true",
        help="自适应彩色背景模式下不移除长曲线和孤立地图节点",
    )
    parser.add_argument(
        "--map-detection", action="store_true",
        help="复杂地质图模式：先过滤地图噪声再合并字符碎片，减少轮廓链式粘连",
    )
    recovery_group = parser.add_mutually_exclusive_group()
    recovery_group.add_argument(
        "--repeated-recovery", action="store_true",
        help="启用同图重复字形模板找回；实验功能，找回结果可能成为孤立字符组",
    )
    recovery_group.add_argument(
        "--no-repeated-recovery", action="store_false", dest="repeated_recovery",
        help=argparse.SUPPRESS,
    )
    parser.set_defaults(repeated_recovery=False)
    parser.add_argument("--repeated-match", type=float, default=0.9, help="重复字形找回的最小 Dice 相似度")
    parser.add_argument("--padding", type=int, default=2, help="送入 CNN 前在字符框外增加的像素")
    parser.add_argument("--line-gap-factor", type=float, default=0.85)
    parser.add_argument("--string-gap-factor", type=float, default=1.2)
    parser.add_argument("--space-gap-factor", type=float, default=0.25, help="字符串内部插入空格的间距系数")
    parser.add_argument("--min-confidence", type=float, default=0.5)
    parser.add_argument("--certainty-gap", type=float, default=0.2)
    parser.add_argument(
        "--accept-best", action="store_true",
        help="即使置信度低或前两名差距小，也输出 top-1 字符而不是占位符",
    )
    parser.add_argument(
        "--keep-symbol-groups", action="store_true",
        help="保留只含数学符号或标点的字符串组；默认在地图模式中把它们视为噪声",
    )
    parser.add_argument("--skip-char", default="□")
    parser.add_argument("--topk", type=int, default=5)
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    image_path = Path(args.image).expanduser().resolve()
    image = Image.open(image_path).convert("RGB")
    region = parse_region(args.region, image.width, image.height)
    offset_x, offset_y, _, _ = region
    working = image.crop(region)

    output_dir = Path(args.out_dir) if args.out_dir else ROOT / "analysis_debug" / f"image_layout_{image_path.stem}"
    output_dir.mkdir(parents=True, exist_ok=True)
    char_dir = output_dir / "chars"
    string_dir = output_dir / "strings"
    char_dir.mkdir(exist_ok=True)
    string_dir.mkdir(exist_ok=True)

    cleaned, ink, selected_threshold_mode = make_ink_mask(
        working,
        threshold=args.threshold,
        invert=args.invert,
        include_colored=args.include_colored,
        max_color_spread=args.max_color_spread,
        threshold_mode=args.threshold_mode,
        local_radius=args.local_radius,
        local_contrast=args.local_contrast,
    )
    recognition_cleaned = cleaned
    raw_ink = ink
    if args.stroke_core:
        Image.fromarray(np.where(raw_ink, 0, 255).astype(np.uint8)).save(
            output_dir / "binary_raw.png"
        )
        ink, stroke_core = refine_text_ink(
            raw_ink,
            min_neighbors=max(1, args.stroke_core_neighbors),
            support_radius=max(1, args.stroke_support_radius),
        )
        Image.fromarray(np.where(stroke_core, 0, 255).astype(np.uint8)).save(
            output_dir / "stroke_core.png"
        )
        cleaned_array = np.asarray(cleaned, dtype=np.uint8).copy()
        cleaned_array[~ink] = 255
        cleaned = Image.fromarray(cleaned_array)
    cleaned.save(output_dir / "cleaned.png")
    Image.fromarray(np.where(ink, 0, 255).astype(np.uint8)).save(output_dir / "binary.png")

    components = connected_components(ink, connect_x=args.connect_x)
    rejected_diagonal = []
    rejected_layout_noise = []
    if args.map_detection and selected_threshold_mode == "adaptive":
        components = filter_components(
            components,
            min_area=args.min_area,
            min_width=args.min_width,
            min_height=args.min_height,
            max_area_ratio=args.max_area_ratio,
            image_area=working.width * working.height,
        )
        if not args.keep_layout_noise:
            components, rejected_layout_noise = filter_adaptive_layout_noise(components)
        components = merge_character_parts(components, detached_gap_factor=0.2)
        if not args.keep_diagonal_lines:
            components, rejected_diagonal = filter_diagonal_lines(components, ink)
    else:
        components = merge_character_parts(
            components,
            detached_gap_factor=0.2 if selected_threshold_mode == "adaptive" else 0.5,
        )
        components = filter_components(
            components,
            min_area=args.min_area,
            min_width=args.min_width,
            min_height=args.min_height,
            max_area_ratio=args.max_area_ratio,
            image_area=working.width * working.height,
        )
        if not args.keep_diagonal_lines:
            components, rejected_diagonal = filter_diagonal_lines(components, ink)
        if selected_threshold_mode == "adaptive" and not args.keep_layout_noise:
            components, rejected_layout_noise = filter_adaptive_layout_noise(components)
    for box in components:
        box.x0 += offset_x
        box.x1 += offset_x
        box.y0 += offset_y
        box.y1 += offset_y
        box.center_x += offset_x
        box.center_y += offset_y

    groups = cluster_strings(components, args.line_gap_factor, args.string_gap_factor)
    model, class_names, class_to_char = load_model(Path(args.model))
    allowed_chars = set(args.allowed) if args.allowed is not None else load_charset(Path(args.chars))

    cleaned_full = Image.new("L", image.size, 255)
    cleaned_full.paste(recognition_cleaned, (offset_x, offset_y))
    gray_full = Image.new("L", image.size, 255)
    gray_full.paste(preprocess(working), (offset_x, offset_y))
    ink_full = np.zeros((image.height, image.width), dtype=bool)
    ink_full[offset_y:offset_y + working.height, offset_x:offset_x + working.width] = ink
    string_rows = []
    char_rows = []
    group_texts = []

    for group_number, (line_number, string_number, group) in enumerate(groups, start=1):
        predictions = []
        accepted_confidences = []
        candidates = []
        for box in sorted(group, key=lambda item: (item.x0, item.center_y)):
            crop_box = padded_bbox(box, image.width, image.height, args.padding)
            if args.recognition_source == "gray":
                crop_ink = ink_full[crop_box[1]:crop_box[3], crop_box[0]:crop_box[2]]
                crop = make_gray_recognition_crop(gray_full.crop(crop_box), crop_ink)
            else:
                crop = cleaned_full.crop(crop_box)
            crop_name = f"group_{group_number:03d}_char_{box.index:04d}.png"
            crop.save(char_dir / crop_name)
            is_non_text, patch_reason = classify_text_patch(crop)
            if is_non_text:
                candidates.append((box, crop_name, None, patch_reason))
                continue
            prediction = predict_image(
                crop,
                model,
                class_names,
                class_to_char,
                allowed_chars=allowed_chars,
                normalize_mode=args.normalize,
                topk=args.topk,
            )
            candidates.append((box, crop_name, prediction, ""))

        prefer_latin = should_prefer_latin(
            [item[2] for item in candidates], args.prefer_script
        )
        group_row_start = len(char_rows)
        for box, crop_name, raw_prediction, patch_reason in candidates:
            if raw_prediction is None:
                predictions.append({"char": args.skip_char, "bbox": box.bbox, "confidence": 0.0})
                char_rows.append({
                    "group": group_number, "line": line_number, "string": string_number,
                    "file": crop_name, "accepted": 0, "reason": patch_reason,
                    "char": args.skip_char, "raw_char": "", "confidence": 0.0,
                    "raw_confidence": 0.0, "top2_confidence": 0.0, "confidence_gap": 0.0,
                    "topk": "", "raw_topk": "", "latin_context": int(prefer_latin),
                    "x0": int(box.x0), "y0": int(box.y0),
                    "x1": int(box.x1), "y1": int(box.y1), "ink_area": box.ink_area,
                })
                continue

            prediction = aggregate_latin_confusables(raw_prediction, prefer_latin)
            accepted, reason = accept_prediction(
                prediction, args.min_confidence, args.certainty_gap
            )
            if args.accept_best and not accepted:
                accepted = True
                reason = f"{reason}_kept" if reason else "top1_kept"
            char = prediction.char if accepted else args.skip_char
            if accepted:
                accepted_confidences.append(prediction.confidence)
            predictions.append({
                "char": char,
                "raw_char": raw_prediction.char,
                "bbox": box.bbox,
                "confidence": prediction.confidence,
            })
            topk = prediction.topk or []
            top2_confidence = topk[1][1] if len(topk) >= 2 else 0.0
            char_rows.append({
                "group": group_number,
                "line": line_number,
                "string": string_number,
                "file": crop_name,
                "accepted": int(accepted),
                "reason": reason,
                "char": char,
                "raw_char": raw_prediction.char,
                "confidence": prediction.confidence,
                "raw_confidence": raw_prediction.confidence,
                "top2_confidence": top2_confidence,
                "confidence_gap": prediction.confidence - top2_confidence,
                "topk": " ".join(f"{c}:{v:.3f}" for c, v in topk),
                "raw_topk": " ".join(f"{c}:{v:.3f}" for c, v in (raw_prediction.topk or [])),
                "latin_context": int(prefer_latin),
                "x0": int(box.x0), "y0": int(box.y0),
                "x1": int(box.x1), "y1": int(box.y1),
                "ink_area": box.ink_area,
            })

        correct_sequence_context(predictions, prefer_latin)
        for local_index, prediction in enumerate(predictions):
            row = char_rows[group_row_start + local_index]
            if prediction["char"] != row["char"]:
                row["accepted"] = 1
                row["reason"] = "context_correction"
            row["char"] = prediction["char"]
        text = format_layout_expression(predictions, args.space_gap_factor)
        group_texts.append(text)
        x0, y0, x1, y1 = group_bbox(group)
        image.crop((x0, y0, x1, y1)).save(string_dir / f"string_{group_number:03d}.png")
        string_rows.append({
            "group": group_number,
            "line": line_number,
            "string": string_number,
            "x0": x0, "y0": y0, "x1": x1, "y1": y1,
            "items": len(group),
            "accepted": len(accepted_confidences),
            "mean_confidence": (
                sum(accepted_confidences) / len(accepted_confidences)
                if accepted_confidences else 0.0
            ),
            "text": text,
        })

    dropped_symbol_groups = set()
    if (
        selected_threshold_mode == "adaptive"
        and not args.keep_layout_noise
        and not args.keep_symbol_groups
    ):
        for row in string_rows:
            if not any(char.isalnum() for char in row["text"] if char != args.skip_char):
                dropped_symbol_groups.add(row["group"])
        if dropped_symbol_groups:
            kept_indexes = [
                index for index, row in enumerate(string_rows)
                if row["group"] not in dropped_symbol_groups
            ]
            groups = [groups[index] for index in kept_indexes]
            group_texts = [group_texts[index] for index in kept_indexes]
            string_rows = [string_rows[index] for index in kept_indexes]
            char_rows = [
                row for row in char_rows if row["group"] not in dropped_symbol_groups
            ]

    # 若同一张地图中已有完整的重复标签，可补全缺失的数字下标文本。
    known_texts = {row["text"] for row in string_rows}
    for row in string_rows:
        for suffix in "₀₁₂₃₄₅₆₇₈₉":
            if row["text"] + suffix in known_texts:
                row["text"] += suffix
                group_texts[string_rows.index(row)] = row["text"]
                break

    recovered_glyphs = []
    if selected_threshold_mode == "adaptive" and args.repeated_recovery:
        recovered_glyphs = recover_repeated_glyphs(
            ink,
            char_rows,
            offset_x=offset_x,
            offset_y=offset_y,
            threshold=args.repeated_match,
        )
        for char, bbox, score in recovered_glyphs:
            x0, y0, x1, y1 = bbox
            group_number = max((row["group"] for row in string_rows), default=0) + 1
            recovered_box = ImageBox(group_number, x0, y0, x1, y1, ink_area=0)
            groups.append((group_number, 1, [recovered_box]))
            group_texts.append(char)
            crop_name = f"recovered_group_{group_number:03d}.png"
            image.crop(bbox).save(char_dir / crop_name)
            string_rows.append({
                "group": group_number, "line": group_number, "string": 1,
                "x0": x0, "y0": y0, "x1": x1, "y1": y1,
                "items": 1, "accepted": 1, "mean_confidence": score, "text": char,
            })
            char_rows.append({
                "group": group_number, "line": group_number, "string": 1,
                "file": crop_name, "accepted": 1, "reason": "template_recovery",
                "char": char, "raw_char": char, "confidence": score,
                "raw_confidence": score, "top2_confidence": 0.0,
                "confidence_gap": score, "topk": f"{char}:{score:.3f}",
                "raw_topk": "", "latin_context": 0,
                "x0": x0, "y0": y0, "x1": x1, "y1": y1, "ink_area": 0,
            })

    group_number_map = {
        row["group"]: new_number
        for new_number, row in enumerate(string_rows, start=1)
    }
    groups = [
        (group_number_map[row["group"]], line, string, group)
        for (line, string, group), row in zip(groups, string_rows)
    ]
    groups = [(number, string, group) for number, _, string, group in groups]
    for new_number, row in enumerate(string_rows, start=1):
        row["group"] = new_number
        row["line"] = new_number
    for row in char_rows:
        row["group"] = group_number_map[row["group"]]
        row["line"] = row["group"]

    save_detection_overlay(image, groups, group_texts, output_dir / "overlay.png")
    (output_dir / "result.txt").write_text(
        "\n".join(
            f"位置({row['x0']},{row['y0']},{row['x1']},{row['y1']}): {row['text']}"
            for row in string_rows
        ) + ("\n" if string_rows else ""),
        encoding="utf-8",
    )
    (output_dir / "result.json").write_text(
        json.dumps(string_rows, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    if string_rows:
        with (output_dir / "strings.csv").open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(string_rows[0].keys()))
            writer.writeheader()
            writer.writerows(string_rows)
    if char_rows:
        with (output_dir / "characters.csv").open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(char_rows[0].keys()))
            writer.writeheader()
            writer.writerows(char_rows)

    print(
        f"检测到候选字符: {len(components)}，字符串组: {len(groups)}，"
        f"移除细长斜线: {len(rejected_diagonal)}，"
        f"移除布局噪声: {len(rejected_layout_noise)}，"
        f"移除纯符号假组: {len(dropped_symbol_groups)}，"
        f"找回重复字形: {len(recovered_glyphs)}，二值化: {selected_threshold_mode}"
    )
    for row in string_rows:
        print(
            f"[字符串{row['group']}] "
            f"位置=({row['x0']},{row['y0']},{row['x1']},{row['y1']})  {row['text']}"
        )
    print(f"调试结果: {output_dir.resolve()}")
    if args.verbose:
        for row in char_rows:
            print(
                f"  S{row['group']} {row['file']} char={row['char']!r} "
                f"raw={row['raw_char']!r} conf={row['confidence']:.4f} "
                f"gap={row['confidence_gap']:.4f} reason={row['reason']}"
            )


if __name__ == "__main__":
    main()
