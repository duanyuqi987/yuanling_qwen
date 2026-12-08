#!/usr/bin/env bash
source "$(dirname -- "$0")/common.sh"
"$PYTHON" - <<'PY'
import json
from backend.autostart import status
print(json.dumps(status(), ensure_ascii=False, indent=2))
PY
