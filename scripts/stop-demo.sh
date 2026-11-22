#!/usr/bin/env bash
set -euo pipefail

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
DEMO="$ROOT/.demo"
SERVER="$ROOT/owner-app/server"
PID_FILE="$DEMO/server.pid"
PORT="${KEEPER_PORT:-8000}"

candidate_pids=$(lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null | sort -u || true)
if [[ -z "$candidate_pids" && -f "$PID_FILE" ]]; then candidate_pids=$(<"$PID_FILE"); fi
server_pids=()
for server_pid in $candidate_pids; do
  if [[ ! "$server_pid" =~ ^[0-9]+$ ]] || ! kill -0 "$server_pid" 2>/dev/null; then continue; fi
  server_command=$(ps -p "$server_pid" -o command= 2>/dev/null || true)
  server_cwd=$(lsof -a -p "$server_pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p')
  if [[ "$server_command" != *"uvicorn asgi:app"* || "$server_cwd" != "$SERVER" ]]; then
    echo "PID ${server_pid}가 Keeper 서버가 아니므로 종료하지 않았습니다." >&2
    exit 1
  fi
  server_pids+=("$server_pid")
done

if [[ ${#server_pids[@]} -eq 0 ]]; then
  rm -f "$PID_FILE" "$DEMO/caffeinate.pid"
  echo "실행 중인 Keeper 데모 서버가 없습니다."
  exit 0
fi

for server_pid in "${server_pids[@]}"; do kill -TERM "$server_pid" 2>/dev/null || true; done
for _ in {1..200}; do
  alive=false
  for server_pid in "${server_pids[@]}"; do
    if kill -0 "$server_pid" 2>/dev/null; then alive=true; fi
  done
  if [[ "$alive" == false ]]; then
    rm -f "$PID_FILE" "$DEMO/caffeinate.pid"
    echo "Keeper 데모 서버를 종료했습니다."
    exit 0
  fi
  sleep 0.1
done

echo "서버가 20초 안에 종료되지 않았습니다. PID ${server_pids[*]} 로그를 확인하세요." >&2
exit 1
