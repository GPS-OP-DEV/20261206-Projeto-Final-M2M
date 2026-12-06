#!/usr/bin/env bash
# Baixa a versão mais recente do GitHub e reaplica a instalação
# (dependências e serviços), reiniciando o gateway e o servidor web.
# Uso (dentro da pasta clonada):   bash deploy/atualizar_aws.sh
set -euo pipefail

PASTA="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PASTA"

git pull
bash deploy/instalar_aws.sh
