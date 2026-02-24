#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
BRANCH="${BRANCH:-main}"

cd "${REPO_DIR}"

if [[ ! -d .git ]]; then
  echo "[ERROR] ${REPO_DIR} is not a git repository"
  exit 1
fi

if [[ ! -f .env ]]; then
  echo "[ERROR] .env is missing. Copy .env.production.example to .env and fill values."
  exit 1
fi

git fetch origin "${BRANCH}"
git checkout "${BRANCH}"
git pull --ff-only origin "${BRANCH}"

docker compose build --pull
docker compose up -d --remove-orphans
docker image prune -f

docker compose ps
echo "[OK] deploy complete"
