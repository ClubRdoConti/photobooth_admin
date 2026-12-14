#!/usr/bin/env bash
# Copie le projet sur le Pi puis lance l'installation.
# Usage : ./deploy.sh pi@192.168.0.118
set -euo pipefail

TARGET="${1:-}"
if [[ -z "$TARGET" ]]; then
    echo "Usage : $0 utilisateur@adresse-du-pi" >&2
    exit 2
fi

SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "==> Copie vers $TARGET:~/photobooth-admin"
rsync -av \
    --exclude '.venv' \
    --exclude '.git' \
    --exclude '__pycache__' \
    --exclude '.pytest_cache' \
    --exclude '.ruff_cache' \
    --exclude '*.egg-info' \
    "$SOURCE_DIR/" "$TARGET:~/photobooth-admin/"

echo "==> Installation sur le Pi"
ssh -t "$TARGET" "cd ~/photobooth-admin && sudo ./install.sh"
