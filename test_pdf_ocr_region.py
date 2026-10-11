"""测试 PDF 小图的图层筛选、聚行和字符串拆分。"""

from pdf_ocr_region import CharBox, cluster_strings, select_layers


def make_box(file, layer, x0, y0, x1, y1):
    return CharBox({
        "file": file,
        "layer": layer,
        "index": "0",
        "x0": x0,
        "y0": y0,
        "x1": x1,
        "y1": y1,
        "page_width": 200,
        "page_height": 100,
        "color": "#000000",
    })


def test_auto_prefers_regions():
    boxes = [
        make_box("char.png", "regions", 10, 20, 15, 28),
        make_box("map_line.png", "lines", 20, 20, 40, 21),
    ]
    selected, actual = select_layers(boxes, "auto")
    assert actual == "regions"
    assert [box.file for box in selected] == ["char.png"]


def test_same_line_is_split_on_large_horizontal_gap():
    boxes = [
        make_box("a.png", "regions", 10, 50, 15, 58),
        make_box("b.png", "regions", 16, 50, 21, 58),
        make_box("c.png", "regions", 60, 50, 65, 58),
    ]
    groups = cluster_strings(boxes)
    assert [len(group) for _, _, group in groups] == [2, 1]


def test_superscript_stays_with_base_line():
    boxes = [
        make_box("x.png", "regions", 10, 40, 18, 50),
        make_box("two.png", "regions", 19, 48, 23, 54),
        make_box("lower_line.png", "regions", 10, 20, 18, 30),
    ]
    groups = cluster_strings(boxes)
    assert [len(group) for _, _, group in groups] == [2, 1]


def run_all_tests():
    tests = [
        test_auto_prefers_regions,
        test_same_line_is_split_on_large_horizontal_gap,
        test_superscript_stays_with_base_line,
    ]
    for test in tests:
        test()
        print(f"  [PASS] {test.__name__}")
    print(f"Results: {len(tests)} passed, 0 failed")


if __name__ == "__main__":
    run_all_tests()
