#!/usr/bin/env bash
# Deixa a ponte da ilha (que roda como seu usuário, para usar seu microfone e sua caixa de som)
# ler o pareamento do Muse, que o instalador guarda em /var/lib/musegadget só para o root.
#
# O serviço do Muse regrava o pareamento com permissão 600 toda vez que renova o token, o que
# apaga a liberação. Por isso este script também instala um vigia do systemd que a refaz
# sempre que o arquivo muda.
#
# Libera só leitura de pairing.json e identity.json, e só para o usuário indicado.
# Desfazer: sudo bash liberar-voz.sh --desfazer
set -euo pipefail

USUARIO="${SUDO_USER:-}"
PASTA=/var/lib/musegadget
ARQUIVOS=("$PASTA/pairing.json" "$PASTA/identity.json")
UNIDADE=/etc/systemd/system/muse-voz-acl

[ "$(id -u)" -eq 0 ] || { echo "Rode com sudo: sudo bash $0"; exit 1; }
[ -n "$USUARIO" ] && [ "$USUARIO" != root ] || { echo "Rode com sudo a partir do seu usuário, não como root direto."; exit 1; }
[ -d "$PASTA" ] || { echo "$PASTA não existe: o SDK do Muse não está instalado."; exit 1; }

if [ "${1:-}" = "--desfazer" ]; then
    systemctl disable --now muse-voz-acl.path 2>/dev/null || true
    rm -f "$UNIDADE.path" "$UNIDADE.service"
    systemctl daemon-reload
    setfacl -x "u:$USUARIO" "$PASTA" "${ARQUIVOS[@]}" 2>/dev/null || true
    echo "==> Liberação removida."
    exit 0
fi

cat > "$UNIDADE.service" <<UNIT
[Unit]
Description=Libera a leitura do pareamento do Muse para a ponte da ilha ($USUARIO)

[Service]
Type=oneshot
ExecStart=/usr/bin/setfacl -m u:$USUARIO:x $PASTA
ExecStart=-/usr/bin/setfacl -m u:$USUARIO:r ${ARQUIVOS[0]}
ExecStart=-/usr/bin/setfacl -m u:$USUARIO:r ${ARQUIVOS[1]}
UNIT

cat > "$UNIDADE.path" <<UNIT
[Unit]
Description=Refaz a liberação quando o Muse regrava o pareamento

[Path]
PathChanged=${ARQUIVOS[0]}
PathChanged=${ARQUIVOS[1]}
Unit=muse-voz-acl.service

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable --now muse-voz-acl.path
systemctl start muse-voz-acl.service
echo "==> Pronto: $USUARIO pode ler o pareamento do Muse."
getfacl -p "${ARQUIVOS[0]}" 2>/dev/null | grep "user:$USUARIO" || echo "aviso: a liberação não apareceu em ${ARQUIVOS[0]}"
