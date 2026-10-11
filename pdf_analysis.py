import os
import pymupdf
import requests
from PIL import Image, ImageDraw
import geopandas as gpd
from shapely.geometry import Polygon, LineString, Point, LinearRing
import numpy as np
import re
import math
import tempfile
from collections import Counter
import colour

def get_image_max_zoom(images_list: dict) -> int:
    """
    计算图片最适合的缩放尺寸。pdf提取的小图片和pdf显示的图片存在尺寸上的差异，该函数主要是计算最合适的缩放尺寸，保证还原的图片清晰度。
    :param images_list: 通过get_image_info得到的数据字典
    :return: max_zoom: 最大缩放系数
    """
    max_zoom = 0
    for info in images_list:
        bbox = info['bbox']
        bbox_width = bbox[2] - bbox[0]
        bbox_height = bbox[3] - bbox[1]

        if bbox_width > 0:
            pixel_w, pixel_h = info['width'], info['height']

            # 计算水平方向和垂直方向的缩放比
            zoom_x = pixel_w / bbox_width
            zoom_y = pixel_h / bbox_height

            # 取两者的平均值或最大值作为该图片的 zoom
            current_img_zoom = max(zoom_x, zoom_y)

            # 我们取页面上所有图片中最大的那个 zoom 值
            if current_img_zoom > max_zoom:
                max_zoom = current_img_zoom

    # 如果没有找到有效图片，默认给一个 2.0
    if max_zoom == 0:
        max_zoom = 2.0

    # 限制一下最大倍数，防止因为某个极其微小的高清图标导致内存爆炸
    if max_zoom > 10:
        max_zoom = 10.0

    return max_zoom

