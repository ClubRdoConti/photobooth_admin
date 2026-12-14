#!/usr/bin/env bash
# Lance la TUI sur le Pi avec un tunnel permettant de télécharger les archives.
set -euo pipefail

if [[ $# -lt 1 ]]; then
    echo "Usage : $0 utilisateur@adresse-du-pi|alias-ssh" >&2
    exit 2
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/connect.py" "$@"
