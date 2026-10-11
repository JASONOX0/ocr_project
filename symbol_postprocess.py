"""
符号后处理模块 (Symbol Post-Processing Module)
==============================================
基于单字符OCR识别结果的空间位置关系，自动判断上下标并合并输出数学表达式。

设计思路：
  1. 接收 OCRPrediction 列表（含 char + bbox）
  2. 按 x 坐标排序（从左到右阅读顺序）
  3. 建立"基准线"（baseline）：取高度最大的正常字符的 center_y 和 height
  4. 对每个字符判断：
     - 高度明显更小 + center_y 明显更高 → 上标 (superscript)
     - 高度明显更小 + center_y 明显更低 → 下标 (subscript)
     - 其他 → 正常字符 (normal)
  5. 根据分类将普通字符转换为对应的 Unicode 上标/下标形式，合并输出

使用示例:
    >>> from symbol_postprocess import postprocess
    >>> preds = [
    ...     {"char": "x", "bbox": (10, 20, 30, 50)},
    ...     {"char": "2", "bbox": (35, 5, 50, 25)},
    ... ]
    >>> postprocess(preds)
    'x²'

    >>> preds = [
    ...     {"char": "H", "bbox": (10, 20, 30, 50)},
    ...     {"char": "2", "bbox": (35, 35, 50, 55)},
    ...     {"char": "O", "bbox": (55, 20, 75, 50)},
    ... ]
    >>> postprocess(preds)
    'H₂O'
"""

import statistics
from typing import Any, Dict, List, Tuple, Union

# ============================================================
# Unicode 上标/下标映射表
# ============================================================

# 上标映射：普通字符 -> 上标 Unicode
SUPERSCRIPT_MAP: Dict[str, str] = {
    # 数字
    "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴",
    "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹",
    # 小写字母
    "a": "ᵃ", "b": "ᵇ", "c": "ᶜ", "d": "ᵈ", "e": "ᵉ",
    "f": "ᶠ", "g": "ᵍ", "h": "ʰ", "i": "ⁱ", "j": "ʲ",
    "k": "ᵏ", "l": "ˡ", "m": "ᵐ", "n": "ⁿ", "o": "ᵒ",
    "p": "ᵖ", "r": "ʳ", "s": "ˢ", "t": "ᵗ", "u": "ᵘ",
    "v": "ᵛ", "w": "ʷ", "x": "ˣ", "y": "ʸ", "z": "ᶻ",
    # 大写字母（部分，Unicode 支持有限）
    "A": "ᴬ", "B": "ᴮ", "D": "ᴰ", "E": "ᴱ",
    "G": "ᴳ", "H": "ᴴ", "I": "ᴵ", "J": "ᴶ", "K": "ᴷ",
    "L": "ᴸ", "M": "ᴹ", "N": "ᴺ", "O": "ᴼ", "P": "ᴾ",
    "R": "ᴿ", "T": "ᵀ", "U": "ᵁ", "V": "ⱽ", "W": "ᵂ",
    # 运算符
    "+": "⁺", "-": "⁻", "=": "⁼",
    # 括号
    "(": "⁽", ")": "⁾",
}

# 下标映射：普通字符 -> 下标 Unicode
SUBSCRIPT_MAP: Dict[str, str] = {
    # 数字
    "0": "₀", "1": "₁", "2": "₂", "3": "₃", "4": "₄",
    "5": "₅", "6": "₆", "7": "₇", "8": "₈", "9": "₉",
    # 小写字母（部分）
    "a": "ₐ", "e": "ₑ", "h": "ₕ", "i": "ᵢ", "j": "ⱼ",
    "k": "ₖ", "l": "ₗ", "m": "ₘ", "n": "ₙ", "o": "ₒ",
    "p": "ₚ", "r": "ᵣ", "s": "ₛ", "t": "ₜ", "u": "ᵤ",
    "v": "ᵥ", "x": "ₓ",
    # 运算符
    "+": "₊", "-": "₋", "=": "₌",
    # 括号
    "(": "₍", ")": "₎",
}

