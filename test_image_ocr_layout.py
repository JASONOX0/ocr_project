"""测试普通图片的连通域、聚行和字符串分组。"""

import numpy as np
from PIL import Image, ImageDraw

from image_ocr_layout import (
    ImageBox,
    aggregate_latin_confusables,
    cluster_strings,
    connected_components,
    correct_sequence_context,
    filter_diagonal_lines,
    filter_adaptive_layout_noise,
    format_layout_expression,
    make_gray_recognition_crop,
    make_ink_mask,
    refine_text_ink,
)
from ocr_core import OCRPrediction


def box(index, x0, y0, x1, y1):
    return ImageBox(index, x0, y0, x1, y1, ink_area=max(1, (x1 - x0) * (y1 - y0)))


def test_connected_components():
    ink = np.zeros((20, 30), dtype=bool)
    ink[2:8, 2:6] = True
    ink[10:17, 20:25] = True
    components = connected_components(ink)
    assert sorted(item.bbox for item in components) == [(2, 2, 6, 8), (20, 10, 25, 17)]


def test_multiple_strings_at_different_positions():
    boxes = [
        box(0, 10, 10, 18, 22),
        box(1, 20, 10, 28, 22),
        box(2, 80, 10, 88, 22),
        box(3, 12, 50, 20, 62),
        box(4, 22, 50, 30, 62),
    ]
    groups = cluster_strings(boxes)
    assert [len(group) for _, _, group in groups] == [2, 1, 2]


def test_superscript_follows_main_line():
    boxes = [
        box(0, 10, 20, 20, 36),
        box(1, 22, 12, 28, 21),
        box(2, 10, 60, 20, 76),
    ]
    groups = cluster_strings(boxes)
    assert [len(group) for _, _, group in groups] == [2, 1]


def test_diagonal_line_filter():
    ink = np.zeros((30, 40), dtype=bool)
    for value in range(15):
        ink[value + 2, value + 2] = True
    diagonal = box(0, 2, 2, 17, 17)
    character = box(1, 25, 3, 35, 20)
    ink[3:20, 25:35] = True
    kept, rejected = filter_diagonal_lines([diagonal, character], ink)
    assert [item.index for item in kept] == [1]
    assert [item.index for item in rejected] == [0]


def test_latin_confusable_probabilities_are_merged():
    prediction = OCRPrediction(
        char="а",
        confidence=0.54,
        topk=[("а", 0.54), ("a", 0.45), ("α", 0.01)],
    )
    merged = aggregate_latin_confusables(prediction, prefer_latin=True)
    assert merged.char == "a"
    assert abs(merged.confidence - 0.99) < 1e-9


def test_sequence_context_and_layout_formatting():
    predictions = [
        {"char": "S", "bbox": (0, 0, 40, 58), "confidence": 1.0},
        {"char": "=", "bbox": (60, 25, 100, 42), "confidence": 1.0},
        {"char": "k", "bbox": (125, 4, 162, 61), "confidence": 1.0},
        {"char": "B", "bbox": (163, 39, 199, 77), "confidence": 1.0},
        {"char": "l", "bbox": (220, 8, 237, 64), "confidence": 1.0},
        {"char": "n", "bbox": (239, 30, 274, 65), "confidence": 1.0},
        {"char": "Ω", "bbox": (292, 13, 344, 68), "confidence": 1.0},
    ]
    assert format_layout_expression(predictions) == "S = k_B ln Ω"

    method = [
        {"char": "d", "bbox": (0, 0, 10, 20), "confidence": 1.0},
        {"char": "a", "bbox": (11, 0, 21, 20), "confidence": 1.0},
        {"char": "t", "bbox": (22, 0, 32, 20), "confidence": 1.0},
        {"char": "a", "bbox": (33, 0, 43, 20), "confidence": 1.0},
        {"char": ".", "bbox": (45, 14, 48, 17), "confidence": 1.0},
        {"char": "S", "bbox": (55, 0, 65, 20), "confidence": 1.0},
        {"char": "o", "bbox": (66, 0, 76, 20), "confidence": 1.0},
    ]
    correct_sequence_context(method, prefer_latin=True)
    assert "".join(item["char"] for item in method) == "data.so"

    geology = [
        {"char": "π", "raw_char": "π", "bbox": (0, 10, 20, 40)},
        {"char": "}", "raw_char": "}", "bbox": (21, 10, 33, 42)},
        {"char": "□", "raw_char": "}", "bbox": (33, 10, 39, 27)},
        {"char": "δ", "raw_char": "δ", "bbox": (44, 5, 64, 40)},
    ]
    correct_sequence_context(geology, prefer_latin=False)
    assert "".join(item["char"] for item in geology) == "πγδ"

    fragmented_geology = [
        {"char": "π", "raw_char": "π", "bbox": (0, 10, 20, 40)},
        {"char": "^", "raw_char": "^", "bbox": (21, 8, 28, 18)},
        {"char": "}", "raw_char": "}", "bbox": (27, 10, 35, 42)},
        {"char": "⟩", "raw_char": "⟩", "bbox": (34, 11, 40, 30)},
        {"char": "δ", "raw_char": "δ", "bbox": (44, 5, 64, 40)},
    ]
    correct_sequence_context(fragmented_geology, prefer_latin=False)
    assert "".join(item["char"] for item in fragmented_geology) == "πγδ"

    confused_gamma = [
        {"char": "π", "raw_char": "π", "bbox": (0, 10, 20, 40)},
        {"char": "ψ", "raw_char": "ψ", "bbox": (21, 8, 39, 42)},
        {"char": "δ", "raw_char": "δ", "bbox": (42, 5, 64, 40)},
    ]
    correct_sequence_context(confused_gamma, prefer_latin=False)
    assert "".join(item["char"] for item in confused_gamma) == "πγδ"

    geology_label = [
        {"char": "δ", "raw_char": "δ", "bbox": (0, 0, 20, 40)},
        {"char": "Ο", "raw_char": "Ο", "bbox": (22, 10, 42, 40)},
        {"char": "β", "raw_char": "β", "bbox": (44, 0, 66, 40)},
        {"char": "Р", "raw_char": "Р", "bbox": (68, 0, 90, 40)},
        {"char": "t", "raw_char": "t", "bbox": (92, 0, 105, 40)},
    ]
    correct_sequence_context(geology_label, prefer_latin=False)
    assert "".join(item["char"] for item in geology_label) == "δoβPt"

    formula_suffix = [
        {"char": "t", "raw_char": "t", "bbox": (0, 10, 14, 50)},
        {"char": "3", "raw_char": "3", "bbox": (16, 30, 28, 50)},
        {"char": "l", "raw_char": "l", "bbox": (27, 2, 34, 24)},
    ]
    correct_sequence_context(formula_suffix, prefer_latin=True)
    assert "".join(item["char"] for item in formula_suffix) == "t31"


