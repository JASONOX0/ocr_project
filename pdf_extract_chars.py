import argparse
import csv
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def load_chars(path: Path) -> set:
    data = json.loads(path.read_text(encoding="utf-8"))
    return set(data["chars"])


def iter_allowed_pdf_chars(pdf_path: Path, allowed_chars: set):
    try:
        import fitz
    except ImportError:
        try:
            import pymupdf as fitz
        except ImportError as exc:
            raise SystemExit(
                "Missing PyMuPDF. Install it with: python -m pip install pymupdf"
            ) from exc

    doc = fitz.open(pdf_path)
    for page_index, page in enumerate(doc, start=1):
        raw = page.get_text("rawdict")
        for block in raw.get("blocks", []):
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    for char_info in span.get("chars", []):
                        char = char_info.get("c", "")
                        if char in allowed_chars:
                            bbox = char_info.get("bbox", [0, 0, 0, 0])
                            yield {
                                "page": page_index,
                                "char": char,
                                "x0": bbox[0],
                                "y0": bbox[1],
                                "x1": bbox[2],
                                "y1": bbox[3],
                                "font": span.get("font", ""),
                                "size": span.get("size", ""),
                            }


def main():
    parser = argparse.ArgumentParser(description="Extract only chars listed in chars.json from a PDF text layer.")
    parser.add_argument("pdf", help="Path to PDF file.")
    parser.add_argument("--chars", default=str(ROOT / "chars.json"))
    parser.add_argument("--out", default=None, help="Optional CSV output path.")
    parser.add_argument("--join", action="store_true", help="Print only joined characters.")
    args = parser.parse_args()

    allowed_chars = load_chars(Path(args.chars))
    rows = list(iter_allowed_pdf_chars(Path(args.pdf), allowed_chars))

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=["page", "char", "x0", "y0", "x1", "y1", "font", "size"])
            writer.writeheader()
            writer.writerows(rows)

    text = "".join(row["char"] for row in rows)
    if args.join:
        print(text)
        return

    if not rows:
        print("No matching text-layer characters found. If this is a scanned PDF, render pages to images and use OCR.")
        return

    for row in rows:
        print(
            f"page={row['page']} char={row['char']!r} "
            f"bbox=({row['x0']:.1f},{row['y0']:.1f},{row['x1']:.1f},{row['y1']:.1f})"
        )
    print("---")
    print(text)


if __name__ == "__main__":
    main()
