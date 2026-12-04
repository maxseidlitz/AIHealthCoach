#!/usr/bin/env bash
# Quality gate for the Baseline loop (docs/LOOP.md §4).
# Runs every check that applies to the current state of the repo; exits non-zero on the first failure.
set -euo pipefail
cd "$(dirname "$0")/.."

step() { printf '\n== %s\n' "$1"; }

step "secret scan"
if git ls-files --error-unmatch .env >/dev/null 2>&1 || git ls-files | grep -E '(^|/)\.env$' >/dev/null; then
  echo ".env is tracked"; exit 1
fi
if git grep -nE '(sk-ant-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|ghp_[A-Za-z0-9]{30,})' -- . ':!scripts/gate.sh'; then
  echo "possible secret committed"; exit 1
fi

step "workflow actions pinned to SHAs"
# Every `uses:` of a remote action needs a 40-character commit SHA (local ./ actions are exempt).
unpinned=$(grep -rnE '^\s*-?\s*uses:' .github 2>/dev/null | grep -vE 'uses:\s*\./' | grep -vE 'uses:\s*[^@[:space:]]+@[0-9a-f]{40}(\s|$)' || true)
if [ -n "$unpinned" ]; then
  echo "actions not pinned to a commit SHA:"; echo "$unpinned"; exit 1
fi

if [ -d server ]; then
  cd server
  run() { if command -v uv >/dev/null; then uv run --frozen "$@"; else "$@"; fi; }
  step "ruff"
  run ruff check .
  run ruff format --check .
  step "mypy"
  run mypy
  step "pytest"
  run pytest -q
  cd ..
fi

if [ -f web/package.json ]; then
  cd web
  step "tsc"
  npx --no-install tsc --noEmit
  step "vitest"
  npx --no-install vitest run
  step "vite build"
  npx --no-install vite build
  cd ..
fi

if [ -f deploy/docker-compose.yml ] && command -v docker >/dev/null; then
  step "compose config"
  docker compose -f deploy/docker-compose.yml config -q
fi

if [ -d ios/BaselineSync/Core ]; then
  step "swift tests (BaselineCore)"
  if command -v swift >/dev/null; then
    (cd ios/BaselineSync/Core && swift test)
  elif command -v docker >/dev/null && docker image inspect swift:6.0-noble >/dev/null 2>&1; then
    docker run --rm -v "$PWD/ios/BaselineSync/Core:/work" -w /work swift:6.0-noble swift test
  else
    echo "swift tests skipped (neither swift nor docker image swift:6.0-noble available)"
  fi
fi

printf '\nGATE: GREEN\n'
