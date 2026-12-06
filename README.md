# Monitor de Cotações M2M

Projeto final de M2M. Um programa Python atua como **gateway**: ele consulta uma API pública de cotações, guarda o histórico em um banco **SQLite** e conversa com um **painel web** por meio do broker **EMQX (MQTT)**. A comunicação vai nos dois sentidos: o gateway envia as cotações e os alertas para o painel, e o painel envia comandos para o gateway.

## Arquitetura

```
 AwesomeAPI (HTTP)                       Broker EMQX                       Navegador
 economia.awesomeapi.com.br             broker.emqx.io                    index.html
        │                         ┌─────────────────────┐                      │
        │  GET a cada N seg.      │                     │   WebSocket (8084)   │
        ▼                         │   tópicos MQTT      │◄────────────────────►│
 ┌──────────────┐  MQTT (1883)    │   m2m-cotacoes/...  │                      │
 │ projeto.py   │◄───────────────►│                     │                      │
 │  (gateway)   │                 └─────────────────────┘                      │
 └──────┬───────┘                                                              │
        │                                                      python -m http.server 8000
        ▼                                                      (serve o index.html)
   cotacoes.db (SQLite)
```

| Componente | Papel |
|---|---|
| `projeto.py` | Consulta a API, grava no SQLite, publica as cotações, verifica os alertas e executa os comandos recebidos. Ao iniciar, baixa o histórico diário dos últimos **2 anos** |
| `index.html` | Painel com cotações ao vivo, gráfico do histórico (ao vivo, 1 mês, 6 meses, 1 ano ou 2 anos), conversor, alertas, controles e log das mensagens MQTT |
| EMQX (`broker.emqx.io`) | Broker público que repassa as mensagens entre o Python e o navegador |
| AwesomeAPI | API pública e gratuita, sem chave, com cotações de Dólar, Euro, Bitcoin e Ethereum em reais |
| `cotacoes.db` | Banco SQLite criado automaticamente, com as tabelas `cotacoes` (leituras ao vivo), `historico_diario` (um valor por dia, 2 anos) e `alertas` |

## Tópicos MQTT

Todos os tópicos começam com o prefixo `m2m-cotacoes/a7f3k9`. Como o broker é público, o prefixo evita misturar estas mensagens com as de outras pessoas.

| Tópico | Direção | Conteúdo |
|---|---|---|
| `.../cotacoes` | Python → Web | Leitura mais recente das 4 moedas |
| `.../status` | Python → Web | Gateway online ou offline e intervalo atual (com Last Will) |
| `.../historico` | Python → Web | Pontos do SQLite de uma moeda no período pedido (`ao_vivo`, `30`, `180`, `365` ou `730` dias) |
| `.../alertas/lista` | Python → Web | Lista de alertas, ativos e disparados |
| `.../alertas/disparo` | Python → Web | Aviso de que um alerta disparou |
| `.../comandos` | Web → Python | `sincronizar`, `historico`, `criar_alerta`, `remover_alerta`, `intervalo`, `atualizar` |

## Como executar

Pré-requisito: Python 3.9 ou mais recente e acesso à internet.

```bash
pip install -r requirements.txt
```

### Com um clique (mais fácil)

Abra o arquivo **`iniciar.py`** no VS Code e clique no botão **▶ (Run Python File)** no canto superior direito. Ou, no terminal:

```bash
python iniciar.py
```

Esse script sobe o gateway e o servidor web e abre o navegador. `Ctrl+C` no terminal encerra tudo.

### Pelo VS Code com F5

Para isso, a **pasta do projeto** precisa estar aberta como raiz (*Arquivo → Abrir Pasta…* → `20261206-Projeto-Final-M2M`). Se a pasta aberta for uma pasta acima dela, o VS Code não encontra o `.vscode/launch.json`. Depois, use **uma** das opções:

