#!/usr/bin/env bash
# WinQuant - Upstream NautilusTrader Upgrade & Compatibility Verifier (Linux / macOS)
#
# Steps:
#   1. Optionally sync a local upstream nautilus_trader git checkout (--upstream-repo <path>).
#   2. Upgrade nautilus-trader in backend via uv lock --upgrade-package & uv sync (skipped on --dry-run).
#   3. Run uv run pytest tests/contract/test_upstream_compat.py -v and print GREEN/RED report.

set -euo pipefail

DRY_RUN=0
UPSTREAM_REPO=""
REMOTE="origin"
BRANCH="develop"

usage() {
  cat <<'EOF'
Usage: ./scripts/sync_upstream.sh [OPTIONS]

Options:
  --dry-run                Run contract tests without mutating uv.lock or .venv
  --upstream-repo <path>   Optional local upstream nautilus_trader checkout to check/pull
  --remote <name>          Upstream git remote name (default: origin)
  --branch <name>          Upstream git branch name (default: develop)
  -h, --help               Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --upstream-repo)
      UPSTREAM_REPO="$2"
      shift 2
      ;;
    --remote)
      REMOTE="$2"
      shift 2
      ;;
    --branch)
      BRANCH="$2"
      shift 2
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

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
CYAN='\033[0;36m'
NC='\033[0m'

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
BACKEND_DIR="${PROJECT_ROOT}/backend"

command -v uv >/dev/null 2>&1 || { echo -e "${RED}[FAIL] 'uv' not found in PATH.${NC}" >&2; exit 1; }

get_nautilus_version() {
  local py="${BACKEND_DIR}/.venv/bin/python"
  if [[ -x "${py}" ]]; then
    "${py}" -c "import nautilus_trader; print(nautilus_trader.__version__)" 2>/dev/null || echo "unknown"
  else
    echo "not-installed"
  fi
}

echo ""
echo -e "${CYAN}============================================================${NC}"
if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo -e "${YELLOW}  WinQuant - Upstream NautilusTrader Compat Check [DRY-RUN]${NC}"
else
  echo -e "${CYAN}  WinQuant - Upstream NautilusTrader Upgrade & Compat Check${NC}"
fi
echo -e "${CYAN}============================================================${NC}"
echo "Project Root : ${PROJECT_ROOT}"
echo "Backend Dir  : ${BACKEND_DIR}"
echo ""

HEAD_BEFORE="standalone"
HEAD_AFTER="standalone"

if [[ -n "${UPSTREAM_REPO}" ]]; then
  command -v git >/dev/null 2>&1 || { echo -e "${RED}[FAIL] 'git' not found in PATH.${NC}" >&2; exit 1; }
  echo -e "${CYAN}[Step 1/3] Checking optional upstream checkout (${UPSTREAM_REPO})...${NC}"
  DIRTY="$(git -C "${UPSTREAM_REPO}" status --porcelain)"
  if [[ -n "${DIRTY}" ]]; then
    echo -e "${RED}[FAIL] Upstream repository has uncommitted changes!${NC}" >&2
    exit 1
  fi
  HEAD_BEFORE="$(git -C "${UPSTREAM_REPO}" rev-parse --short HEAD)"
  HEAD_AFTER="${HEAD_BEFORE}"
  if [[ "${DRY_RUN}" -eq 0 ]]; then
    git -C "${UPSTREAM_REPO}" fetch "${REMOTE}"
    git -C "${UPSTREAM_REPO}" pull --ff-only "${REMOTE}" "${BRANCH}"
    HEAD_AFTER="$(git -C "${UPSTREAM_REPO}" rev-parse --short HEAD)"
    echo -e "${GREEN}[OK]   Upstream HEAD: ${HEAD_BEFORE} -> ${HEAD_AFTER}${NC}"
  fi
else
  echo "[Step 1/3] Standalone mode (skipping local upstream git checkout)."
