#!/usr/bin/env bash
# Baixa a versão mais recente do GitHub e reinicia os serviços.
# Uso (dentro da pasta clonada):   bash deploy/atualizar_aws.sh
set -euo pipefail

PASTA="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PASTA"

git pull
.venv/bin/pip install -r requirements.txt >/dev/null
sudo systemctl restart m2m-gateway m2m-web
echo "Atualizado e reiniciado."
systemctl --no-pager --lines=0 status m2m-gateway m2m-web | grep -E "●|Active:"
