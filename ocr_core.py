import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

import numpy as np
import torch
from PIL import Image, ImageFilter
from torch import nn


ROOT = Path(__file__).resolve().parent


class SmallOCRCNN(nn.Module):
    """项目统一使用的 64×64 灰度单字符分类网络。"""

    def __init__(self, num_classes: int):
        super().__init__()
        self.features = nn.Sequential(
            nn.Conv2d(1, 32, kernel_size=3, padding=1),
            nn.BatchNorm2d(32),
            nn.ReLU(),
            nn.Conv2d(32, 32, kernel_size=3, padding=1),
            nn.BatchNorm2d(32),
            nn.ReLU(),
            nn.MaxPool2d(2),
            nn.Conv2d(32, 64, kernel_size=3, padding=1),
            nn.BatchNorm2d(64),
            nn.ReLU(),
            nn.Conv2d(64, 64, kernel_size=3, padding=1),
            nn.BatchNorm2d(64),
            nn.ReLU(),
            nn.MaxPool2d(2),
            nn.Conv2d(64, 128, kernel_size=3, padding=1),
            nn.BatchNorm2d(128),
            nn.ReLU(),
            nn.Conv2d(128, 128, kernel_size=3, padding=1),
            nn.BatchNorm2d(128),
            nn.ReLU(),
            nn.MaxPool2d(2),
        )
        self.classifier = nn.Sequential(
            nn.Flatten(),
            nn.Linear(128 * 8 * 8, 512),
            nn.ReLU(),
            nn.Dropout(0.2),
            nn.Linear(512, num_classes),
        )

    def forward(self, x):
        return self.classifier(self.features(x))


@dataclass
class OCRPrediction:
    char: str
    confidence: float
    box: Optional[Tuple[int, int, int, int]] = None
    topk: Optional[List[Tuple[str, float]]] = None
    skipped: bool = False
    skip_reason: str = ""


def load_charset(path: Path = ROOT / "chars.json") -> set:
    data = json.loads(path.read_text(encoding="utf-8"))
    return set(data["chars"])


def load_model(model_path: Path = ROOT / "models" / "character_cnn.pt"):
    checkpoint = torch.load(model_path, map_location="cpu", weights_only=False)
    class_names = checkpoint["class_names"]
    class_to_char = checkpoint["class_to_char"]
    model = SmallOCRCNN(num_classes=len(class_names))
    model.load_state_dict(checkpoint["model_state"])
    model.eval()
    return model, class_names, class_to_char


def preprocess(image: Image.Image) -> Image.Image:
    image = image.convert("L")
    arr = np.asarray(image, dtype=np.float32)

    if not _is_rendered_text(arr):
        image = image.filter(ImageFilter.GaussianBlur(radius=0.5))
        arr = np.asarray(image, dtype=np.float32)

    lo, hi = np.percentile(arr, 2), np.percentile(arr, 98)
    if hi - lo > 10:
        arr = np.clip((arr - lo) / (hi - lo) * 255, 0, 255)
        image = Image.fromarray(arr.astype(np.uint8))
    return image


def _is_rendered_text(arr: np.ndarray) -> bool:
    hist, _ = np.histogram(arr.ravel(), bins=256, range=(0, 256))
    return (hist > arr.size * 0.005).sum() <= 20


def binarize(image: Image.Image) -> np.ndarray:
    arr = np.asarray(image, dtype=np.float32)
    hist, _ = np.histogram(arr.ravel(), bins=256, range=(0, 256))
    hist = hist.astype(np.float64)
    total = hist.sum()
    if total == 0:
        return np.zeros(arr.shape, dtype=bool)

    sum_all = (np.arange(256) * hist).sum()
    w_bg, s_bg, best_v, best_t = 0.0, 0.0, 0.0, 128.0
    for t in range(256):
        w_bg += hist[t]
        if w_bg == 0 or w_bg == total:
            continue
        w_fg = total - w_bg
        s_bg += t * hist[t]
        m_bg = s_bg / w_bg
        m_fg = (sum_all - s_bg) / w_fg
        v = w_bg * w_fg * (m_bg - m_fg) ** 2
        if v > best_v:
            best_v, best_t = v, t
    return arr < best_t


def segment_characters(
    ink: np.ndarray,
    min_width: int = 2,
    min_height: int = 4,
    min_ink: int = 8,
    pad: int = 1,
    tight: bool = True,
) -> List[Tuple[int, int, int, int]]:
    h, w = ink.shape
    cols = np.where(ink.any(axis=0))[0]
    if len(cols) == 0:
        return []

    runs = []
    start = prev = int(cols[0])
    for col in cols[1:]:
        col = int(col)
        if col > prev + 1:
            runs.append((start, prev))
            start = col
        prev = col
    runs.append((start, prev))

    boxes = []
    for left, right in runs:
        block = ink[:, left:right + 1]
        rows = np.where(block.any(axis=1))[0]
        if len(rows) == 0:
            continue
        top, bottom = int(rows[0]), int(rows[-1])
        width = right - left + 1
        height = bottom - top + 1
        ink_pixels = int(block.sum())
        if width < min_width or height < min_height or ink_pixels < min_ink:
            continue
        boxes.append((
            max(0, left - pad),
            max(0, top - pad),
            min(w, right + pad + 1),
            min(h, bottom + pad + 1),
        ))

    return _merge_related_boxes(boxes, tight=tight)


