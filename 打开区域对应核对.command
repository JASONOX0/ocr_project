#!/bin/zsh
set -e
TASK_ROOT="${0:A:h}"
cd "$TASK_ROOT"
REVIEW_PYTHON="$HOME/miniconda3/envs/ocr_project/bin/python"
if [[ ! -x "$REVIEW_PYTHON" ]]; then
  REVIEW_PYTHON="$(command -v python3)"
fi
echo '正在打开字符串、引导线与背景区域核对页。'
echo '服务将在后台运行，启动成功后可关闭此窗口。'
exec "$REVIEW_PYTHON" geology_review.py launch --project 1 --port 8766 --view links --background
