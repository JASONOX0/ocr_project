import argparse
import json
import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont


ROOT = Path(__file__).resolve().parent
DEFAULT_FONT_DIRS = [
    ROOT / "fonts",
    Path("/System/Library/Fonts"),
    Path("/System/Library/Fonts/Supplemental"),
    Path("/Library/Fonts"),
    Path("/usr/share/fonts"),
    Path("/usr/local/share/fonts"),
    Path.home() / ".fonts",
    Path.home() / ".local/share/fonts",
]


def load_chars(path: Path):
    data = json.loads(path.read_text(encoding="utf-8"))
    chars = data["chars"]
    if len(chars) != len(set(chars)):
        raise ValueError("chars.json contains duplicate characters.")
    return chars


def find_fonts():
    font_paths = []
    for font_dir in DEFAULT_FONT_DIRS:
        if not font_dir.exists():
            continue
        for ext in ("*.ttf", "*.otf", "*.ttc"):
            font_paths.extend(font_dir.rglob(ext))
    excluded = [
        "lastresort",
        "keyboard",
        "applesymbols",
        "symbol",
        "webdings",
        "wingdings",
    ]
    font_paths = [
        p for p in font_paths
        if not any(name in p.name.lower().replace(" ", "") for name in excluded)
    ]
    preferred = [
        p for p in font_paths
        if any(name in p.name.lower() for name in [
           "arial", "times", "georgia", "verdana", "courier",
"menlo", "helvetica", "newyork", "sfns",
"noto", "dejavu"
        ])
    ]
    return preferred or font_paths


def glyph_signature(font: ImageFont.FreeTypeFont, char: str):
    mask = font.getmask(char)
    bbox = mask.getbbox()
    if bbox is None:
        return None
    width, height = mask.size
    image = Image.frombytes("L", (width, height), bytes(mask)).crop(bbox)
    return image.tobytes(), image.size


def can_render(font_path: Path, char: str):
    try:
        font = ImageFont.truetype(str(font_path), 48)
        signature = glyph_signature(font, char)
        if signature is None:
            return False

        # Many fonts draw the same "missing glyph" box for unsupported chars.
        for missing_char in ("\uFFFF", "\U0010FFFF", "\uFFFD"):
            missing_signature = glyph_signature(font, missing_char)
            if missing_signature is not None and signature == missing_signature:
                return False
        return True
    except Exception:
        return False


def build_font_map(chars, fonts):
    font_map = {}
    for char in chars:
        usable = [font for font in fonts if can_render(font, char)]
        if not usable:
            print(f"WARNING: no font found for {repr(char)}; it will use default font and may be poor.")
            usable = fonts[:1]
        font_map[char] = usable
    return font_map


def add_noise(image: Image.Image):
    arr = np.array(image).astype(np.int16)
    noise = np.random.normal(0, random.randint(3, 14), arr.shape)
    arr = np.clip(arr + noise, 0, 255).astype(np.uint8)
    image = Image.fromarray(arr)
    if random.random() < 0.25:
        image = image.filter(ImageFilter.GaussianBlur(radius=random.uniform(0.2, 0.7)))
    return image


def render_char(char: str, fonts, image_size: int):
    canvas_size = image_size * 3
    image = Image.new("L", (canvas_size, canvas_size), color=random.randint(235, 255))
    draw = ImageDraw.Draw(image)

    font_path = random.choice(fonts)
    font_size = random.randint(int(image_size * 0.55), int(image_size * 1.1))
    font = ImageFont.truetype(str(font_path), font_size)

    bbox = draw.textbbox((0, 0), char, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]
    x = (canvas_size - text_w) // 2 - bbox[0] + random.randint(-5, 5)
    y = (canvas_size - text_h) // 2 - bbox[1] + random.randint(-5, 5)
    draw.text((x, y), char, fill=random.randint(0, 35), font=font)

    angle = random.uniform(-12, 12)
    image = image.rotate(angle, fillcolor=random.randint(235, 255), resample=Image.Resampling.BICUBIC)

    left = (canvas_size - image_size) // 2
    top = (canvas_size - image_size) // 2
    image = image.crop((left, top, left + image_size, top + image_size))
    image = add_noise(image)
    return image


def main():
    parser = argparse.ArgumentParser(description="Generate single-character OCR training images.")
    parser.add_argument("--chars", default=str(ROOT / "chars.json"))
    parser.add_argument("--out", default=str(ROOT / "dataset"))
    parser.add_argument("--samples-per-class", type=int, default=300)
    parser.add_argument("--image-size", type=int, default=64)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    random.seed(args.seed)
    np.random.seed(args.seed)

    chars = load_chars(Path(args.chars))
    fonts = find_fonts()
    if not fonts:
        raise RuntimeError("No system fonts were found.")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    class_to_char = {}
    char_to_class = {}
    font_map = build_font_map(chars, fonts)

    for index, char in enumerate(chars):
        class_name = f"class_{index:03d}"
        class_dir = out_dir / class_name
        class_dir.mkdir(parents=True, exist_ok=True)
        class_to_char[class_name] = char
        char_to_class[char] = class_name

        for sample_index in range(args.samples_per_class):
            image = render_char(char, font_map[char], args.image_size)
            image.save(class_dir / f"{sample_index:05d}.png")

        print(f"{class_name}: {repr(char)} done")

    (out_dir / "class_to_char.json").write_text(
        json.dumps(class_to_char, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (out_dir / "char_to_class.json").write_text(
        json.dumps(char_to_class, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Generated {len(chars) * args.samples_per_class} images in {out_dir}")


if __name__ == "__main__":
    main()
