#!/usr/bin/env bash
source "$(dirname -- "$0")/common.sh"
"$PYTHON" -m backend.acceptance --benchmark