def _merge_related_boxes(boxes: Sequence[Tuple[int, int, int, int]], tight: bool = True):
    if not boxes:
        return []
    boxes = sorted(boxes, key=lambda box: box[0])
    widths = [box[2] - box[0] for box in boxes]
    median_width = float(np.median(widths)) if widths else 10.0

    if tight:
        # TIGHT MODE: Only merge boxes that actually overlap or are extremely close.
        # Use a very small gap threshold and require ink-connected evidence.
        gap_factor = 0.05
        narrow_factor = 0.15
    else:
        # Legacy loose mode
        gap_factor = 0.35
        narrow_factor = 0.35

    merged = [boxes[0]]
    for box in boxes[1:]:
        prev = merged[-1]
        gap = box[0] - prev[2]
        prev_width = prev[2] - prev[0]
        box_width = box[2] - box[0]
        prev_height = prev[3] - prev[1]
        box_height = box[3] - box[1]

        # Only merge if gap is very small (touch-like) AND at least one box is narrow/short
        narrow = min(prev_width, box_width) <= max(2, median_width * narrow_factor)
        short = min(prev_height, box_height) <= max(2, median_width * narrow_factor)

        if tight:
            # In tight mode: only merge when gap is negative (overlap) or <= 1 pixel,
            # AND one of them looks like a broken piece (very narrow or short).
            # This avoids merging two distinct characters that just happen to be close.
            should_merge = (narrow or short) and gap <= max(1, int(median_width * gap_factor))
        else:
            should_merge = (narrow or short) and gap <= max(3, median_width * gap_factor)

        if should_merge:
            merged[-1] = (
                min(prev[0], box[0]),
                min(prev[1], box[1]),
                max(prev[2], box[2]),
                max(prev[3], box[3]),
            )
        else:
            merged.append(box)
    return merged


def prepare_character_pil(image: Image.Image, mode: str = "fit", size: int = 64) -> Image.Image:
    image = image.convert("L")
    if mode == "stretch":
        normalized = image.resize((size, size), Image.Resampling.LANCZOS)
    else:
        arr = np.asarray(image)
        ink = arr < 220
        rows, cols = np.where(ink)
        if len(rows) and len(cols):
            image = image.crop((int(cols.min()), int(rows.min()), int(cols.max()) + 1, int(rows.max()) + 1))
        normalized = Image.new("L", (size, size), color=255)
        image.thumbnail((size - 10, size - 10), Image.Resampling.LANCZOS)
        x = (size - image.width) // 2
        y = (size - image.height) // 2
        normalized.paste(image, (x, y))
    return normalized

def prepare_character_image(image: Image.Image, mode: str = "fit") -> torch.Tensor:
    normalized = prepare_character_pil(image, mode=mode)
    arr = np.asarray(normalized, dtype=np.float32) / 255.0
    return 1.0 - torch.from_numpy(arr).unsqueeze(0)


def predict_tensors(
    model,
    tensors: Sequence[torch.Tensor],
    class_names: Sequence[str],
    class_to_char: dict,
    allowed_chars: Optional[set] = None,
    boxes: Optional[Sequence[Tuple[int, int, int, int]]] = None,
    topk: int = 5,
) -> List[OCRPrediction]:
    if not tensors:
        return []

    batch = torch.stack(list(tensors))
    with torch.no_grad():
        probs = torch.softmax(model(batch), dim=1)

    if allowed_chars is not None:
        allowed_indexes = [
            index
            for index, class_name in enumerate(class_names)
            if class_to_char[class_name] in allowed_chars
        ]
        if allowed_indexes:
            mask = torch.zeros_like(probs, dtype=torch.bool)
            mask[:, allowed_indexes] = True
            probs = probs.masked_fill(~mask, 0.0)
            # 白名单表示“已知答案只可能来自这些类别”。重新归一化后，
            # confidence 和 top1-top2 gap 才是白名单条件下的有效概率。
            totals = probs.sum(dim=1, keepdim=True).clamp_min(1e-12)
            probs = probs / totals

    k = min(topk, probs.shape[1])
    top_values, top_indexes = torch.topk(probs, k=k, dim=1)
    predictions = []
    for row, (values, indexes) in enumerate(zip(top_values, top_indexes)):
        choices = []
        for value, index in zip(values.tolist(), indexes.tolist()):
            char = class_to_char[class_names[index]]
            if value > 0:
                choices.append((char, float(value)))

        if choices:
            char, confidence = choices[0]
        else:
            index = int(indexes[0].item())
            char = class_to_char[class_names[index]]
            confidence = float(values[0].item())

        predictions.append(OCRPrediction(
            char=char,
            confidence=confidence,
            box=boxes[row] if boxes is not None else None,
            topk=choices,
        ))
    return predictions


