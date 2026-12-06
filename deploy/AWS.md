# Hospedando o projeto na AWS (EC2)

Ao final deste guia, o painel estará acessível de qualquer lugar em `http://IP-DA-INSTANCIA:8000`, e o gateway Python ficará rodando 24h na nuvem. Os dois processos voltam sozinhos se a máquina reiniciar.

Tempo estimado: **15 minutos**.

```
Seu navegador ──http:8000──► EC2 (http.server)  →  entrega o index.html
       │
       └────wss:8084────► broker.emqx.io ◄────mqtt:1883──── EC2 (projeto.py) ──► AwesomeAPI
                                                                    │
                                                               cotacoes.db
```

---

## Passo 0: Publicar o repositório no GitHub

O repositório precisa estar no GitHub para a instância conseguir cloná-lo.

**Pelo GitHub Desktop:** abra o repositório e clique em **Publish repository**. Desmarque **"Keep this code private"** para que o `git clone` funcione sem senha. Se preferir deixá-lo privado, veja a seção [Repositório privado](#repositório-privado).

Anote a URL do repositório, por exemplo `https://github.com/SEU-USUARIO/20261206-Projeto-Final-M2M`.

---

## Passo 1: Criar a instância EC2

1. Entre no [Console da AWS](https://console.aws.amazon.com/) e abra o serviço **EC2**.
2. Confira a região no canto superior direito (por exemplo, *São Paulo, sa-east-1*).
3. Clique em **Launch instance** (Executar instância) e preencha:

| Campo | Valor |
|---|---|
| **Name** | `projeto-m2m` |
| **AMI** | **Ubuntu Server 24.04 LTS** (marcado como *Free tier eligible*) |
| **Instance type** | `t2.micro` ou `t3.micro` (*Free tier eligible*) |
| **Key pair** | *Create new key pair* → nome `projeto-m2m` → formato `.pem` → **guarde o arquivo baixado** |

4. Em **Network settings**, clique em **Edit** e configure o **Security group**:

| Regra | Tipo | Porta | Origem (Source) | Para quê |
|---|---|---|---|---|
| 1 | SSH | 22 | `0.0.0.0/0` (Anywhere) | Acessar o terminal da máquina |
| 2 | **Custom TCP** | **8000** | `0.0.0.0/0` (Anywhere) | Abrir o painel no navegador |

   Para criar a regra 2, clique em **Add security group rule**.

5. Mantenha o armazenamento padrão (8 GB) e clique em **Launch instance**.
6. Volte à lista de instâncias e espere o **Instance state** ficar *Running*. Anote o **Public IPv4 address**.

---

## Passo 2: Abrir o terminal da instância

**Opção A: pelo navegador (mais simples).** Selecione a instância → botão **Connect** → aba **EC2 Instance Connect** → **Connect**. Um terminal Linux abre em uma nova aba.

**Opção B: pelo PowerShell do Windows**, na pasta onde está o arquivo `.pem`:

```powershell
ssh -i projeto-m2m.pem ubuntu@IP-PUBLICO
```

Na primeira conexão, responda `yes`.

---

## Passo 3: Clonar e instalar

No terminal da instância, execute os três comandos abaixo, trocando `SEU-USUARIO` pelo seu usuário do GitHub:

```bash
git clone https://github.com/SEU-USUARIO/20261206-Projeto-Final-M2M.git
cd 20261206-Projeto-Final-M2M
bash deploy/instalar_aws.sh
```

O script `instalar_aws.sh` faz o seguinte:

1. instala o Python 3 e o `venv`;
2. cria o ambiente virtual `.venv` e instala o `paho-mqtt`;
3. cria dois serviços que iniciam sozinhos com a máquina:
   - `m2m-gateway`, que executa o `projeto.py`;
   - `m2m-web`, que executa o `python -m http.server 8000`;
4. mostra o endereço do painel.

No final, aparece algo assim:

```
================================================================
 Gateway:      rodando
 Servidor web: rodando

 Abra no navegador:  http://18.231.XX.XX:8000
================================================================
```

---

## Passo 4: Abrir o painel

No navegador, acesse **`http://IP-PUBLICO:8000`**. Digite o `http://` explicitamente: alguns navegadores tentam `https://` e falham.

Os indicadores "Broker" e "Gateway Python" devem ficar verdes em poucos segundos. Na primeira execução, o gráfico de 2 anos leva cerca de 30 segundos para aparecer, porque o gateway ainda está baixando o histórico.

> **Importante:** com o gateway rodando na AWS, **não execute o `projeto.py` no seu PC ao mesmo tempo.** Os dois usam os mesmos tópicos MQTT. Cada comando seria respondido em dobro, e cada um teria seu próprio banco e seus próprios alertas. Para mostrar localmente, pare o serviço na AWS (`sudo systemctl stop m2m-gateway`).

---

## Comandos úteis (no terminal da instância)

| Para… | Comando |
|---|---|
| Ver se está rodando | `systemctl status m2m-gateway m2m-web` |
| Ver o log do gateway ao vivo | `journalctl -u m2m-gateway -f` (`Ctrl+C` para sair) |
| Reiniciar | `sudo systemctl restart m2m-gateway m2m-web` |
| Parar | `sudo systemctl stop m2m-gateway m2m-web` |
| Iniciar de novo | `sudo systemctl start m2m-gateway m2m-web` |
| Atualizar após um `git push` | `cd ~/20261206-Projeto-Final-M2M && bash deploy/atualizar_aws.sh` |
| Ver as últimas cotações no banco | `cd ~/20261206-Projeto-Final-M2M && .venv/bin/python -c "import sqlite3; [print(r) for r in sqlite3.connect('cotacoes.db').execute('select moeda, valor, registrado_em from cotacoes order by id desc limit 8')]"` |

---

## Custos e cuidados

- `t2.micro` e `t3.micro` entram no **nível gratuito** da AWS (750 horas por mês para contas elegíveis). Confira em *Billing → Free Tier*.
- Depois da apresentação, **pare** a instância (*Instance state → Stop*) ou **encerre-a** (*Terminate*) para não gerar custos.
- **O IP público muda** sempre que a instância é parada e iniciada de novo. Os serviços voltam sozinhos, mas o endereço do painel será outro: confira o novo IP no console. Para ter um IP fixo, associe um *Elastic IP* (atenção: ele gera cobrança enquanto não estiver em uso).
- Por segurança, o servidor web publica **somente o `index.html`** (pela pasta `.site/`). O `.git` e o banco `cotacoes.db` não ficam expostos.

---

## Problemas comuns

| Sintoma | Causa provável e solução |
|---|---|
| A página não abre / *timeout* | A porta 8000 não está liberada no Security Group (Passo 1.4), ou o endereço foi digitado com `https://` |
| Página abre, "Gateway Python" fica cinza ou vermelho | Veja o log: `journalctl -u m2m-gateway -n 30` |
| "Gateway: erro na API" | A AwesomeAPI pode ter recusado a requisição (limite de uso). Aumente o intervalo no painel para 1 ou 2 minutos |
| `git clone` pede usuário e senha | O repositório está privado; veja a seção abaixo |
| `bash: deploy/instalar_aws.sh: No such file` | Você não está dentro da pasta clonada; rode `cd 20261206-Projeto-Final-M2M` |

### Repositório privado

O GitHub não aceita a senha da conta no `git clone`. Crie um token em *GitHub → Settings → Developer settings → Personal access tokens → Fine-grained tokens*, com acesso de leitura (*Contents: Read-only*) a esse repositório. Depois, clone com:

```bash
git clone https://SEU-USUARIO:SEU-TOKEN@github.com/SEU-USUARIO/20261206-Projeto-Final-M2M.git
```