def test_adaptive_threshold_ignores_colored_background():
    image = Image.new("RGB", (120, 60), (235, 132, 105))
    draw = ImageDraw.Draw(image)
    draw.rectangle((60, 0, 119, 59), fill=(230, 229, 219))
    draw.text((15, 18), "abc", fill="black")
    draw.text((75, 18), "xy", fill="black")

    _, ink, mode = make_ink_mask(image, local_radius=5, local_contrast=10)
    assert mode == "adaptive"
    assert 0 < int(ink.sum()) < 1000
    assert not ink[5, 5]
    assert not ink[5, 100]


def test_gray_recognition_crop_keeps_soft_glyph_edges():
    gray = np.full((20, 20), 180, dtype=np.uint8)
    gray[5:15, 8:12] = 20
    gray[5:15, 7] = 100
    gray[5:15, 12] = 100
    ink = gray < 60
    result = np.asarray(make_gray_recognition_crop(Image.fromarray(gray), ink))
    assert result[10, 9] < 10
    assert result[10, 7] < 255
    assert result[0, 0] == 255


def test_stroke_core_trims_thin_line_attached_to_glyph():
    ink = np.zeros((30, 50), dtype=bool)
    ink[8:22, 8:18] = True
    ink[15, 18:45] = True
    refined, core = refine_text_ink(ink, min_neighbors=4, support_radius=2)
    assert core[15, 12]
    assert refined[15, 19]
    assert not refined[15, 30]


def test_adaptive_layout_noise_keeps_glyph_scale():
    boxes = [
        box(0, 10, 10, 30, 50),
        box(1, 35, 12, 60, 50),
        box(2, 65, 10, 82, 50),
        ImageBox(3, 0, 60, 180, 95, ink_area=500),
        ImageBox(4, 100, 5, 104, 9, ink_area=14),
    ]
    kept, rejected = filter_adaptive_layout_noise(boxes)
    assert len(kept) == 3
    assert len(rejected) == 2


def test_adaptive_layout_noise_is_not_dominated_by_boundary_dots():
    dots = [
        ImageBox(index, index * 12, 0, index * 12 + 9, 9, ink_area=64)
        for index in range(24)
    ]
    glyphs = [
        ImageBox(100 + index, 20 + index * 50, 40, 50 + index * 50, 110, ink_area=900)
        for index in range(5)
    ]
    kept, _ = filter_adaptive_layout_noise(dots + glyphs)
    kept_objects = {id(item) for item in kept}
    assert all(id(glyph) in kept_objects for glyph in glyphs)


def run_all_tests():
    tests = [
        test_connected_components,
        test_multiple_strings_at_different_positions,
        test_superscript_follows_main_line,
        test_diagonal_line_filter,
        test_latin_confusable_probabilities_are_merged,
        test_sequence_context_and_layout_formatting,
        test_adaptive_threshold_ignores_colored_background,
        test_gray_recognition_crop_keeps_soft_glyph_edges,
        test_stroke_core_trims_thin_line_attached_to_glyph,
        test_adaptive_layout_noise_keeps_glyph_scale,
        test_adaptive_layout_noise_is_not_dominated_by_boundary_dots,
    ]
    for test in tests:
        test()
        print(f"  [PASS] {test.__name__}")
    print(f"Results: {len(tests)} passed, 0 failed")


if __name__ == "__main__":
    run_all_tests()