# 反向映射：上标/下标 Unicode -> 普通字符
REVERSE_SUPERSCRIPT: Dict[str, str] = {v: k for k, v in SUPERSCRIPT_MAP.items()}
REVERSE_SUBSCRIPT: Dict[str, str] = {v: k for k, v in SUBSCRIPT_MAP.items()}

# 已是上标/下标 Unicode 的字符集合（用于快速判断）
SUPERSCRIPT_UNICODE_SET = frozenset(SUPERSCRIPT_MAP.values())
SUBSCRIPT_UNICODE_SET = frozenset(SUBSCRIPT_MAP.values())


# ============================================================
# 数据结构
# ============================================================

class CharInfo:
    """单个字符的空间信息"""

    __slots__ = ("char", "bbox", "center_x", "center_y",
                 "width", "height", "position_type", "confidence")

    def __init__(
        self,
        char: str,
        bbox: Tuple[float, float, float, float],
        confidence: float = 1.0,
    ):
        self.char = char
        self.bbox = bbox
        x1, y1, x2, y2 = bbox
        self.center_x = (x1 + x2) / 2.0
        self.center_y = (y1 + y2) / 2.0
        self.width = float(x2 - x1)
        self.height = float(y2 - y1)
        self.position_type: str = "normal"  # "normal" | "superscript" | "subscript"
        self.confidence = confidence

    def to_dict(self) -> Dict[str, Any]:
        return {
            "char": self.char,
            "bbox": list(self.bbox),
            "center_x": round(self.center_x, 2),
            "center_y": round(self.center_y, 2),
            "width": round(self.width, 2),
            "height": round(self.height, 2),
            "position_type": self.position_type,
            "confidence": self.confidence,
        }


# ============================================================
# 内部工具函数
# ============================================================

def _extract_predictions(predictions: List[Any]) -> List[CharInfo]:
    """
    将各种输入格式统一转换为 CharInfo 列表。

    支持的输入格式：
      - OCRPrediction 对象（有 .char / .box 属性）
      - dict（有 "char" / "bbox" 键）
    """
    result: List[CharInfo] = []
    for pred in predictions:
        if isinstance(pred, dict):
            char = pred.get("char", "")
            bbox_raw = pred.get("bbox", (0, 0, 0, 0))
            bbox = tuple(float(v) for v in bbox_raw)
            conf = float(pred.get("confidence", 1.0))
        elif hasattr(pred, "char") and hasattr(pred, "box"):
            char = str(pred.char)
            bbox = tuple(float(v) for v in pred.box) if pred.box else (0, 0, 0, 0)
            conf = float(getattr(pred, "confidence", 1.0))
        else:
            continue
        if char:  # 跳过空字符
            result.append(CharInfo(char=char, bbox=bbox, confidence=conf))
    return result


def _establish_baseline(chars: List[CharInfo]) -> Tuple[float, float]:
    """
    确定基准线的 center_y 和基准字符高度。

    策略：
      1. 取所有字符中最大的高度作为参考
      2. 筛选出高度 >= 70% 最大高度的字符作为"正常大小"字符
      3. 取这些正常字符的 center_y 中位数作为基准线
      4. 取这些正常字符的高度中位数作为基准高度

    如果无法确定（如只有一个字符），则使用全体字符的中位数。
    """
    if not chars:
        return 0.0, 10.0

    heights = [c.height for c in chars]
    max_height = max(heights)

    # 正常字符：高度 >= 80% 最大高度
    normal_chars = [c for c in chars if c.height >= 0.8 * max_height]

    if normal_chars:
        baseline_center_y = float(statistics.median(
            [c.center_y for c in normal_chars]
        ))
        baseline_height = float(statistics.median(
            [c.height for c in normal_chars]
        ))
    else:
        # 回退：使用全部字符的中位数
        baseline_center_y = float(statistics.median(
            [c.center_y for c in chars]
        ))
        baseline_height = float(statistics.median(heights))

    # 防止除零
    if baseline_height <= 0:
        baseline_height = 10.0

    return baseline_center_y, baseline_height


