import argparse
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def load_chars(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))["chars"]


def load_dataset_chars(dataset_dir: Path):
    mapping_path = dataset_dir / "class_to_char.json"
    if not mapping_path.exists():
        return None
    mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
    return [mapping[f"class_{i:03d}"] for i in range(len(mapping))]


def audit_model(model_path: Path):
    try:
        import torch
    except ImportError:
        print(f"{model_path}: skipped model audit because torch is not installed in this Python.")
        return None

    checkpoint = torch.load(model_path, map_location="cpu", weights_only=False)
    class_names = checkpoint["class_names"]
    class_to_char = checkpoint["class_to_char"]
    chars = [class_to_char[name] for name in class_names]
    state = checkpoint["model_state"]
    output_layer = None
    output_dim = None
    for name, tensor in state.items():
        if name.endswith(".weight") and getattr(tensor, "ndim", 0) == 2:
            if tensor.shape[0] == len(class_names):
                output_layer = name
                output_dim = tensor.shape[0]
                break
            output_layer = name
            output_dim = tensor.shape[0]
    return {
        "classes": len(class_names),
        "mapping": len(class_to_char),
        "output_dim": output_dim,
        "output_layer": output_layer,
        "chars": chars,
        "best_val_acc": checkpoint.get("best_val_acc"),
    }


def main():
    parser = argparse.ArgumentParser(description="Audit OCR charset, dataset, and model compatibility.")
    parser.add_argument("--chars", default=str(ROOT / "chars.json"))
    parser.add_argument("--dataset", default=str(ROOT / "dataset_greek"))
    parser.add_argument("--model", default=str(ROOT / "models" / "character_cnn.pt"))
    parser.add_argument("--old-model", default=str(ROOT / "models" / "character_cnn11.pt"))
    args = parser.parse_args()

    chars = load_chars(Path(args.chars))
    print(f"chars.json: {len(chars)} chars, unique={len(chars) == len(set(chars))}")

    dataset_chars = load_dataset_chars(Path(args.dataset))
    if dataset_chars is None:
        print(f"{args.dataset}: missing class_to_char.json")
    else:
        class_dirs = [p for p in Path(args.dataset).iterdir() if p.is_dir() and p.name.startswith("class_")]
        print(
            f"{args.dataset}: {len(class_dirs)} class dirs, {len(dataset_chars)} mapped chars, "
            f"same_order_as_chars={dataset_chars == chars}"
        )

    for model_arg in [args.model, args.old_model]:
        model_path = Path(model_arg)
        if not model_path.exists():
            continue
        info = audit_model(model_path)
        if info is None:
            continue
        print(
            f"{model_path}: classes={info['classes']}, mapping={info['mapping']}, "
            f"output_dim={info['output_dim']}, same_as_chars={info['chars'] == chars}, "
            f"output_layer={info['output_layer']}, best_val_acc={info['best_val_acc']}"
        )
        for char in ["π", "∏", "T", "Τ", "Т", "П"]:
            index = info["chars"].index(char) if char in info["chars"] else None
            print(f"  {char}: {index}")


if __name__ == "__main__":
    main()
