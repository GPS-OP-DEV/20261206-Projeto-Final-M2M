#!/usr/bin/env bash
# ============================================================================
# Instala o projeto em uma instância Linux da AWS (Ubuntu ou Amazon Linux).
#
# Uso (dentro da pasta clonada):   bash deploy/instalar_aws.sh
#
# O que ele faz:
#   1. Instala Python 3 + venv
#   2. Cria um ambiente virtual (.venv) e instala o paho-mqtt
#   3. Cria dois serviços do systemd, que iniciam sozinhos com a máquina:
#        m2m-gateway  -> python projeto.py
#        m2m-web      -> python -m http.server 8000
#   4. Mostra o endereço para abrir no navegador
#
# Pode ser executado de novo sem problemas (por exemplo, depois de um git pull).
# ============================================================================
set -euo pipefail

PORTA=8000
PASTA="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
USUARIO="$(id -un)"
SITE="$PASTA/.site"   # pasta servida na web: contém SÓ o index.html

echo ">> Projeto em: $PASTA (usuário: $USUARIO)"

# 1. Dependências do sistema ---------------------------------------------------
if command -v apt-get >/dev/null; then
  sudo apt-get update -y
  sudo apt-get install -y python3 python3-venv python3-pip git
elif command -v dnf >/dev/null; then
  sudo dnf install -y python3 python3-pip git
else
  echo "Sistema não reconhecido: instale python3 e python3-venv manualmente." >&2
  exit 1
fi

# 2. Ambiente virtual -----------------------------------------------------------
python3 -m venv "$PASTA/.venv"
"$PASTA/.venv/bin/pip" install --upgrade pip >/dev/null
"$PASTA/.venv/bin/pip" install -r "$PASTA/requirements.txt"

# 3. Pasta pública -----------------------------------------------------------------
# Servir a pasta do projeto inteira exporia o .git e o banco de dados.
# Por isso, servimos uma pasta com apenas um link para o index.html.
mkdir -p "$SITE"
ln -sf "$PASTA/index.html" "$SITE/index.html"

# 4. Serviços systemd --------------------------------------------------------------
sudo tee /etc/systemd/system/m2m-gateway.service >/dev/null <<EOF
[Unit]
Description=Projeto M2M - gateway de cotacoes (projeto.py)
After=network-online.target
Wants=network-online.target

[Service]
User=$USUARIO
WorkingDirectory=$PASTA
ExecStart=$PASTA/.venv/bin/python -u projeto.py
Environment=PYTHONIOENCODING=utf-8
Environment=TZ=America/Sao_Paulo
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo tee /etc/systemd/system/m2m-web.service >/dev/null <<EOF
[Unit]
Description=Projeto M2M - painel web (http.server $PORTA)
After=network-online.target

[Service]
User=$USUARIO
WorkingDirectory=$SITE
ExecStart=$PASTA/.venv/bin/python -m http.server $PORTA
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable m2m-gateway m2m-web >/dev/null
sudo systemctl restart m2m-gateway m2m-web

# 5. Resultado ---------------------------------------------------------------------
sleep 3
TOKEN=$(curl -s -m 2 -X PUT "http://169.254.169.254/latest/api/token" \
  -H "X-aws-ec2-metadata-token-ttl-seconds: 60" || true)
IP=$(curl -s -m 2 -H "X-aws-ec2-metadata-token: $TOKEN" \
  http://169.254.169.254/latest/meta-data/public-ipv4 || true)

echo
echo "================================================================"
systemctl is-active --quiet m2m-gateway && echo " Gateway:      rodando" || echo " Gateway:      ERRO (veja: journalctl -u m2m-gateway -n 30)"
systemctl is-active --quiet m2m-web     && echo " Servidor web: rodando" || echo " Servidor web: ERRO (veja: journalctl -u m2m-web -n 30)"
echo
echo " Abra no navegador:  http://${IP:-IP-PUBLICO-DA-INSTANCIA}:$PORTA"
echo " (a porta $PORTA precisa estar liberada no Security Group)"
echo "================================================================"
