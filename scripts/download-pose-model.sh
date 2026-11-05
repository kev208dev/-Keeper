#!/usr/bin/env bash
# RTMPose (OpenMMLab MMPose, Apache-2.0) COCO-17 SimCC ONNX model for joint overlays.
# The model stays outside Git under .demo/models (ignored).
#   ./scripts/download-pose-model.sh        # rtmpose-m (기본, 정확도 우선)
#   ./scripts/download-pose-model.sh t      # rtmpose-t (더 가벼움)
set -euo pipefail

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
VARIANT="${1:-m}"
BASE="https://download.openmmlab.com/mmpose/v1/projects/rtmposev1/onnx_sdk"
case "$VARIANT" in
  m) NAME="rtmpose-m_simcc-body7_pt-body7_420e-256x192-e48f03d0_20230504" ;;
  t) NAME="rtmpose-t_simcc-body7_pt-body7_420e-256x192-026a1439_20230504" ;;
  *) echo "사용법: $0 [m|t]" >&2; exit 2 ;;
esac
TARGET_DIR="$ROOT/.demo/models/rtmpose-$VARIANT"
ARCHIVE="$TARGET_DIR/$NAME.zip"

mkdir -p "$TARGET_DIR"
curl -L --fail --show-error --progress-bar -o "$ARCHIVE.tmp" "$BASE/$NAME.zip"
actual_sha256=$(shasum -a 256 "$ARCHIVE.tmp" | awk '{print $1}')
# 공식 배포처는 SHA-256을 공개하지 않는다. 처음 받은 값을 기록해 두고 이후에는
# POSE_MODEL_SHA256으로 고정해 같은 파일인지 확인한다.
if [[ -n "${POSE_MODEL_SHA256:-}" && "$actual_sha256" != "$POSE_MODEL_SHA256" ]]; then
  rm -f "$ARCHIVE.tmp"
  echo "Pose 모델 SHA-256이 예상값과 다릅니다: $actual_sha256" >&2
  exit 1
fi
mv "$ARCHIVE.tmp" "$ARCHIVE"
onnx_entry=$(unzip -Z1 "$ARCHIVE" | grep -E '(^|/)end2end\.onnx$' | head -n 1)
if [[ -z "$onnx_entry" ]]; then
  echo "압축 파일에 end2end.onnx가 없습니다: $ARCHIVE" >&2
  exit 1
fi
unzip -o -j "$ARCHIVE" "$onnx_entry" -d "$TARGET_DIR" >/dev/null
echo "Pose 모델 준비 완료: $TARGET_DIR/end2end.onnx"
echo "압축 파일 SHA-256: $actual_sha256"
