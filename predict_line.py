import argparse
from pathlib import Path

import numpy as np
import torch
from PIL import Image

from model import SmallOCRCNN


ROOT = Path(__file__).resolve().parent


def crop_components(image_path: Path, min_width=2, min_height=6):
    image = Image.open(image_path).convert("L")
    arr = np.array(image)
    threshold = min(220, int(arr.mean() * 0.9))
    ink = arr < threshold

    cols = np.where(ink.any(axis=0))[0]
    if len(cols) == 0:
        return []

    groups = []
    start = cols[0]
    previous = cols[0]
    for col in cols[1:]:
        if col - previous > 2:
            groups.append((start, previous))
            start = col
        previous = col
    groups.append((start, previous))

    crops = []
    for left, right in groups:
        block = ink[:, left:right + 1]
        rows = np.where(block.any(axis=1))[0]
        if len(rows) == 0:
            continue
        top, bottom = rows[0], rows[-1]
        if right - left + 1 < min_width or bottom - top + 1 < min_height:
            continue
        pad = 4
        left = max(0, left - pad)
        right = min(arr.shape[1] - 1, right + pad)
        top = max(0, top - pad)
        bottom = min(arr.shape[0] - 1, bottom + pad)
        crops.append(image.crop((left, top, right + 1, bottom + 1)))
    return crops


def prepare_crop(crop: Image.Image):
    canvas = Image.new("L", (64, 64), color=255)
    crop = crop.convert("L")
    crop.thumbnail((54, 54), Image.Resampling.LANCZOS)
    x = (64 - crop.width) // 2
    y = (64 - crop.height) // 2
    canvas.paste(crop, (x, y))
    tensor = torch.tensor(list(canvas.getdata()), dtype=torch.float32).view(1, 64, 64) / 255.0
    return 1.0 - tensor


def main():
    parser = argparse.ArgumentParser(description="Predict a simple one-line character image.")
    parser.add_argument("image")
    parser.add_argument("--model", default=str(ROOT / "models" / "character_cnn.pt"))
    args = parser.parse_args()

    checkpoint = torch.load(args.model, map_location="cpu")
    class_names = checkpoint["class_names"]
    class_to_char = checkpoint["class_to_char"]
    model = SmallOCRCNN(num_classes=len(class_names))
    model.load_state_dict(checkpoint["model_state"])
    model.eval()

    crops = crop_components(Path(args.image))
    if not crops:
        print("")
        return

    batch = torch.stack([prepare_crop(crop) for crop in crops])
    with torch.no_grad():
        indexes = model(batch).argmax(dim=1).tolist()

    text = "".join(class_to_char[class_names[index]] for index in indexes)
    print(text)


if __name__ == "__main__":
    main()
