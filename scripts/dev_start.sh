#!/usr/bin/env bash
# WinQuant - Local Development Launcher (Linux / macOS)
#
# Starts FastAPI backend (:28471) and Vite React dev server (:28472) in zero-Docker local mode,
# waits for backend readiness, prints clickable URLs, and cleans up both processes on Ctrl+C.

set -euo pipefail

API_PORT=28471
WEB_PORT=28472
AUTO_INSTALL=0

usage() {
  cat <<'EOF'
Usage: ./scripts/dev_start.sh [OPTIONS]

Options:
  --api-port <port>   FastAPI port (default: 28471)
  --web-port <port>   Vite dev server port (default: 28472)
  --auto-install      Automatically run uv sync / pnpm install if missing
  -h, --help          Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --api-port)
      API_PORT="$2"
      shift 2
      ;;
    --web-port)
      WEB_PORT="$2"
      shift 2
      ;;
    --auto-install)
      AUTO_INSTALL=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "[FAIL] Unknown option: $1" >&2
      usage
      exit 1
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
BACKEND_DIR="${PROJECT_ROOT}/backend"
FRONTEND_DIR="${PROJECT_ROOT}/frontend"
VENV_PYTHON="${BACKEND_DIR}/.venv/bin/python"

command -v uv >/dev/null 2>&1 || { echo "[FAIL] 'uv' not found in PATH." >&2; exit 1; }
command -v pnpm >/dev/null 2>&1 || { echo "[FAIL] 'pnpm' not found in PATH." >&2; exit 1; }

if [[ ! -x "${VENV_PYTHON}" ]]; then
  if [[ "${AUTO_INSTALL}" -eq 1 ]]; then
    echo "[INFO] Creating backend/.venv via 'uv sync'..."
    (cd "${BACKEND_DIR}" && uv sync)
  else
    echo "[FAIL] Missing backend/.venv. Run: cd backend && uv sync" >&2
    echo "       Or rerun with --auto-install." >&2
    exit 1
  fi
fi

if [[ ! -d "${FRONTEND_DIR}/node_modules" ]]; then
  if [[ "${AUTO_INSTALL}" -eq 1 ]]; then
    echo "[INFO] Installing frontend dependencies via 'pnpm install'..."
    (cd "${FRONTEND_DIR}" && pnpm install)
  else
    echo "[FAIL] Missing frontend/node_modules. Run: cd frontend && pnpm install" >&2
    echo "       Or rerun with --auto-install." >&2
    exit 1
  fi
fi

port_in_use() {
  local port="$1"
  "${VENV_PYTHON}" -c "import socket, sys; s = socket.socket(); res = s.connect_ex(('127.0.0.1', ${port})); s.close(); sys.exit(0 if res == 0 else 1)"
}

if port_in_use "${API_PORT}"; then
  echo "[FAIL] Port ${API_PORT} is already in use on 127.0.0.1." >&2
  exit 1
fi
if port_in_use "${WEB_PORT}"; then
  echo "[FAIL] Port ${WEB_PORT} is already in use on 127.0.0.1." >&2
  exit 1
fi

BACKEND_PID=""
FRONTEND_PID=""

cleanup() {
  trap - EXIT INT TERM
  echo ""
  echo "[INFO] Stopping WinQuant..."
  if [[ -n "${FRONTEND_PID}" ]] && kill -0 "${FRONTEND_PID}" 2>/dev/null; then
    kill -TERM "${FRONTEND_PID}" 2>/dev/null || true
  fi
  if [[ -n "${BACKEND_PID}" ]] && kill -0 "${BACKEND_PID}" 2>/dev/null; then
    kill -TERM "${BACKEND_PID}" 2>/dev/null || true
  fi
  wait "${FRONTEND_PID}" 2>/dev/null || true
  wait "${BACKEND_PID}" 2>/dev/null || true
  echo "[OK] WinQuant stopped."
}

trap cleanup EXIT INT TERM

echo "============================================================"
echo "  WinQuant - Local Dev Launcher (Linux/macOS)"
echo "============================================================"

export STUDIO_MODE="${STUDIO_MODE:-local}"
export STUDIO_API_HOST="127.0.0.1"
export STUDIO_API_PORT="${API_PORT}"

echo "[1/2] Starting FastAPI backend on http://127.0.0.1:${API_PORT} ..."
(cd "${BACKEND_DIR}" && exec "${VENV_PYTHON}" -m nt_studio.api.app) &
BACKEND_PID=$!

echo "[2/2] Starting Vite dev server on http://127.0.0.1:${WEB_PORT} ..."
(cd "${FRONTEND_DIR}" && exec pnpm exec vite --host 127.0.0.1 --port "${WEB_PORT}" --strictPort) &
FRONTEND_PID=$!

READY=0
for _ in $(seq 1 40); do
  if ! kill -0 "${BACKEND_PID}" 2>/dev/null; then
    echo "[FAIL] Backend exited unexpectedly during startup." >&2
    exit 1
  fi
  if "${VENV_PYTHON}" -c "import urllib.request, sys; r = urllib.request.urlopen('http://127.0.0.1:${API_PORT}/api/v1/system/status', timeout=1); sys.exit(0 if r.status == 200 else 1)" 2>/dev/null; then
    READY=1
    break
  fi
  sleep 0.5
done

echo ""
echo "============================================================"
if [[ "${READY}" -eq 1 ]]; then
  echo "  WinQuant is RUNNING (Local Mode)"
else
  echo "  Services started (backend still warming up...)"
fi
echo "------------------------------------------------------------"
echo "  Web UI (Vite HMR) : http://127.0.0.1:${WEB_PORT}"
echo "  FastAPI Backend   : http://127.0.0.1:${API_PORT}"
echo "  OpenAPI Docs      : http://127.0.0.1:${API_PORT}/docs"
echo "  Telemetry WS      : ws://127.0.0.1:${API_PORT}/ws/telemetry"
echo "------------------------------------------------------------"
echo "  Press Ctrl+C to stop both backend and frontend cleanly."
echo "============================================================"
echo ""

while kill -0 "${BACKEND_PID}" 2>/dev/null && kill -0 "${FRONTEND_PID}" 2>/dev/null; do
  sleep 0.5
done