def _classify_positions(chars: List[CharInfo], y_axis: str = "down") -> None:
    """
    分析每个字符的空间位置，设置 position_type 属性。

    判断规则：
      - 高度比 < 0.75 且 center_y 明显高于基准线 → superscript
      - 高度比 < 0.75 且 center_y 明显低于基准线 → subscript
      - 否则 → normal

    阈值说明：
      - 高度比 0.75：上下标字符通常比正常字符小 25% 以上
      - 垂直偏移 0.15 * baseline_height：需要偏离基准线一定像素才算上下标
    """
    if len(chars) <= 1:
        for c in chars:
            c.position_type = "normal"
        return

    if y_axis not in {"down", "up"}:
        raise ValueError("y_axis must be 'down' or 'up'")

    baseline_h = max(c.height for c in chars)
    # 用正常高度字符的底边建立基线。小号上下标不参与基线计算，
    # 同时以底边而非中心点比较，避免把较矮的小写字母误判成下标。
    baseline_chars = [c for c in chars if c.height >= 0.75 * baseline_h]
    # 某些公式中只有一个异常高的字符（例如带长下伸笔画的 β）。
    # 此时扩大参考集合，避免单个字符独自决定整行基线。
    if len(baseline_chars) == 1 and len(chars) >= 3:
        baseline_chars = [c for c in chars if c.height >= 0.5 * baseline_h]
    if not baseline_chars:
        baseline_chars = chars
    if y_axis == "down":
        baseline_edge = float(statistics.median(c.bbox[3] for c in baseline_chars))
        baseline_top = float(statistics.median(c.bbox[1] for c in baseline_chars))
    else:
        baseline_edge = float(statistics.median(-c.bbox[1] for c in baseline_chars))
        baseline_top = float(statistics.median(-c.bbox[3] for c in baseline_chars))

    script_exempt = frozenset("=+-−–—×÷·⋅•.,:;()[]{}<>□?")

    for c in chars:
        if c.char in script_exempt:
            c.position_type = "normal"
            continue
        bottom_edge = c.bbox[3] if y_axis == "down" else -c.bbox[1]
        top_edge = c.bbox[1] if y_axis == "down" else -c.bbox[3]
        dy = bottom_edge - baseline_edge  # 正值 = 底边低于基线
        top_shift = top_edge - baseline_top
        hr = c.height / baseline_h      # 高度比

        if (
            hr < 0.75
            and dy < -0.15 * baseline_h
            and top_shift < -0.10 * baseline_h
        ):
            c.position_type = "superscript"
        elif (
            hr < 0.75
            and dy > 0.15 * baseline_h
            and top_shift > 0.10 * baseline_h
        ):
            c.position_type = "subscript"
        else:
            c.position_type = "normal"


def _to_superscript(char: str) -> str:
    """
    将普通字符转换为上标 Unicode 形式。
    如果字符已经是上标 Unicode，保持不变。
    """
    if char in SUPERSCRIPT_UNICODE_SET:
        return char
    # 如果当前是下标 Unicode，先转回普通字符
    if char in SUBSCRIPT_UNICODE_SET:
        char = REVERSE_SUBSCRIPT[char]
    return SUPERSCRIPT_MAP.get(char, char)


def _to_subscript(char: str) -> str:
    """
    将普通字符转换为下标 Unicode 形式。
    如果字符已经是下标 Unicode，保持不变。
    """
    if char in SUBSCRIPT_UNICODE_SET:
        return char
    # 如果当前是上标 Unicode，先转回普通字符
    if char in SUPERSCRIPT_UNICODE_SET:
        char = REVERSE_SUPERSCRIPT[char]
    return SUBSCRIPT_MAP.get(char, char)


def _merge_characters(chars: List[CharInfo]) -> str:
    """根据 position_type 将字符列表合并为表达式字符串"""
    parts: List[str] = []
    for c in chars:
        if c.position_type == "superscript":
            parts.append(_to_superscript(c.char))
        elif c.position_type == "subscript":
            parts.append(_to_subscript(c.char))
        else:
            parts.append(c.char)
    return "".join(parts)


