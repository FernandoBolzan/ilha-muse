#!/usr/bin/env bash
# Instala no perfil atual, sem parear dispositivos ou iniciar serviços.
set -euo pipefail
cd "$(dirname "$0")"
if (( EUID == 0 )); then
    echo 'Execute como usuário da sessão COSMIC, sem sudo.' >&2
    exit 1
fi

base="$HOME/.local/share/ilha-muse"
bin="$HOME/.local/bin"
config="${XDG_CONFIG_HOME:-$HOME/.config}"
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"

cargo build --locked --release
python3 -m venv "$base/venv"
"$base/venv/bin/python" -m pip install -r ponte/requirements.txt

install -Dm755 "${CARGO_TARGET_DIR:-target}/release/cosmic-applet-muse" "$bin/cosmic-applet-muse"
install -Dm755 packaging/ilha-muse "$bin/ilha-muse"
install -Dm644 -t "$base/ponte" ponte/muse_ponte.py ponte/voz_local.py ponte/liberar-voz.sh
install -Dm644 packaging/muse-ponte.service "$config/systemd/user/muse-ponte.service"
install -d "$apps"
desktop=com.greenhub.CosmicAppletMuse.desktop
while IFS= read -r line; do
    if [[ $line == Exec=* ]]; then
        printf 'Exec="%s/cosmic-applet-muse"\n' "$bin"
    else
        printf '%s\n' "$line"
    fi
done < "packaging/$desktop" > "$apps/$desktop"

echo 'Arquivos instalados. Siga o README para ativar a ponte e adicionar a Ilha ao painel.'