- **F5**: na aba *Executar e Depurar* (`Ctrl+Shift+D`), escolha **"Projeto completo (gateway + painel)"** e pressione F5. O gateway e o servidor web sobem juntos, e o navegador abre em `http://localhost:8000`. O botão ⏹ encerra os dois.
- **Tarefa**: `Ctrl+Shift+B` (ou `Ctrl+Shift+P` → *Tasks: Run Task* → **"Iniciar projeto"**). Abre um terminal para cada processo e o navegador. Para instalar as dependências, use a tarefa **"Instalar dependências"**.

A opção F5 precisa da extensão **Python** da Microsoft instalada.

### Pelo terminal

Abra **dois terminais** dentro da pasta do projeto.

**Terminal 1: gateway**
```bash
python projeto.py
```

**Terminal 2: servidor do painel**
```bash
python -m http.server 8000
```

Depois, abra **http://localhost:8000** no navegador.

Para encerrar, use `Ctrl+C` nos dois terminais.

### Na nuvem (AWS EC2)

Veja o passo a passo em **[deploy/AWS.md](deploy/AWS.md)**. Depois de clonar o repositório na instância, um único comando (`bash deploy/instalar_aws.sh`) instala e deixa tudo rodando.

## Roteiro de demonstração (cerca de 5 minutos)

1. **Arquitetura.** Mostre a tabela acima e explique que o Python e o navegador nunca falam diretamente: tudo passa pelo broker MQTT.
2. **Dados ao vivo.** Com o painel aberto, as cotações chegam sozinhas. O Bitcoin e o Ethereum mudam a todo momento, inclusive no fim de semana. Mostre o **log de mensagens MQTT** no canto inferior.
3. **Banco de dados.** Clique em outra moeda ou troque o período do gráfico (*Ao vivo, 1M, 6M, 1A, 2A*): o painel pede o histórico por MQTT, e o Python responde com os dados do SQLite. Em **2A** aparecem 2 anos de cotações diárias, com a variação, a mínima e a máxima do período.
4. **Comando Web → Python.** Mude o intervalo para 15 segundos ou clique em "Atualizar agora". O terminal do Python mostra o comando recebido.
5. **Alerta.** Crie um alerta para o Bitcoin com um valor próximo ao atual (por exemplo, "Subir acima de" alguns reais abaixo da cotação). Na leitura seguinte o alerta dispara e aparece um aviso na tela.
6. **Last Will.** Feche o `projeto.py` com `Ctrl+C`. O indicador "Gateway Python" fica vermelho (offline). Ao rodar de novo, ele volta a ficar verde.

## Observações

- Só deve haver **um gateway rodando por vez** (no PC *ou* na AWS). Se houver dois, o painel usa um e mostra o aviso **"⚠ 2 gateways ativos"**.
- Se a AwesomeAPI limitar as requisições (erro 429), o gateway pausa sozinho e tenta de novo. Uma [chave gratuita da AwesomeAPI](https://docs.awesomeapi.com.br/instrucoes-api-key), salva em `chave_api.txt`, aumenta o limite.
- Na **primeira execução**, o gateway leva cerca de 30 segundos para baixar o histórico de 2 anos. Enquanto isso, o painel já funciona normalmente, e o gráfico se atualiza sozinho quando o download termina. Nas execuções seguintes, ele baixa só os dias que faltam.

- O broker público `broker.emqx.io` **não guarda mensagens retidas**. Por isso, ao abrir, o painel envia o comando `sincronizar`, e o gateway responde com o estado atual.
- As cotações de moedas tradicionais (Dólar e Euro) só mudam em dias úteis. Para demonstrar variações, use o Bitcoin ou o Ethereum.
- Se a API retornar erro (limite de requisições ou falta de internet), o painel mostra "erro na API" e o gateway tenta de novo no ciclo seguinte.
- Para ver o banco diretamente: `python -c "import sqlite3; print(sqlite3.connect('cotacoes.db').execute('select * from cotacoes order by id desc limit 5').fetchall())"`
