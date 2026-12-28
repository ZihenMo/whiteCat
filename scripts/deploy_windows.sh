#!/usr/bin/env bash
set -euo pipefail

# Sync BaiMao source code from macOS workspace to Windows PC via SSH (default host: winpc)
SSH_HOST="${1:-winpc}"
REMOTE_DIR="${2:-C:/Users/Mozihen/AiBot}"

echo "Syncing AiBot to ${SSH_HOST}:${REMOTE_DIR} ..."
ssh "${SSH_HOST}" "New-Item -ItemType Directory -Force -Path '${REMOTE_DIR}' | Out-Null"

COPYFILE_DISABLE=1 tar \
  --exclude='.git' \
  --exclude='.venv' \
  --exclude='__pycache__' \
  --exclude='.pytest_cache' \
  --exclude='data' \
  --exclude='models' \
  --exclude='certs' \
  --exclude='config.yaml' \
  -czf - . | ssh "${SSH_HOST}" "tar -xzf - -C '${REMOTE_DIR}'"

if [ -d "data/assets/sfx" ]; then
  echo "Syncing local animal SFX assets ..."
  COPYFILE_DISABLE=1 tar -czf - data/assets/sfx | ssh "${SSH_HOST}" "tar -xzf - -C '${REMOTE_DIR}'"
fi

echo "Sync complete!"
