"""测试大图分块、中心归属和跨块去重。"""

from image_ocr_tiled import (
    axis_positions,
    boxes_should_merge,
    deduplicate,
    filter_results,
    make_tiles,
    merge_across_tiles,
    touches_tile_edge,
)


def test_tiles_cover_region_with_overlap():
    tiles = make_tiles((0, 0, 1000, 700), tile_size=400, overlap=80)
    assert tiles[0]["bbox"] == (0, 0, 400, 400)
    assert tiles[-1]["bbox"] == (600, 300, 1000, 700)
    assert len(tiles) == 6


def test_last_tiles_are_evenly_distributed():
    assert axis_positions(2700, 8500, tile_size=2048, overlap=256) == [2700, 3951, 5201, 6452]


def test_duplicate_boxes_keep_higher_confidence():
    rows = [
        {"x0": 100, "y0": 50, "x1": 180, "y1": 90, "text": "δoPt₃", "mean_confidence": 0.7},
        {"x0": 102, "y0": 51, "x1": 182, "y1": 91, "text": "δoPt₃", "mean_confidence": 0.9},
    ]
    result = deduplicate(rows)
    assert len(result) == 1
    assert result[0]["mean_confidence"] == 0.9


def test_optional_result_filters_keep_selected_single_symbol():
    rows = [
        {"x0": 1, "y0": 1, "x1": 5, "y1": 5, "text": "1", "mean_confidence": 0.99},
        {"x0": 8, "y0": 1, "x1": 14, "y1": 5, "text": "δ", "mean_confidence": 0.91},
        {"x0": 1, "y0": 9, "x1": 20, "y1": 14, "text": "δ□t", "mean_confidence": 0.8},
        {"x0": 1, "y0": 20, "x1": 20, "y1": 25, "text": "πγ", "mean_confidence": 0.75},
    ]
    result = filter_results(
        rows,
        min_length=2,
        keep_single_chars="δπ",
        max_unknown_ratio=0.25,
        min_mean_confidence=0.7,
    )
    assert [row["text"] for row in result] == ["δ", "πγ"]


def test_across_tile_fragments_merge():
    rows = [
        {"x0": 1788, "y0": 0, "x1": 3836, "y1": 176, "text": "abc", "items": 12,
         "mean_confidence": 0.8},
        {"x0": 3576, "y0": 0, "x1": 5624, "y1": 176, "text": "de", "items": 2,
         "mean_confidence": 0.9},
    ]
    merged = merge_across_tiles(rows)
    assert len(merged) == 1
    assert merged[0]["x0"] == 1788
    assert merged[0]["x1"] == 5624
    assert merged[0]["y0"] == 0
    assert merged[0]["y1"] == 176


def test_adjacent_strings_do_not_merge():
    rows = [
        {"x0": 100, "y0": 50, "x1": 180, "y1": 90, "text": "ab", "items": 2,
         "mean_confidence": 0.8},
        {"x0": 200, "y0": 50, "x1": 280, "y1": 90, "text": "cd", "items": 2,
         "mean_confidence": 0.8},
    ]
    merged = merge_across_tiles(rows)
    assert len(merged) == 2


def test_vertically_split_fragment_detected_at_edge():
    tile = {"bbox": (0, 0, 2048, 2048), "owner": (0, 0, 2048, 2048)}
    row = {"x0": 10, "y0": 1900, "x1": 60, "y1": 2048}
    # 图高 4096，tile 下面还有内容，贴下边界算截断
    assert touches_tile_edge(row, tile, image_width=4096, image_height=4096) is True
    # 图高 2048，tile 下边界就是图片边界，不算截断
    assert touches_tile_edge(row, tile, image_width=4096, image_height=2048) is False


def run_all_tests():
    tests = [
        test_tiles_cover_region_with_overlap,
        test_last_tiles_are_evenly_distributed,
        test_duplicate_boxes_keep_higher_confidence,
        test_optional_result_filters_keep_selected_single_symbol,
        test_across_tile_fragments_merge,
        test_adjacent_strings_do_not_merge,
        test_vertically_split_fragment_detected_at_edge,
    ]
    for test in tests:
        test()
        print(f"  [PASS] {test.__name__}")
    print(f"Results: {len(tests)} passed, 0 failed")


if __name__ == "__main__":
    run_all_tests()