fi
echo ""

echo -e "${CYAN}[Step 2/3] Checking / upgrading nautilus-trader in backend...${NC}"
NT_BEFORE="$(get_nautilus_version)"
NT_AFTER="${NT_BEFORE}"

if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo -e "${YELLOW}[DRY-RUN] Installed nautilus-trader: ${NT_BEFORE}${NC}"
  echo -e "${YELLOW}[DRY-RUN] Would run: cd backend && uv lock --upgrade-package nautilus-trader && uv sync${NC}"
else
  (
    cd "${BACKEND_DIR}"
    uv lock --upgrade-package nautilus-trader
    uv sync
  )
  NT_AFTER="$(get_nautilus_version)"
  echo -e "${GREEN}[OK]   nautilus-trader version: ${NT_BEFORE} -> ${NT_AFTER}${NC}"
fi
echo ""

echo -e "${CYAN}[Step 3/3] Running upstream contract compatibility suite...${NC}"
CONTRACT_TEST="${BACKEND_DIR}/tests/contract/test_upstream_compat.py"
if [[ ! -f "${CONTRACT_TEST}" ]]; then
  echo -e "${RED}[FAIL] Contract test file not found: ${CONTRACT_TEST}${NC}" >&2
  exit 1
fi

TMP_OUT="$(mktemp)"
trap 'rm -f "${TMP_OUT}"' EXIT

set +e
(cd "${BACKEND_DIR}" && uv run pytest tests/contract/test_upstream_compat.py -v) | tee "${TMP_OUT}"
PYTEST_EXIT=${PIPESTATUS[0]}
set -e

MODE_LABEL="LIVE SYNC"
if [[ "${DRY_RUN}" -eq 1 ]]; then
  MODE_LABEL="DRY-RUN"
fi

echo ""
if [[ "${PYTEST_EXIT}" -eq 0 ]]; then
  echo -e "${GREEN}============================================================${NC}"
  echo -e "${GREEN}  COMPATIBILITY REPORT: GREEN (ALL CONTRACT TESTS PASSED)${NC}"
  echo -e "${GREEN}============================================================${NC}"
  echo -e "${GREEN}  Mode            : ${MODE_LABEL}${NC}"
  echo -e "${GREEN}  Upstream Git    : ${HEAD_BEFORE} -> ${HEAD_AFTER}${NC}"
  echo -e "${GREEN}  nautilus-trader : ${NT_BEFORE} -> ${NT_AFTER}${NC}"
  echo -e "${GREEN}  Compat Facade   : backend/src/nt_studio/compat/nautilus.py is 100% compatible.${NC}"
  echo -e "${GREEN}============================================================${NC}"
  exit 0
else
  echo -e "${RED}============================================================${NC}"
  echo -e "${RED}  COMPATIBILITY REPORT: RED (UPSTREAM BREAKING API CHANGE)${NC}"
  echo -e "${RED}============================================================${NC}"
  echo -e "${RED}  Mode            : ${MODE_LABEL}${NC}"
  echo -e "${RED}  Upstream Git    : ${HEAD_BEFORE} -> ${HEAD_AFTER}${NC}"
  echo -e "${RED}  nautilus-trader : ${NT_BEFORE} -> ${NT_AFTER}${NC}"
  FAILED_LINES="$(grep -E '^FAILED ' "${TMP_OUT}" || true)"
  if [[ -n "${FAILED_LINES}" ]]; then
    echo -e "${RED}  Failing Contract Checks:${NC}"
    printf '%s\n' "${FAILED_LINES}" | sed 's/^/    - /'
  fi
  echo ""
  echo -e "${YELLOW}  NEXT ACTION:${NC}"
  echo -e "${YELLOW}    Update ONLY backend/src/nt_studio/compat/{nautilus.py,capabilities.py}${NC}"
  echo -e "${RED}============================================================${NC}"
  exit "${PYTEST_EXIT}"
fi
