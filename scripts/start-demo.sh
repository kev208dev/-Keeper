#!/usr/bin/env bash
set -euo pipefail

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
DEMO="$ROOT/.demo"
SERVER="$ROOT/owner-app/server"
PYTHON="$SERVER/.venv/bin/python"
PORT="${KEEPER_PORT:-18000}"
export KEEPER_BIND_HOST="${KEEPER_BIND_HOST:-127.0.0.1}"
PID_FILE="$DEMO/server.pid"
LOG_FILE="$DEMO/server.log"

# Read only assistant settings, as literal values. Never execute an env file.
if [[ -f "$DEMO/assistant.env" ]]; then
  while IFS='=' read -r setting value || [[ -n "$setting" ]]; do
    case "$setting" in
      KEEPER_ASSISTANT_PROVIDER|KEEPER_OLLAMA_MODEL|KEEPER_OLLAMA_URL)
        if [[ -z "${!setting+x}" ]]; then export "$setting=$value"; fi
        ;;
    esac
  done < "$DEMO/assistant.env"
fi

[[ -x "$PYTHON" ]] || { echo "먼저 ./scripts/setup-macos.sh를 실행하세요." >&2; exit 1; }
[[ -d "$ROOT/owner-app/dist" ]] || { echo "owner-app/dist가 없습니다. setup-macos.sh를 실행하세요." >&2; exit 1; }
mkdir -p "$DEMO/media"
"$PYTHON" "$ROOT/scripts/demo_data.py" init >/dev/null

listener_pids=$(lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null | sort -u || true)
if [[ -n "$listener_pids" ]]; then
  for old_pid in $listener_pids; do
    old_command=$(ps -p "$old_pid" -o command= 2>/dev/null || true)
    old_cwd=$(lsof -a -p "$old_pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p')
    if [[ "$old_command" != *"uvicorn asgi:app"* || "$old_cwd" != "$SERVER" ]]; then
      echo "포트 ${PORT}를 다른 프로세스가 사용 중입니다. 종료하지 않았습니다." >&2
      exit 1
    fi
  done
  echo "$old_pid" > "$PID_FILE"
  echo "Keeper 데모 서버가 이미 실행 중입니다. PID $old_pid"
  exit 0
fi

# Detach the session as well as stdin so the service survives its launcher.
"$PYTHON" - "$ROOT" "$PORT" <<'PY'
import os, shutil, subprocess, sys
from pathlib import Path
root, port = Path(sys.argv[1]), sys.argv[2]
demo, server = root / '.demo', root / 'owner-app/server'
env = dict(os.environ, KEEPER_DB_PATH=str(demo / 'keeper.db'),
           KEEPER_MEDIA_ROOT=str(demo / 'media'), KEEPER_STATIC_DIR=str(root / 'owner-app/dist'))
with (demo / 'server.log').open('wb') as log:
    process = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'asgi:app', '--host', env['KEEPER_BIND_HOST'], '--port', port],
        cwd=server, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
(demo / 'server.pid').write_text(str(process.pid) + '\n')
if shutil.which('caffeinate'):
    with (demo / 'caffeinate.log').open('wb') as log:
        awake = subprocess.Popen(['caffeinate', '-dimsu', '-w', str(process.pid)],
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    (demo / 'caffeinate.pid').write_text(str(awake.pid) + '\n')
PY

for _ in {1..40}; do
  server_pid=$(<"$PID_FILE")
  if kill -0 "$server_pid" 2>/dev/null \
      && lsof -a -p "$server_pid" -iTCP:"$PORT" -sTCP:LISTEN -t >/dev/null 2>&1 \
      && curl -fsS --max-time 2 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
    echo "Keeper 데모 시작 완료"
    echo "Owner App: http://$KEEPER_BIND_HOST:$PORT/"
    echo "Simulator: http://$KEEPER_BIND_HOST:$PORT/simulator.html"
    echo "로그: $LOG_FILE"
    echo "종료: ./scripts/stop-demo.sh"
    exit 0
  fi
  sleep 0.25
done

echo "서버가 시작되지 않았습니다. ${LOG_FILE}을 확인하세요." >&2
exit 1