def predict_image(
    image: Image.Image,
    model,
    class_names: Sequence[str],
    class_to_char: dict,
    allowed_chars: Optional[set] = None,
    normalize_mode: str = "fit",
    topk: int = 5,
) -> OCRPrediction:
    tensor = prepare_character_image(image, mode=normalize_mode)
    return predict_tensors(model, [tensor], class_names, class_to_char, allowed_chars, topk=topk)[0]


def predict_line_image(
    image: Image.Image,
    model,
    class_names: Sequence[str],
    class_to_char: dict,
    allowed_chars: Optional[set] = None,
    normalize_mode: str = "fit",
    topk: int = 5,
    pad: int = 1,
    tight: bool = True,
):
    processed = preprocess(image)
    ink = binarize(processed)
    boxes = segment_characters(ink, pad=pad, tight=tight)
    boxes.sort(key=lambda box: box[0])
    tensors = [prepare_character_image(processed.crop(box), mode=normalize_mode) for box in boxes]
    return processed, boxes, predict_tensors(
        model,
        tensors,
        class_names,
        class_to_char,
        allowed_chars=allowed_chars,
        boxes=boxes,
        topk=topk,
    )


def classify_text_patch(image: Image.Image) -> Tuple[bool, str]:
    """
    Return True if the image patch looks like a non-text artifact
    (solid block, line, shadow, blank area) rather than a text character.

    Uses multiple heuristics:
      - Nearly blank (too few dark pixels)
      - Solid dark block (too many dark pixels, ink ratio > 85%)
      - Single-pixel line (ink height or width <= 1)
      - Horizontal/vertical line (extreme aspect ratio, very thin one dimension)
      - Low edge density (solid blocks/lines have few edges relative to ink area)
      - Very low contrast (histogram too concentrated, likely shadow/gradient)
    """
    arr = np.asarray(image.convert("L"), dtype=np.float32)
    h, w = arr.shape
    total_pixels = h * w
    if total_pixels == 0:
        return True, "empty"

    dark_mask = arr < 128
    ink_pixels = int(dark_mask.sum())
    ink_ratio = ink_pixels / total_pixels

    # 1. Nearly blank
    if ink_ratio < 0.001:
        return True, "blank"

    # 2. Solid dark block or heavy shadow
    if ink_ratio > 0.85:
        return True, "solid_block"

    # 3. Single-pixel line
    rows, cols = np.where(dark_mask)
    if len(rows) == 0 or len(cols) == 0:
        return True, "blank"

    ink_h = int(rows.max()) - int(rows.min()) + 1
    ink_w = int(cols.max()) - int(cols.min()) + 1

    if ink_h <= 1 or ink_w <= 1:
        return True, "single_pixel_line"

    # 4. Horizontal or vertical thin line
    aspect = ink_w / max(ink_h, 1)
    if aspect > 20 and ink_h <= 3:
        return True, "horizontal_line"
    if aspect < 0.05 and ink_w <= 3:
        return True, "vertical_line"

    # 5. Edge-to-ink ratio -- text has many edges per ink pixel, lines/blocks don't
    gy, gx = np.gradient(arr)
    edge_mag = np.sqrt(gx ** 2 + gy ** 2)
    edge_pixels = int((edge_mag > 30).sum())
    edge_ratio = edge_pixels / max(ink_pixels, 1)
    if edge_ratio < 0.15 and ink_ratio > 0.1:
        return True, "low_edge_density"

    # 6. Very low contrast (uniform shadow / gradient patch)
    if arr.std() < 15:
        return True, "low_contrast"

    return False, ""


def is_non_text_patch(image: Image.Image) -> bool:
    return classify_text_patch(image)[0]


def accept_prediction(
    prediction: OCRPrediction,
    min_confidence: float = 0.5,
    certainty_gap: float = 0.2,
) -> Tuple[bool, str]:
    if prediction.confidence < min_confidence:
        return False, "low_confidence"
    topk = prediction.topk or []
    if len(topk) >= 2 and topk[0][1] - topk[1][1] < certainty_gap:
        return False, "small_top_gap"
    return True, ""


def save_debug_crops(image: Image.Image, boxes: Iterable[Tuple[int, int, int, int]], debug_dir: Path):
    debug_dir.mkdir(parents=True, exist_ok=True)
    for index, box in enumerate(boxes):
        image.crop(box).save(debug_dir / f"char_{index:03d}.png")