class PdfAnalysis:
    def __init__(self, pdf_path: str, task_id: str, out_dir: str, region=None, page_number=None):
        self.pdf_path = pdf_path
        self.task_id = task_id
        self.out_dir = out_dir
        self.region = region  # 可选：(x0, y0, x1, y1)，只输出该区域的字符图片
        self.page_number = page_number
        if self.region is not None:
            x0, y0, x1, y1 = self.region
            print(f"区域过滤已启用：只输出 x[{x0:.1f},{x1:.1f}] y[{y0:.1f},{y1:.1f}] 内的字符图片")

        if not os.path.exists(self.out_dir):
            os.makedirs(self.out_dir)

            # 新增定义：当前页面的输出目录和当前页码
        self.current_out_dir = self.out_dir
        self.current_page_num = 1

        # 初始化图层
        self.reset_layers()

        self.layers = {
            "regions": [],  # 核心地层/彩色区域
            "lines": [],  # 等值线、断层线、边界
            "r_texts": [],  # 文字注记, 区域组成的文字
            "l_texts": [],  # 文字注记，线条组成的文字
            "texts": [], # 文字注记
            "legends": [],  # 识别出的图例
        }

    def _in_region(self, minx, miny, maxx, maxy):
        """判断几何图形（bbox 中心点）是否落在指定区域内。"""
        if self.region is None:
            return True
        x0, y0, x1, y1 = self.region
        cx = (minx + maxx) / 2.0
        cy = (miny + maxy) / 2.0
        return x0 <= cx <= x1 and y0 <= cy <= y1

    def reset_layers(self):
        """🌟 新增方法：用于在处理新页面前，清空上一页的旧数据"""
        self.layers = {
            "regions": [],  # 核心地层/彩色区域
            "lines": [],  # 等值线、断层线、边界
            "r_texts": [],  # 文字注记, 区域组成的文字
            "l_texts": [],  # 文字注记，线条组成的文字
            "texts": [],  # 文字注记
            "legends": [],  # 识别出的图例
        }

    def rgb_to_hex(self, rgb):
        """将 RGB 转换为 QGIS 识别的 Hex 颜色"""
        if not rgb: return "#000000"
        return '#{:02x}{:02x}{:02x}'.format(int(rgb[0] * 255), int(rgb[1] * 255), int(rgb[2] * 255))

    def hex_to_rgb(self, hex_str):
        """将 Hex 颜色字符串转换为 RGB 元组"""
        h = hex_str.lstrip('#')
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))

    def cubic_bezier_discrete(self, points, num_points=100) -> list:
        """
        将三次贝塞尔曲线转为离散点列表
        :param points: 贝塞尔曲线4个关键点列表 [p0, p1, p2, p3]（Point对象）
        :param num_points: 离散点数量（默认100，越多越平滑，50-200为宜）
        :return: 离散点列表，每个元素为 (x, y) 元组
        """

        # 提取4个关键点的坐标（兼容 Point 对象的两种访问方式：属性/索引）
        def get_xy(point):
            if hasattr(point, 'x') and hasattr(point, 'y'):
                return point.x, point.y
            elif isinstance(point, (list, tuple)) and len(point) >= 2:
                return point[0], point[1]
            else:
                raise ValueError(f"Point 对象格式不支持：{type(point)}")

        p0 = get_xy(points[0])
        p1 = get_xy(points[1])
        p2 = get_xy(points[2])
        p3 = get_xy(points[3])

        discrete_points = []
        # 遍历参数 t ∈ [0, 1]，生成离散点
        for i in range(num_points):
            t = i / (num_points - 1)  # t 从0到1均匀分布
            # 三次贝塞尔曲线公式
            x = (1 - t) ** 3 * p0[0] + 3 * (1 - t) ** 2 * t * p1[0] + 3 * (1 - t) * t ** 2 * p2[0] + t ** 3 * p3[0]
            y = (1 - t) ** 3 * p0[1] + 3 * (1 - t) ** 2 * t * p1[1] + 3 * (1 - t) * t ** 2 * p2[1] + t ** 3 * p3[1]
            discrete_points.append((round(x, 6), round(y, 6)))  # 保留6位小数，避免冗余

        return discrete_points

    def get_subpaths(self, items, h):
        """将 items 拆分为物理连续的子路径"""
        subpaths = []
        current = []

        for item in items:
            pts = []
            if item[0] == "l":
                pts = [(item[1].x, h - item[1].y), (item[2].x, h - item[2].y)]
            elif item[0] == "re":
                r = item[1]
                subpaths.append(
                    [(r.x0, h - r.y0), (r.x1, h - r.y0), (r.x1, h - r.y1), (r.x0, h - r.y1), (r.x0, h - r.y0)])
                continue
            elif item[0] == "c":
                raw_pts = [
                    (p.x, h - p.y) for p in item[1:]
                ]
                # 调用你自定义的 100 点离散化函数
                pts = self.cubic_bezier_discrete(points=raw_pts, num_points=20)

            if not pts:
                continue

            if not current:
                current.extend(pts)
            else:
                # # 检查连续性：如果起点距离上段终点小于 0.1 像素，视为同一条线
                if math.hypot(current[-1][0] - pts[0][0], current[-1][1] - pts[0][1]) < 0.1:
                    current.extend(pts[1:])
                else:
                    subpaths.append(current)
                    current = pts.copy()
        if current: subpaths.append(current)
        return subpaths

    def parse_dash_string(self, dash_str: str) -> tuple:
        """
        解析 dash 字符串（支持 [] 为空、格式变体）
        输入格式示例："[ 2.738 1.642 ] 0"、"[] 0"、"[5 2] 1.5"、"[]"（无偏移量默认0）
        :return: (dash_array, dash_offset) → ([float, ...] 或 [], float)
        """
        # 去除字符串两端空白，处理极端情况（空字符串）
        dash_str = dash_str.strip()
        if not dash_str:
            return [], 0.0  # 空字符串视为实线

        # 正则匹配：提取 [] 内的内容 和 右侧的偏移量
        # 正则分组：group1 = [] 内的内容，group2 = 偏移量（可选）
        pattern = r'\[(.*?)\]\s*(.*)'
        match = re.match(pattern, dash_str)
        if not match:
            # 无 [] 格式（异常情况），视为实线
            return [], 0.0

        # 处理 [] 内的内容（dash_array 部分）
        array_part = match.group(1).strip()
        dash_array = []
        if array_part:  # 若 [] 内有内容
            # 提取所有数字（支持整数、浮点数）
            num_strs = re.findall(r'-?\d+\.?\d*', array_part)
            dash_array = [float(num) for num in num_strs]

        # 处理偏移量部分（dash_offset）
        offset_part = match.group(2).strip()
        dash_offset = 0.0
        if offset_part:  # 若右侧有偏移量
            # 提取第一个数字作为偏移量（避免多余字符干扰）
            offset_match = re.search(r'-?\d+\.?\d*', offset_part)
            if offset_match:
                dash_offset = float(offset_match.group())

        return dash_array, dash_offset

    def extract_regions_lines(self, page):
        pdf_height = page.rect.height

        for path in page.get_drawings():
            fill = path.get("fill") #填充颜色
            stroke = path.get("color") #描边颜色
            is_even_odd = path.get("even_odd", False)
            seqno = path.get("seqno", 0)  # 绘制序号
            type = path.get("type", None) # 'f'：仅填充（Fill);'s'：仅描边（Stroke）;'fs'：既填充又描边。
            rect = path.get("rect", None)
            dashes = path.get("dashes", None)

            if dashes is not None:
                dash_array, dash_offset = self.parse_dash_string(dashes)
            else:
                dash_array = None
                dash_offset = None

            subpaths = self.get_subpaths(path["items"], pdf_height)

            page_polys = []
            for pts in subpaths:
                if len(pts) < 2:
                    continue

                if (type in ['f', 'fs']) and len(pts) >= 3:
                    # 填充区域
                    poly = Polygon(pts)
                    if not poly.is_valid:
                        poly = poly.buffer(0)
                    page_polys.append(poly)
                elif type in ['s']:
                    dash_str = ";".join(map(str, dash_array)) if dash_array else ""
                    is_dash = 1 if dash_array and len(dash_array) > 0 else 0

                    feat = {"geometry": LineString(pts),
                            "color": self.rgb_to_hex(stroke or fill),
                            "z_order": seqno,
                            "dash_a": dash_str,
                            "dash_o": dash_offset if dash_offset else 0.0,
                            "is_dash": is_dash}
                    self.layers["lines"].append(feat)

            if page_polys:
                page_polys.sort(key=lambda p: p.area, reverse=True)
                final_geom = page_polys[0]
                for i in range(1, len(page_polys)):
                    if is_even_odd:
                        final_geom = final_geom.symmetric_difference(page_polys[i])
                    else:
                        if final_geom.contains(page_polys[i]):
                            final_geom = final_geom.difference(page_polys[i])
                        else:
                            final_geom = final_geom.union(page_polys[i])

                if not final_geom.is_empty:
                    self.layers["regions"].append({
                        "geometry": final_geom,
                        "color": self.rgb_to_hex(fill),
                        "z_order": seqno
                    })

    def extract_legends(self):
        """
        从已提取的 regions 中识别并分离图例要素
        规则：面积适中、形状为矩形、且多个邻近在一起
        """
        if not self.layers["regions"]:
            return

        # 1. 转换为 GeoDataFrame 方便空间运算
        gdf_all = gpd.GeoDataFrame(self.layers["regions"], crs="EPSG:3857")

        # 2. 筛选候选矩形：面积不能太大（不是地层），也不能太小（不是文字碎块）
        # 这里阈值可以根据你的 PDF 比例调整，通常图例宽在 10-80 之间
        def is_legend_shape(poly):
            if poly.area < 50 or poly.area > 5000: return False
            # 矩形判定：面积与最小外接矩形面积之比接近 1
            rect_area = poly.minimum_rotated_rectangle.area
            return (poly.area / rect_area) > 0.95 if rect_area > 0 else False

        candidates = gdf_all[gdf_all['geometry'].map(is_legend_shape)].copy()

        if candidates.empty:
            return

        # 3. 空间聚类：将距离在 20 像素以内的矩形视为“邻近”
        # 做法：给几何体做 buffer，然后看谁连在一起了
        temp_buffer = candidates.buffer(20)
        unified = temp_buffer.union_all()

        # 处理可能的多个图例组（如左侧一个组，右侧一个组）
        if hasattr(unified, 'geoms'):
            clusters = list(unified.geoms)
        else:
            clusters = [unified]

        legend_indices = []
        for cluster_geom in clusters:
            # 找出落在当前聚类簇中的原始矩形
            contained = candidates[candidates.geometry.within(cluster_geom.buffer(0.1))]
            # 如果这一堆矩形超过 2 个，判定为图例组
            if len(contained) >= 3:
                legend_indices.extend(contained.index.tolist())

        if legend_indices:
            # 4. 提取到 legends 图层，并从 regions 中移除，避免重复展示
            self.layers["legends"] = gdf_all.loc[legend_indices].to_dict('records')

            # 更新 regions 移除掉图例部分
            remaining_regions = gdf_all.drop(legend_indices)
            self.layers["regions"] = remaining_regions.to_dict('records')

            # print(f"✅ 成功识别并提取图例要素：{len(legend_indices)} 个矩形色块")

    def extract_texts(self, page):
        """
        按照矢量提取逻辑，先提取文字原始属性，统一处理后存入 self.layers["texts"]
        """
        h = page.rect.height
        text_dict = page.get_text("dict")

        # 确保 texts 图层初始化
        if "texts" not in self.layers:
            self.layers["texts"] = []

        # 遍历文本块，每一个 block 都有其在文档流中的顺序
        for block_idx, block in enumerate(text_dict["blocks"]):
            if "lines" in block:
                for line_idx, line in enumerate(block["lines"]):
                    # 1. 提取旋转信息
                    # line["dir"] 是方向向量 (cosθ, sinθ)
                    dx, dy = line["dir"]
                    # PDF 坐标系 y 轴向下，计算弧度需注意方向
                    angle = math.degrees(math.atan2(dy, dx))
                    # 转换到 GIS 坐标系（y 轴向上），通常需要取负值
                    angle = -angle

                    for span_idx, span in enumerate(line["spans"]):
                        text_content = span["text"].strip()
                        if not text_content: continue

                        # 2. 修复颜色解析 Bug
                        # span["color"] 是一个整数 (0xRRGGBB)
                        color_int = span["color"]
                        r = ((color_int >> 16) & 0xFF) / 255.0
                        g = ((color_int >> 8) & 0xFF) / 255.0
                        b = (color_int & 0xFF) / 255.0
                        color_hex = self.rgb_to_hex((r, g, b))

                        # 3. 提取位置：使用文字的起始基准点 Origin
                        origin_x, origin_y = span["origin"]
                        transformed_y = h - origin_y

                        # 4. 计算层级 (z_order)
                        # 文字在 PDF 中通常较晚绘制，这里赋予一个高基准值以确保文字浮在色块上
                        # 结合 block 和 line 索引保留文字间的相对绘制顺序
                        z_order = 100000 + block_idx * 100 + line_idx * 10 + span_idx

                        # 5. 构建与 extract_regions_lines 风格一致的特征字典
                        feat = {
                            "geometry": Point(origin_x, transformed_y),
                            "text": text_content,
                            "font": span["font"],
                            "size": span["size"],
                            "color": color_hex,
                            "angle": round(angle, 2),
                            "z_order": z_order
                        }

                        self.layers["texts"].append(feat)

    def associate_text_to_legends(self):
        """
        借鉴用户提供的算法：利用色块右下角点与文字起始点的最小距离进行匹配
        """
        if not self.layers.get("legends") or not self.layers.get("texts"):
            return

        new_legends = []

        # 遍历已识别出的图例矩形
        for legend in self.layers["legends"]:
            box = legend["geometry"]
            # 1. 获取矩形边界，定义右下角基准点 p3
            min_x, min_y, max_x, max_y = box.bounds
            p3 = Point(max_x, min_y)

            min_distance = float('inf')
            legend_text = None

            # 2. 遍历已提取的原生文字记录
            for text_feat in self.layers["texts"]:
                text_point = text_feat["geometry"]
                # 计算文字起始点到色块右下角的距离
                dist = text_point.distance(p3)

                if dist < min_distance:
                    min_distance = dist
                    # 3. 借鉴用户的阈值判断逻辑 (距离小于 15 像素)
                    if min_distance < 15:
                        legend_text = text_feat["text"]
                    else:
                        legend_text = None

            # 4. 如果匹配成功，保存文字并存入新列表
            if legend_text is not None:
                legend["label"] = legend_text  # 统一属性名称为 label
                new_legends.append(legend)

        # 5. 更新图例图层，只保留匹配到文字的图例
        self.layers["legends"] = new_legends
        # if new_legends:
        #     print(f"✅ 按照距离算法成功关联图例文字：{len(new_legends)} 个")

    def extract_image(self, doc: pymupdf.Document, page: pymupdf.Page):
        images_infos = page.get_image_info(xrefs=True)
        # 💡 结合上一个报错的修复：如果没图片，安全返回元组
        if not images_infos:
            return "", None, 2.0

        zoom = get_image_max_zoom(images_infos)
        canvas_width = int(page.rect.width * zoom)
        canvas_height = int(page.rect.height * zoom)
        canvas = Image.new("RGBA", (canvas_width, canvas_height), (255, 255, 255, 0))

        for info in images_infos:
            xref = info["xref"]
            if xref == 0: continue

            bbox = info["bbox"]
            transform = info['transform']
            width, height = info['width'], info['height']

            pix = pymupdf.Pixmap(doc, xref)
            # 💡 结合上一个报错的修复：处理灰度图逻辑
            if pix.n == 1:
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
            elif pix.n - pix.alpha > 3:
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)

            mode = "RGBA" if pix.alpha > 0 else "RGB"
            img = Image.frombytes(mode, (pix.width, pix.height), pix.samples)

            img = img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)

            shrink = pymupdf.Matrix(1 / width, 0, 0, 1 / height, 0, 0)
            m = shrink * transform
            a, b, c, d, e, f = m

            if a < 0:
                img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            if d > 0:
                img = img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)

            angle = math.degrees(math.atan2(b, a))
            if abs(angle) > 0.1:
                img = img.rotate(-angle, expand=True, resample=Image.Resampling.BICUBIC)

            t_x0 = round(bbox[0] * zoom)
            t_y0 = round(bbox[1] * zoom)
            t_x1 = round(bbox[2] * zoom)
            t_y1 = round(bbox[3] * zoom)

            target_w = t_x1 - t_x0
            target_h = t_y1 - t_y0

            if target_w > 0 and target_h > 0:
                scaled_img = img.resize((target_w, target_h), resample=Image.Resampling.LANCZOS)
                canvas.paste(scaled_img, (t_x0, t_y0), scaled_img if mode == "RGBA" else None)

        # 🌟 修改：图片保存到当前页面的专属文件夹中，命名带上页码
        save_path = os.path.join(self.current_out_dir, f"{self.task_id}_{self.current_page_num}_images.png")
        canvas.save(save_path)

        return save_path, canvas, zoom

    def identify_vector_chars_with_canvas(self, page):
        """全彩高分渲染：支持颜色前置过滤、颜色同步、闭合线段自动填充"""
        RENDER_SCALE = 30.0
        PADDING = 20
        SIZE_LIMIT = 50

        # 🌟 修改：debug 目录创建在当前页面的专属文件夹中
        debug_dir = os.path.join(self.current_out_dir, "debug_chars")
        if not os.path.exists(debug_dir):
            os.makedirs(debug_dir)

        to_move = {"regions": [], "lines": []}
        char_records = []  # 记录每个字符图片在原图中的位置坐标

        for layer_name in ["regions", "lines"]:
            for idx, feat in enumerate(self.layers[layer_name]):
                geom = feat["geometry"]
                minx, miny, maxx, maxy = geom.bounds
                w_pts, h_pts = maxx - minx, maxy - miny

                if not self._in_region(minx, miny, maxx, maxy):
                    continue
                if 1 < w_pts < SIZE_LIMIT and 1 < h_pts < SIZE_LIMIT:
                    hex_color = feat.get("color", "#000000")
                    h = hex_color.lstrip('#')
                    rgb_color = tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))

                    is_colored = (max(rgb_color) - min(rgb_color) > 20) or (max(rgb_color) > 50)
                    if is_colored:
                        continue

                    canvas_w = int(w_pts * RENDER_SCALE + PADDING * 2)
                    canvas_h = int(h_pts * RENDER_SCALE + PADDING * 2)

                    img = Image.new("RGB", (canvas_w, canvas_h), (255, 255, 255))
                    draw = ImageDraw.Draw(img)

                    def transform_pt(x, y):
                        return ((x - minx) * RENDER_SCALE + PADDING, (maxy - y) * RENDER_SCALE + PADDING)

                    if layer_name == "regions":
                        from shapely.geometry import Polygon
                        polys = [geom] if isinstance(geom, Polygon) else list(geom.geoms)
                        for poly in polys:
                            ext_pts = [transform_pt(x, y) for x, y in poly.exterior.coords]
                            draw.polygon(ext_pts, fill=rgb_color, outline=rgb_color)
                            for interior in poly.interiors:
                                int_pts = [transform_pt(x, y) for x, y in interior.coords]
                                draw.polygon(int_pts, fill="white", outline="white")
                    else:
                        pts = [transform_pt(x, y) for x, y in geom.coords]
                        if len(pts) < 2: continue

                        dist = math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1])
                        is_closed = dist < 2.0

                        orig_w = feat.get("width", 1.0)
                        draw_width = max(int(orig_w * RENDER_SCALE * 0.3), 2)

                        if is_closed and len(pts) >= 3:
                            draw.polygon(pts, fill=rgb_color, outline=rgb_color)
                        else:
                            draw.line(pts, fill=rgb_color, width=draw_width, joint="round")

                    debug_file_name = (
                        f"{layer_name}_{idx}_x{minx:.1f}_y{miny:.1f}"
                        f"_{int(w_pts)}x{int(h_pts)}.png"
                    )
                    debug_save_path = os.path.join(debug_dir, debug_file_name)
                    img.save(debug_save_path)

                    # 记录该字符图片在原图中的位置（bbox 四个坐标点，PDF point 单位，y 轴向上）
                    char_records.append({
                        "file": debug_file_name,
                        "layer": layer_name,
                        "index": idx,
                        "x0": round(minx, 3),
                        "y0": round(miny, 3),
                        "x1": round(maxx, 3),
                        "y1": round(maxy, 3),
                        "width_pt": round(w_pts, 3),
                        "height_pt": round(h_pts, 3),
                        "page_width": round(page.rect.width, 3),
                        "page_height": round(page.rect.height, 3),
                        "color": hex_color,
                    })

                    # try:
                    #     with open(debug_save_path, 'rb') as f:
                    #         response = requests.post(
                    #             "http://10.16.35.22:16666/upload-and-process/char",
                    #             files={'image': (debug_file_name, f, 'image/png')},
                    #             timeout=3
                    #         )
                    #     if response.status_code == 200:
                    #         result = response.json()
                    #         if result is True or str(result).lower() == "true":
                    #             to_move[layer_name].append(idx)
                    # except Exception:
                    #     pass

        for layer in ["regions", "lines"]:
            indices = sorted(to_move[layer], reverse=True)
            dest = "r_texts" if layer == "regions" else "l_texts"
            for i in indices:
                self.layers[dest].append(self.layers[layer].pop(i))

        # 写出坐标表：每个字符图片在原图中的位置（四个坐标点）
        if char_records:
            import csv
            csv_path = os.path.join(debug_dir, "char_coords.csv")
            fieldnames = [
                "file", "layer", "index",
                "x0", "y0", "x1", "y1",
                "width_pt", "height_pt",
                "page_width", "page_height",
                "color",
            ]
            with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(char_records)
            print(f"字符坐标表已生成: {csv_path}（共 {len(char_records)} 个字符）")

    def get_background_color_under_line(self, line_geom, canvas, zoom, page_h):
        """
        采样线条下方背景图像的平均颜色
        """
        colors = []
        # 对线条上的点进行采样
        # 如果线条很长，可以每隔几个点采样一次以提高速度
        coords = list(line_geom.coords)
        sample_points = coords[::max(1, len(coords) // 10)]

        for x_gis, y_gis in sample_points:
            # 坐标转换：GIS (y轴向上) -> PIL (y轴向下)
            # y_gis 是 (page_h - pdf_y)，所以距离顶部的距离就是 (page_h - y_gis)
            px = int(x_gis * zoom)
            py = int((page_h - y_gis) * zoom)

            # 安全检查，防止越界
            if 0 <= px < canvas.width and 0 <= py < canvas.height:
                # 采样该点及其周围 1 像素，避开可能的黑色线条像素
                for ox, oy in [(0, 0), (1, 1), (-1, -1)]:
                    try:
                        r, g, b, *a = canvas.getpixel((px + ox, py + oy))
                        # 排除接近黑色的像素（线条本身）
                        if r + g + b > 50:
                            colors.append([r / 255.0, g / 255.0, b / 255.0])
                    except IndexError:
                        continue

        if not colors: return None
        return np.mean(colors, axis=0)

    def match_text_to_contour(self, text_records, contour_lines):
        """
        严格复刻并修正：将文本记录与等高线匹配
        【核心修正】：文本内容必须存在于图例标签中，防止地图乱七八糟的文字干扰匹配
        """
        # 1. 收集图例中所有合法的标签内容（支持数字、俄文、罗马数字等文本）
        valid_labels = {legend["label"] for legend in self.layers.get("legends", []) if legend.get("label")}

        # 2. 严格筛选：只有文本内容在图例中的记录才参与等高线匹配
        filtered_text_records = [t for t in text_records if t.get("text") in valid_labels]

        for text in filtered_text_records:
            closest_line = None
            min_distance = float('inf')

            for line in contour_lines:
                # 计算文本中心点到等高线的距离
                distance = text["geometry"].distance(line["geometry"])
                if distance < min_distance:
                    min_distance = distance
                    closest_line = line

            if closest_line:
                # 严格写入你指定的四个原始字段，不加任何距离限制限制
                closest_line["text"] = text['text']
                closest_line["text_x"] = text["geometry"].x
                closest_line["text_y"] = text["geometry"].y

    def get_line_top_colors(self, line_geom, bg_img, zoom, page_h):
        """
        核心改进：获取线条下方出现频率最高的前两个主要颜色（RGB元组列表）
        """
        from collections import Counter
        color_counts = Counter()

        for point in line_geom.coords:
            px = int(point[0] * zoom)
            py = int((page_h - point[1]) * zoom)

            if 0 <= px < bg_img.width and 0 <= py < bg_img.height:
                color = bg_img.getpixel((px, py))
                color_counts[tuple(color[:3])] += 1

        if not color_counts:
            return []

        # 提取前 2 个最主要的颜色（很好地兼容了边界线的双色特征）
        return [tuple(rgb) for rgb, count in color_counts.most_common(2)]

    def match_elevation_to_contour(self, contour_lines, legends, bg_img, zoom, page_h):
        """
        边界解码匹配：完美利用 isoline 处于双色交界的特性，彻底解决 500/540 混淆问题
        """
        import colour
        import numpy as np

        for line in contour_lines:
            if "text" not in line: line["text"] = None

            # 答复疑问：如果第一步匹配到了，这里直接跳过，绝不覆盖！
            if line["text"] is not None:
                continue

            # 获取线条路径下最主要的 2 种边界底色
            top_colors = self.get_line_top_colors(line["geometry"], bg_img, zoom, page_h)
            if not top_colors:
                continue

            matched_legend_indices = []

            # 对这两种颜色分别寻找在 CIELab 空间下最匹配的图例组件
            for rgb_int in top_colors:
                rgb_norm = np.array([c / 255.0 for c in rgb_int])
                line_lab = colour.XYZ_to_Lab(colour.sRGB_to_XYZ(rgb_norm))

                min_dist = float('inf')
                best_legend_idx = None

                for idx, legend in enumerate(legends):
                    l_hex = legend['color'].lstrip('#')
                    r1, g1, b1 = [int(l_hex[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
                    legend_lab = colour.XYZ_to_Lab(colour.sRGB_to_XYZ(np.array([r1, g1, b1])))

                    dist = colour.delta_E(line_lab, legend_lab)
                    if dist < min_dist:
                        min_dist = dist
                        best_legend_idx = idx

                if best_legend_idx is not None and best_legend_idx not in matched_legend_indices:
                    matched_legend_indices.append(best_legend_idx)

            if not matched_legend_indices:
                continue

            # --- 【核心边界解码开关】 ---
            # 如果线条正好处于两个色块的交界处（比如同时命中了 500 和 540 的色块索引），
            # 根据制图规范，这条线的值属于“上方”色块对应的边界值。
            # 我们对命中的图例索引进行排序，直接取索引较小（靠上/较小值）的那个标签！
            matched_legend_indices.sort()
            target_legend_idx = matched_legend_indices[0]

            line["text"] = legends[target_legend_idx].get("label", "")

    def save(self, prefix="output"):
        # 使用平面坐标系导出
        for name, data in self.layers.items():
            if data:
                gdf = gpd.GeoDataFrame(data, crs="EPSG:3857")
                # 按绘制顺序排序，确保渲染逻辑正确
                gdf = gdf.sort_values(by="z_order")
                gdf.to_file(f"{prefix}/{name}.shp", encoding='utf-8')

    def draw_contours_on_background(self, canvas, zoom, page_h):
        """线划重新用高亮色重绘用于可视化校验"""
        if canvas is None or not self.layers["lines"]:
            return ""

        debug_canvas = canvas.copy()
        draw = ImageDraw.Draw(debug_canvas)

        for line in self.layers["lines"]:
            line_geom = line["geometry"]
            pixel_pts = []
            for point in line_geom.coords:
                px = point[0] * zoom
                py = (page_h - point[1]) * zoom
                pixel_pts.append((px, py))

            if len(pixel_pts) < 2: continue
            debug_color = (255, 0, 0)
            draw.line(pixel_pts, fill=debug_color, width=2, joint="round")

        # 🌟 修改：调试对比图同样生成在专属文件夹中
        save_path = os.path.join(self.current_out_dir, f"{self.task_id}_{self.current_page_num}_debug_alignment.png")
        debug_canvas.save(save_path)
        print(f"🕵️‍♂️ 坐标层级对齐调试图已成功生成: {save_path}")
        return save_path

    def process(self):
        docs = pymupdf.open(self.pdf_path)

        for page in docs.pages():
            if self.page_number is not None and page.number + 1 != self.page_number:
                continue
            # 🌟 核心修改点：动态追踪页码（1-based 更加符合人类直觉）
            self.current_page_num = page.number + 1
            page_height = page.rect.height

            # 🌟 核心修改点：为每一页动态创建独立的文件夹（格式：pdf名称_页数）
            self.current_out_dir = os.path.join(self.out_dir, f"{self.task_id}_{self.current_page_num}")
            if not os.path.exists(self.current_out_dir):
                os.makedirs(self.current_out_dir)

            # 🌟 核心修改点：重置图层缓存，防止上一页的矢量数据污染当前页
            self.reset_layers()

            print(f"--- 开始处理第 {self.current_page_num} 页 ---")
            self.extract_regions_lines(page)
            self.extract_legends()
            self.extract_texts(page)
            self.associate_text_to_legends()

            img_path, canvas, zoom = self.extract_image(docs, page)

            # 如果解开以下注释，它们也会完美适配新路径系统：
            print("开始识别文字")
            self.identify_vector_chars_with_canvas(page)
            # self.match_text_to_contour(self.layers["texts"], self.layers["lines"])
            # if canvas:
            #     self.match_elevation_to_contour(self.layers["lines"], self.layers["legends"], canvas, zoom, page.rect.height)
            # if canvas:
            #     self.draw_contours_on_background(canvas, zoom, page_height)

            # 🌟 核心修改点：将 prefix 指向当前页面的独立文件夹
            self.save(prefix=self.current_out_dir)


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(
        description="分析矢量 PDF 地质图：提取区域/线条/文字/图例，渲染字符图片，导出 shapefile。"
    )
    parser.add_argument(
        "pdf",
        nargs="?",
        default="西西伯利亚古生界分布.pdf",
        help="输入 PDF 文件路径，例如：python pdf_analysis.py 1.pdf",
    )
    parser.add_argument("--out", default="./out_test", help="输出目录，默认 ./out_test")
    parser.add_argument("--task-id", default=None, help="任务名（输出子目录前缀），默认取 PDF 文件名")
    parser.add_argument("--page", type=int, default=None, help="只解析指定页，页码从 1 开始")
    parser.add_argument("--region", default=None,
                        help="只输出该区域的字符图片：x0,y0,x1,y1（PDF point，y 从下到上）")
    args = parser.parse_args()

    region = None
    if args.region:
        parts = [float(p) for p in args.region.replace(",", " ").split()]
        if len(parts) != 4:
            raise SystemExit("--region 格式应为 x0,y0,x1,y1，例如 --region 100,200,500,400")
        x0, y0, x1, y1 = parts
        region = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))

    file_name = args.task_id or os.path.splitext(os.path.basename(args.pdf))[0]
    pdf = PdfAnalysis(
        pdf_path=args.pdf,
        task_id=file_name,
        out_dir=args.out,
        region=region,
        page_number=args.page,
    )
    pdf.process()


