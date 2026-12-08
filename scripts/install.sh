#!/usr/bin/env bash
set -euo pipefail
PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"
python3 -m venv .venv
DEPENDENCIES=backend/requirements.txt
[[ ! -f backend/requirements.lock ]] || DEPENDENCIES=backend/requirements.lock
PIP_CONFIG_FILE=/dev/null .venv/bin/python -m pip install --index-url "${PIP_INDEX_URL:-https://pypi.org/simple}" -r "$DEPENDENCIES"
.venv/bin/python -m backend.cli provision
if [[ "${SKIP_FRONTEND_BUILD:-0}" != 1 ]]; then
  (cd frontend && npm ci --no-audit --no-fund && npm run build)
fi
echo '管理台依赖已安装。推理后端：bash scripts/install-backend.sh'
