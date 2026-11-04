#!/usr/bin/env bash
set -euo pipefail

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
TARGET="$ROOT/.demo/models/object_detection_yolox_2022nov.onnx"
EXPECTED_SHA256="c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063"
URL="https://github.com/opencv/opencv_zoo/raw/main/models/object_detection_yolox/object_detection_yolox_2022nov.onnx"

mkdir -p "$(dirname -- "$TARGET")"
curl -L --fail --show-error --progress-bar -o "$TARGET.tmp" "$URL"
actual_sha256=$(shasum -a 256 "$TARGET.tmp" | awk '{print $1}')
if [[ "$actual_sha256" != "$EXPECTED_SHA256" ]]; then
  rm -f "$TARGET.tmp"
  echo "YOLOX 모델 SHA-256이 예상값과 다릅니다: $actual_sha256" >&2
  exit 1
fi
mv "$TARGET.tmp" "$TARGET"
echo "YOLOX 모델 준비 완료: $TARGET"
