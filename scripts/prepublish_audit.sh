#!/usr/bin/env bash
# Gate before push/live: static + browser smoke tests. Exit non-zero = DO NOT publish.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "========================================"
echo " URDA pre-publish audit"
echo "========================================"

python3 scripts/static_audit.py

if [[ "${SKIP_BROWSER_AUDIT:-}" == "1" ]]; then
  echo "SKIP_BROWSER_AUDIT=1 — browser smoke skipped"
  exit 0
fi

if [[ ! -d node_modules/puppeteer-core ]]; then
  echo "Installing puppeteer-core for browser audit..."
  npm install --no-save --no-package-lock puppeteer-core@23 >/dev/null
fi

node scripts/browser_audit.mjs

python3 scripts/save_good_version.py

echo "========================================"
echo " ALL AUDITS PASSED — safe to publish"
echo "========================================"
