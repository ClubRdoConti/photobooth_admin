#!/usr/bin/env bash
# Installation de photobooth-admin sur le Raspberry Pi du photobooth.
# Usage : sudo ./install.sh
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Lance ce script avec sudo : sudo ./install.sh" >&2
    exit 1
fi

SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="/opt/photobooth-admin"
HELPER="/usr/local/sbin/photobooth-admin-helper"
SUDOERS="/etc/sudoers.d/photobooth-admin"
USER_NAME="${SUDO_USER:-pi}"

if ! [[ "$USER_NAME" =~ ^[a-z_][a-z0-9_-]*$ ]]; then
    echo "Utilisateur cible invalide : $USER_NAME" >&2
    exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
    echo "python3 est introuvable. Installe Raspberry Pi OS avec Python 3.10+." >&2
    exit 1
fi

if ! python3 -c 'import venv' >/dev/null 2>&1; then
    echo "Le module venv est absent. Installe-le : sudo apt install python3-venv" >&2
    exit 1
fi

echo "==> Installation de l'application dans $APP_DIR"
install -d -m 0755 "$APP_DIR"
if [[ ! -x "$APP_DIR/venv/bin/python" ]]; then
    python3 -m venv "$APP_DIR/venv"
fi
"$APP_DIR/venv/bin/pip" install --quiet --upgrade pip
"$APP_DIR/venv/bin/pip" install --quiet --upgrade "$SOURCE_DIR"
ln -sfn "$APP_DIR/venv/bin/photobooth-admin" /usr/local/bin/photobooth-admin

echo "==> Installation du helper privilégié"
install -d -m 0755 /usr/local/sbin
install -m 0755 -o root -g root "$SOURCE_DIR/helpers/photobooth-admin-helper" "$HELPER"

echo "==> Règle sudoers pour $USER_NAME"
cat > "$SUDOERS" <<EOF
# photobooth-admin : actions de maintenance whitelistées
$USER_NAME ALL=(root) NOPASSWD: $HELPER
EOF
chmod 0440 "$SUDOERS"
visudo -cf "$SUDOERS" >/dev/null

echo
echo "Installation terminée."
echo "  1. Connecte-toi en SSH : ssh $USER_NAME@<ip-du-pi>"
echo "  2. Lance : photobooth-admin"
echo "  3. Au premier lancement, la configuration est détectée puis écrite dans"
echo "     ~/.config/photobooth-admin/config.toml"
echo
echo "Vérification rapide sans interface : photobooth-admin --check"
