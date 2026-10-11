"""
测试 symbol_postprocess 模块
运行方式: python test_symbol_postprocess.py
"""
import json
import sys
from pathlib import Path

# 确保能导入项目模块
sys.path.insert(0, str(Path(__file__).resolve().parent))

from symbol_postprocess import (
    CharInfo,
    _classify_positions,
    _establish_baseline,
    _extract_predictions,
    _merge_characters,
    _to_superscript,
    _to_subscript,
    postprocess,
    postprocess_detailed,
)


def test_to_superscript():
    """测试上标转换"""
    assert _to_superscript("0") == "⁰"
    assert _to_superscript("1") == "¹"
    assert _to_superscript("2") == "²"
    assert _to_superscript("3") == "³"
    assert _to_superscript("x") == "ˣ"
    assert _to_superscript("n") == "ⁿ"
    assert _to_superscript("+") == "⁺"
    assert _to_superscript("-") == "⁻"
    # 不在映射表中的字符保持原样
    assert _to_superscript("≈") == "≈"
    print("  [PASS] test_to_superscript")


def test_to_subscript():
    """测试下标转换"""
    assert _to_subscript("0") == "₀"
    assert _to_subscript("1") == "₁"
    assert _to_subscript("2") == "₂"
    assert _to_subscript("x") == "ₓ"
    assert _to_subscript("n") == "ₙ"
    assert _to_subscript("+") == "₊"
    # 不在映射表中的字符保持原样
    assert _to_subscript("≈") == "≈"
    print("  [PASS] test_to_subscript")


def test_extract_predictions():
    """测试从 dict 提取 CharInfo"""
    preds = [
        {"char": "x", "bbox": [10, 20, 30, 50]},
        {"char": "²", "bbox": [35, 5, 50, 25]},  # 这个是上标 Unicode
    ]
    chars = _extract_predictions(preds)
    assert len(chars) == 2
    assert chars[0].char == "x"
    assert chars[0].bbox == (10, 20, 30, 50)
    assert chars[1].char == "²"
    assert chars[1].bbox == (35, 5, 50, 25)
    print("  [PASS] test_extract_predictions")


def test_establish_baseline():
    """测试基准线计算"""
    # 模拟一个表达式: 一个正常字符 + 上标 + 下标
    chars = [
        CharInfo("x", (10, 20, 30, 50)),    # 正常，高度 30
        CharInfo("2", (35, 5, 50, 25)),      # 上标，高度 20
        CharInfo("3", (55, 35, 70, 55)),     # 下标，高度 20
    ]
    # 正常字符是 x (高度30，center_y=35)
    # 最大高度=30，70% * 30 = 21，只有 x 满足，所以正常字符就是 x
    baseline_cy, baseline_h = _establish_baseline(chars)
    assert baseline_h == 30.0  # x 的高度
    assert baseline_cy == 35.0  # x 的中心 y
    print("  [PASS] test_establish_baseline")


def test_classify_positions():
    """测试位置分类"""
    # x 是正常字符，2 比它小且在它上方 -> 上标，3 比它小且在它下方 -> 下标
    chars = [
        CharInfo("x", (10, 20, 30, 50)),    # normal
        CharInfo("2", (35, 0, 50, 20)),      # superscript (更小+更上方)
        CharInfo("3", (55, 40, 70, 60)),     # subscript (更小+更下方)
    ]
    _classify_positions(chars)
    assert chars[0].position_type == "normal"
    assert chars[1].position_type == "superscript", f"Expected superscript, got {chars[1].position_type}"
    assert chars[2].position_type == "subscript", f"Expected subscript, got {chars[2].position_type}"
    print("  [PASS] test_classify_positions")


def test_merge_characters():
    """测试字符合并"""
    chars = [
        CharInfo("x", (10, 20, 30, 50)),
        CharInfo("2", (35, 0, 50, 20)),
    ]
    # 手动设置位置类型
    chars[0].position_type = "normal"
    chars[1].position_type = "superscript"
    result = _merge_characters(chars)
    assert result == "x²", f"Expected 'x²', got '{result}'"
    print("  [PASS] test_merge_characters")


def test_postprocess_x_squared():
    """测试 x²"""
    preds = [
        {"char": "x", "bbox": (10, 20, 30, 50)},
        {"char": "2", "bbox": (35, 5, 50, 25)},
    ]
    result = postprocess(preds)
    assert result == "x²", f"Expected 'x²', got '{result}'"
    print("  [PASS] test_postprocess_x_squared")


def test_postprocess_H2O():
    """测试 H₂O"""
    preds = [
        {"char": "H", "bbox": (10, 20, 30, 50)},
        {"char": "2", "bbox": (35, 35, 50, 55)},
        {"char": "O", "bbox": (55, 20, 75, 50)},
    ]
    result = postprocess(preds)
    assert result == "H₂O", f"Expected 'H₂O', got '{result}'"
    print("  [PASS] test_postprocess_H2O")


def test_postprocess_a1_squared():
    """测试 a₁²"""
    preds = [
        {"char": "a", "bbox": (10, 20, 30, 50)},
        {"char": "1", "bbox": (35, 35, 50, 55)},
        {"char": "2", "bbox": (55, 5, 70, 25)},
    ]
    result = postprocess(preds)
    assert result == "a₁²", f"Expected 'a₁²', got '{result}'"
    print("  [PASS] test_postprocess_a1_squared")


def test_postprocess_CO2():
    """测试 CO₂"""
    preds = [
        {"char": "C", "bbox": (10, 20, 30, 50)},
        {"char": "O", "bbox": (35, 20, 55, 50)},
        {"char": "2", "bbox": (60, 35, 75, 55)},
    ]
    result = postprocess(preds)
    assert result == "CO₂", f"Expected 'CO₂', got '{result}'"
    print("  [PASS] test_postprocess_CO2")