def _sort_reading_order(chars: List[CharInfo]) -> None:
    """按阅读顺序排序；同一 x 位置的下标排在上标之前。"""
    chars.sort(key=lambda c: c.center_x)
    if len(chars) < 2:
        return

    clusters: List[List[CharInfo]] = []
    current = [chars[0]]
    current_right = chars[0].bbox[2]
    for char in chars[1:]:
        if char.bbox[0] <= current_right:
            current.append(char)
            current_right = max(current_right, char.bbox[2])
        else:
            clusters.append(current)
            current = [char]
            current_right = char.bbox[2]
    clusters.append(current)

    priority = {"normal": 0, "subscript": 1, "superscript": 2}
    ordered: List[CharInfo] = []
    for cluster in clusters:
        cluster.sort(key=lambda c: c.center_x)
        start = 0
        while start < len(cluster):
            if cluster[start].position_type == "normal":
                start += 1
                continue
            end = start + 1
            while end < len(cluster) and cluster[end].position_type != "normal":
                end += 1
            cluster[start:end] = sorted(
                cluster[start:end],
                key=lambda c: (priority[c.position_type], c.center_x),
            )
            start = end
        ordered.extend(cluster)
    chars[:] = ordered


# ============================================================
# 公开 API
# ============================================================

def postprocess(predictions: List[Any], y_axis: str = "down") -> str:
    """
    主入口：输入 OCR 预测结果列表，输出合并后的表达式字符串。

    Args:
        predictions:
            OCRPrediction 对象列表，或 dict 列表。
            每个元素需包含:
              - char: 识别的字符
              - bbox (dict) 或 box (OCRPrediction): (x1, y1, x2, y2)
              - confidence (可选): 置信度

    Returns:
        合并后的表达式字符串。

    Example:
        >>> preds = [
        ...     {"char": "x", "bbox": (10, 20, 30, 50)},
        ...     {"char": "2", "bbox": (35, 5, 50, 25)},
        ... ]
        >>> postprocess(preds)
        'x²'

        >>> preds = [
        ...     {"char": "H", "bbox": (10, 20, 30, 50)},
        ...     {"char": "2", "bbox": (35, 35, 50, 55)},
        ...     {"char": "O", "bbox": (55, 20, 75, 50)},
        ... ]
        >>> postprocess(preds)
        'H₂O'

        >>> preds = [
        ...     {"char": "a", "bbox": (10, 20, 30, 50)},
        ...     {"char": "1", "bbox": (35, 35, 50, 55)},
        ...     {"char": "2", "bbox": (55, 5, 70, 25)},
        ... ]
        >>> postprocess(preds)
        'a₁²'
    """
    if not predictions:
        return ""

    chars = _extract_predictions(predictions)
    if not chars:
        return ""

    # 分析位置关系
    _classify_positions(chars, y_axis=y_axis)
    _sort_reading_order(chars)

    # 合并输出
    return _merge_characters(chars)


def postprocess_detailed(predictions: List[Any], y_axis: str = "down") -> Dict[str, Any]:
    """
    详细版后处理，返回结构化结果，包含每个字符的空间信息和位置分类。

    Returns:
        {
            "expression": "x²",          # 合并后的表达式
            "characters": [              # 每个字符的详细信息
                {
                    "char": "x",
                    "bbox": [10, 20, 30, 50],
                    "center_x": 20.0,
                    "center_y": 35.0,
                    "width": 20.0,
                    "height": 30.0,
                    "position_type": "normal",
                    "confidence": 0.95,
                },
                ...
            ]
        }
    """
    if not predictions:
        return {"expression": "", "characters": []}

    chars = _extract_predictions(predictions)
    if not chars:
        return {"expression": "", "characters": []}

    _classify_positions(chars, y_axis=y_axis)
    _sort_reading_order(chars)

    expression = _merge_characters(chars)

    return {
        "expression": expression,
        "characters": [c.to_dict() for c in chars],
    }
