import argparse
from pathlib import Path

import torch
from PIL import Image

from model import SmallOCRCNN


ROOT = Path(__file__).resolve().parent


def prepare_image(path: Path):
    image = Image.open(path).convert("L").resize((64, 64))
    tensor = torch.tensor(list(image.getdata()), dtype=torch.float32).view(1, 1, 64, 64) / 255.0
    return 1.0 - tensor


def main():
    parser = argparse.ArgumentParser(description="Predict one character image.")
    parser.add_argument("image")
    parser.add_argument("--model", default=str(ROOT / "models" / "character_cnn.pt"))
    args = parser.parse_args()

    checkpoint = torch.load(args.model, map_location="cpu")
    class_names = checkpoint["class_names"]
    class_to_char = checkpoint["class_to_char"]
    model = SmallOCRCNN(num_classes=len(class_names))
    model.load_state_dict(checkpoint["model_state"])
    model.eval()

    image_tensor = prepare_image(Path(args.image))
    with torch.no_grad():
        logits = model(image_tensor)
        probs = torch.softmax(logits, dim=1)
        confidence, predicted_index = probs.max(dim=1)

    class_name = class_names[predicted_index.item()]
    char = class_to_char[class_name]
    print(f"result: {char}")
    print(f"confidence: {confidence.item():.4f}")


if __name__ == "__main__":
    main()