def test_postprocess_pi_r_squared():
    """测试 πr²"""
    preds = [
        {"char": "π", "bbox": (10, 20, 30, 50)},
        {"char": "r", "bbox": (35, 20, 50, 50)},
        {"char": "2", "bbox": (55, 5, 70, 25)},
    ]
    result = postprocess(preds)
    assert result == "πr²", f"Expected 'πr²', got '{result}'"
    print("  [PASS] test_postprocess_pi_r_squared")


def test_postprocess_10_3():
    """测试 10³"""
    preds = [
        {"char": "1", "bbox": (10, 20, 25, 50)},
        {"char": "0", "bbox": (28, 20, 43, 50)},
        {"char": "3", "bbox": (48, 5, 63, 25)},
    ]
    result = postprocess(preds)
    assert result == "10³", f"Expected '10³', got '{result}'"
    print("  [PASS] test_postprocess_10_3")


def test_pdf_y_axis_subscript_and_superscript():
    """PDF y 轴向上时，低处是下标，高处是上标。"""
    preds = [
        {"char": "x", "bbox": (10, 20, 30, 50)},
        {"char": "1", "bbox": (34, 15, 49, 35)},
        {"char": "2", "bbox": (34, 40, 49, 60)},
    ]
    result = postprocess(preds, y_axis="up")
    assert result == "x₁²", f"Expected 'x₁²', got '{result}'"
    print("  [PASS] test_pdf_y_axis_subscript_and_superscript")


def test_postprocess_detail_output():
    """测试 postprocess_detailed 输出结构"""
    preds = [
        {"char": "x", "bbox": (10, 20, 30, 50), "confidence": 0.95},
        {"char": "2", "bbox": (35, 5, 50, 25), "confidence": 0.88},
    ]
    result = postprocess_detailed(preds)
    assert result["expression"] == "x²"
    assert len(result["characters"]) == 2
    assert result["characters"][0]["char"] == "x"
    assert result["characters"][0]["position_type"] == "normal"
    assert result["characters"][1]["char"] == "2"
    assert result["characters"][1]["position_type"] == "superscript"
    assert "center_x" in result["characters"][0]
    assert "center_y" in result["characters"][0]
    assert "width" in result["characters"][0]
    assert "height" in result["characters"][0]
    # 确认输出 JSON 格式正确
    json.dumps(result)
    print("  [PASS] test_postprocess_detail_output")


def test_edgecase_empty_input():
    """测试空输入"""
    assert postprocess([]) == ""
    assert postprocess_detailed([]) == {"expression": "", "characters": []}
    print("  [PASS] test_edgecase_empty_input")


def test_edgecase_single_char():
    """测试单个字符"""
    preds = [{"char": "A", "bbox": (10, 20, 30, 50)}]
    assert postprocess(preds) == "A"
    print("  [PASS] test_edgecase_single_char")


def test_edgecase_all_normal():
    """测试全部是正常高度的字符"""
    preds = [
        {"char": "A", "bbox": (10, 20, 30, 50)},
        {"char": "B", "bbox": (35, 20, 55, 50)},
        {"char": "C", "bbox": (60, 20, 80, 50)},
    ]
    assert postprocess(preds) == "ABC"
    print("  [PASS] test_edgecase_all_normal")


def test_edgecase_dual_subscript():
    """测试连续两个下标（如化学式中的 H₂O₂）"""
    preds = [
        {"char": "H", "bbox": (10, 20, 30, 50)},
        {"char": "2", "bbox": (35, 35, 50, 55)},
        {"char": "O", "bbox": (55, 20, 75, 50)},
        {"char": "2", "bbox": (80, 35, 95, 55)},
    ]
    result = postprocess(preds)
    assert result == "H₂O₂", f"Expected 'H₂O₂', got '{result}'"
    print("  [PASS] test_edgecase_dual_subscript")


def run_all_tests():
    """运行所有测试"""
    print("=" * 60)
    print("Testing symbol_postprocess module")
    print("=" * 60)

    tests = [
        ("上标 Unicode 转换", test_to_superscript),
        ("下标 Unicode 转换", test_to_subscript),
        ("提取预测结果", test_extract_predictions),
        ("基准线计算", test_establish_baseline),
        ("位置分类", test_classify_positions),
        ("字符合并", test_merge_characters),
        ("表达式: x²", test_postprocess_x_squared),
        ("表达式: H₂O", test_postprocess_H2O),
        ("表达式: a₁²", test_postprocess_a1_squared),
        ("表达式: CO₂", test_postprocess_CO2),
        ("表达式: πr²", test_postprocess_pi_r_squared),
        ("表达式: 10³", test_postprocess_10_3),
        ("PDF 坐标上下标", test_pdf_y_axis_subscript_and_superscript),
        ("详细输出结构", test_postprocess_detail_output),
        ("边界：空输入", test_edgecase_empty_input),
        ("边界：单字符", test_edgecase_single_char),
        ("边界：全正常字符", test_edgecase_all_normal),
        ("边界：双下标", test_edgecase_dual_subscript),
    ]

    passed = 0
    failed = 0
    for name, test_func in tests:
        try:
            test_func()
            passed += 1
        except AssertionError as e:
            failed += 1
            print(f"  [FAIL] {name}: {e}")
        except Exception as e:
            failed += 1
            print(f"  [ERROR] {name}: {e}")

    print("=" * 60)
    print(f"Results: {passed} passed, {failed} failed, {len(tests)} total")
    print("=" * 60)

    return failed == 0


if __name__ == "__main__":
    success = run_all_tests()
    sys.exit(0 if success else 1)
