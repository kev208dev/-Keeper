#!/usr/bin/env bash
set -euo pipefail

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
DEMO="$ROOT/.demo"
PYTHON="$ROOT/owner-app/server/.venv/bin/python"
MODEL="${KEEPER_OLLAMA_MODEL:-qwen3:4b-instruct-2507-q4_K_M}"
LOCAL_URL="${KEEPER_OLLAMA_URL:-http://127.0.0.1:11434}"

[[ -x "$PYTHON" ]] || { echo "먼저 ./scripts/setup-macos.sh를 실행하세요." >&2; exit 1; }
command -v ollama >/dev/null || { echo "먼저 brew install ollama를 실행하세요." >&2; exit 1; }
mkdir -p "$DEMO/models/llm"
export OLLAMA_MODELS="$DEMO/models/llm" OLLAMA_HOST="$LOCAL_URL"
export OLLAMA_NO_CLOUD=1 OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0

if ! curl -fsS --max-time 2 "$LOCAL_URL/api/tags" >/dev/null 2>&1; then
  "$PYTHON" - "$DEMO" <<'PY'
import subprocess, sys
from pathlib import Path
demo = Path(sys.argv[1])
with (demo / 'ollama.log').open('wb') as log:
    process = subprocess.Popen(['ollama', 'serve'], stdin=subprocess.DEVNULL,
        stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
(demo / 'ollama.pid').write_text(str(process.pid) + '\n')
PY
  for _ in {1..40}; do
    if curl -fsS --max-time 1 "$LOCAL_URL/api/tags" >/dev/null 2>&1; then break; fi
    sleep 0.25
  done
fi
curl -fsS --max-time 2 "$LOCAL_URL/api/tags" >/dev/null || { echo "로컬 AI 서버를 시작하지 못했습니다. .demo/ollama.log를 확인하세요." >&2; exit 1; }

if ! ollama show "$MODEL" >/dev/null 2>&1; then
  echo "한국어 생성형 모델을 준비합니다: $MODEL (기본 모델 약 2.5GB)"
  ollama pull "$MODEL"
fi

echo "첫 질문의 대기 시간을 줄이기 위해 모델을 로딩합니다."
"$PYTHON" - "$LOCAL_URL" "$MODEL" <<'PY'
import json, sys
from urllib.request import Request, urlopen
request = Request(sys.argv[1].rstrip('/') + '/api/chat',
    data=json.dumps({'model': sys.argv[2], 'messages': [], 'stream': False,
                     'options': {'num_ctx': 8192}, 'keep_alive': '30m'}).encode(),
    headers={'Content-Type': 'application/json'})
with urlopen(request, timeout=60) as response:
    result = json.load(response)
if result.get('done') is not True:
    raise SystemExit('모델 초기화가 완료되지 않았습니다.')
PY

umask 077
config_file=$(mktemp "$DEMO/assistant.env.XXXXXX")
printf 'KEEPER_ASSISTANT_PROVIDER=ollama\nKEEPER_OLLAMA_MODEL=%s\nKEEPER_OLLAMA_URL=%s\n' "$MODEL" "$LOCAL_URL" > "$config_file"
mv "$config_file" "$DEMO/assistant.env"
export KEEPER_ASSISTANT_PROVIDER=ollama KEEPER_OLLAMA_MODEL="$MODEL" KEEPER_OLLAMA_URL="$LOCAL_URL"

# The existing API process must restart to load its new provider.
bash "$ROOT/scripts/stop-demo.sh"
bash "$ROOT/scripts/start-demo.sh"
echo "키오스크 생성형 AI 준비 완료: $MODEL (Mac 로컬 실행, API 키 불필요)"
echo "키오스크 미리보기가 실행 중이면 http://127.0.0.1:8765/ 에서 AI에게 물어보기를 누르세요."
