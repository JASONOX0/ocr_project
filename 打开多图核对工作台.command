#!/bin/zsh
set -e
TASK_ROOT="${0:A:h}"
cd "$TASK_ROOT"
REVIEW_PYTHON="$HOME/miniconda3/envs/ocr_project/bin/python"
if [[ ! -x "$REVIEW_PYTHON" ]]; then
  REVIEW_PYTHON="$(command -v python3)"
fi
echo '正在打开多图矢量PDF核对工作台，服务将在后台运行。'
exec "$REVIEW_PYTHON" geology_review.py launch --project "" --port 8770 --view studio --background
