#!/usr/bin/env bash
source "$(dirname -- "$0")/common.sh"
if [[ "${1:-}" != --confirm ]]; then
  echo '本检查会短暂停止并强制退出本项目模型。确认无对话请求后使用 --confirm。' >&2
  exit 2
fi
"$PYTHON" -m backend.model_checks --confirm
