#!/bin/zsh
set -e
TASK_ROOT="${0:A:h}"
cd "$TASK_ROOT"
REVIEW_PYTHON="$HOME/miniconda3/envs/ocr_project/bin/python"
if [[ ! -x "$REVIEW_PYTHON" ]]; then
  REVIEW_PYTHON="$(command -v python3)"
fi
if ! "$REVIEW_PYTHON" -c 'import pymupdf, cv2, numpy, PIL, torch' 2>/dev/null; then
  echo '未找到所需的 OCR 运行环境。请按“字符串核对工具使用说明.md”配置后再启动。'
  read -k 1 '?按任意键关闭。'
  exit 1
fi
if [[ ! -f outputs/vector_review_projects/1/document.json ]]; then
  "$REVIEW_PYTHON" geology_review.py prepare 1.pdf --out outputs/vector_review_projects/1 --clip 667.1 182 2020.4 1230.4
fi
exec "$REVIEW_PYTHON" geology_review.py launch --project 1
