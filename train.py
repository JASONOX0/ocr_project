import argparse
import json
from pathlib import Path
from typing import Optional

import torch
import numpy as np
from PIL import Image
from torch import nn
from torch.utils.data import DataLoader, Dataset, random_split

from model import SmallOCRCNN


ROOT = Path(__file__).resolve().parent


class CharacterDataset(Dataset):
    def __init__(self, dataset_dir: Path, limit_per_class: Optional[int] = None):
        self.dataset_dir = dataset_dir
        if not dataset_dir.exists():
            raise FileNotFoundError(f"Dataset directory not found: {dataset_dir}")
        self.class_to_char = json.loads((dataset_dir / "class_to_char.json").read_text(encoding="utf-8"))
        self.class_names = sorted(self.class_to_char.keys())
        self.class_to_index = {class_name: i for i, class_name in enumerate(self.class_names)}
        self.samples = []
        for class_name in self.class_names:
            image_paths = sorted((dataset_dir / class_name).glob("*.png"))
            if limit_per_class is not None:
                image_paths = image_paths[:limit_per_class]
            for image_path in image_paths:
                self.samples.append((image_path, self.class_to_index[class_name]))
        if not self.samples:
            raise ValueError(f"No PNG training images found in {dataset_dir}")

    def __len__(self):
        return len(self.samples)

    def __getitem__(self, index):
        image_path, label = self.samples[index]
        image = Image.open(image_path).convert("L").resize((64, 64))
        array = np.asarray(image, dtype=np.float32) / 255.0
        tensor = 1.0 - torch.from_numpy(array).unsqueeze(0)
        return tensor, label


def pick_device(name="auto"):
    if name == "cpu":
        return torch.device("cpu")
    if name == "mps":
        return torch.device("mps")
    if name == "cuda":
        return torch.device("cuda")
    if torch.backends.mps.is_available():
        return torch.device("mps")
    if torch.cuda.is_available():
        return torch.device("cuda")
    return torch.device("cpu")


def main():
    parser = argparse.ArgumentParser(description="Train a single-character OCR model.")
    parser.add_argument("--dataset", default=str(ROOT / "dataset_202"))
    parser.add_argument("--out", default=str(ROOT / "models" / "character_cnn.pt"))
    parser.add_argument("--epochs", type=int, default=8)
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--lr", type=float, default=0.001)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--device", default="auto", choices=["auto", "cpu", "mps", "cuda"])
    parser.add_argument(
        "--limit-per-class",
        type=int,
        default=None,
        help="Use only the first N images from each class. Useful for quick overfit checks.",
    )
    args = parser.parse_args()

    torch.manual_seed(args.seed)
    dataset = CharacterDataset(Path(args.dataset), limit_per_class=args.limit_per_class)
    train_size = int(len(dataset) * 0.9)
    val_size = len(dataset) - train_size
    train_set, val_set = random_split(
        dataset,
        [train_size, val_size],
        generator=torch.Generator().manual_seed(args.seed),
    )

    train_loader = DataLoader(train_set, batch_size=args.batch_size, shuffle=True)
    val_loader = DataLoader(val_set, batch_size=args.batch_size)

    device = pick_device(args.device)
    model = SmallOCRCNN(num_classes=len(dataset.class_names)).to(device)
    optimizer = torch.optim.Adam(model.parameters(), lr=args.lr)
    criterion = nn.CrossEntropyLoss()

    print(f"Device: {device}")
    print(f"Classes: {len(dataset.class_names)}, images: {len(dataset)}")

    best_val_acc = 0.0
    best_state = None
    for epoch in range(1, args.epochs + 1):
        model.train()
        total_loss = 0.0
        correct = 0
        total = 0
        for images, labels in train_loader:
            images = images.to(device)
            labels = labels.to(device)
            optimizer.zero_grad()
            logits = model(images)
            loss = criterion(logits, labels)
            loss.backward()
            optimizer.step()

            total_loss += loss.item() * images.size(0)
            correct += (logits.argmax(dim=1) == labels).sum().item()
            total += images.size(0)

        model.eval()
        val_correct = 0
        val_total = 0
        with torch.no_grad():
            for images, labels in val_loader:
                images = images.to(device)
                labels = labels.to(device)
                logits = model(images)
                val_correct += (logits.argmax(dim=1) == labels).sum().item()
                val_total += images.size(0)

        train_acc = correct / total
        val_acc = val_correct / val_total
        if val_acc >= best_val_acc:
            best_val_acc = val_acc
            best_state = {key: value.detach().cpu().clone() for key, value in model.state_dict().items()}

        print(
            f"epoch {epoch:02d} | "
            f"loss {total_loss / total:.4f} | "
            f"train_acc {train_acc:.4f} | "
            f"val_acc {val_acc:.4f}"
        )

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(
        {
            "model_state": best_state or model.cpu().state_dict(),
            "class_names": dataset.class_names,
            "class_to_char": dataset.class_to_char,
            "best_val_acc": best_val_acc,
        },
        out_path,
    )
    print(f"Saved best model to {out_path} with val_acc {best_val_acc:.4f}")


if __name__ == "__main__":
    main()
