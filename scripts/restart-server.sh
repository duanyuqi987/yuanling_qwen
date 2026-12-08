#!/usr/bin/env bash
source "$(dirname -- "$0")/common.sh"
"$PYTHON" -m backend.cli server restart
