#!/usr/bin/env bash
set -euo pipefail
mkdir -p /app/export
python3 /solution/export.py /app/export/encoder_step.onnx
