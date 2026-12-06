"""
Projeto Final M2M - Monitor de Cotações com Alertas via MQTT
============================================================

Este programa é o "dispositivo" (gateway) do sistema. Ele:

  1. Consulta periodicamente a API pública AwesomeAPI (cotações de moedas e cripto);
  2. Grava cada leitura em um banco de dados SQLite (cotacoes.db);
     Ao iniciar, também baixa o histórico DIÁRIO dos últimos 2 anos
     (só na primeira vez; depois, apenas os dias que faltam);
  3. Publica as cotações no broker EMQX (MQTT);
  4. Recebe comandos do painel web (index.html) pelo MQTT:
       - criar / remover alertas de preço
       - pedir o histórico de uma moeda (ao vivo, 1 mês, 6 meses, 1 ano, 2 anos)
       - mudar o intervalo de atualização
       - forçar uma atualização imediata
       - sincronizar (o painel acabou de abrir e pede o estado atual)
  5. Verifica os alertas a cada leitura e publica um aviso quando algum dispara.

Executar:   python projeto.py
Painel web: python -m http.server 8000   ->   http://localhost:8000

Chave da AwesomeAPI (opcional, aumenta o limite de requisições): crie o
arquivo chave_api.txt ao lado deste script com a chave, ou defina a variável
de ambiente AWESOMEAPI_KEY.
"""

import json
import os
import platform
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

import paho.mqtt.client as mqtt

# --------------------------------------------------------------------------
# Configurações
# --------------------------------------------------------------------------
BROKER = "broker.emqx.io"   # broker público e gratuito da EMQX
PORTA = 1883                # MQTT via TCP (o navegador usa WebSocket na 8084)

# Prefixo único dos tópicos: o broker é público, então evitamos colisão com
# outros usuários. Precisa ser IGUAL ao definido no index.html.
PREFIXO = "m2m-cotacoes/a7f3k9"

# Identificação deste gateway. Se houver mais de um rodando (ex.: no PC e na
# AWS), o painel usa só um deles e avisa sobre o outro.
GATEWAY_ID = f"gw-{platform.system().lower()}-{secrets.token_hex(3)}"

TOPICO_STATUS = f"{PREFIXO}/status"              # gateway online/offline (retido)
TOPICO_COTACOES = f"{PREFIXO}/cotacoes"          # última leitura (retido)
TOPICO_HISTORICO = f"{PREFIXO}/historico"        # resposta a pedidos de histórico
TOPICO_ALERTAS_LISTA = f"{PREFIXO}/alertas/lista"        # alertas ativos (retido)
TOPICO_ALERTAS_DISPARO = f"{PREFIXO}/alertas/disparo"    # alerta que disparou
TOPICO_COMANDOS = f"{PREFIXO}/comandos"          # comandos vindos do painel web

MOEDAS = ["USD-BRL", "EUR-BRL", "BTC-BRL", "ETH-BRL"]
URL_API = "https://economia.awesomeapi.com.br/json/last/" + ",".join(MOEDAS)
# Histórico diário: a API devolve no máximo 360 pontos por chamada, então
# buscamos em "janelas" de até JANELA_DIAS dias.
URL_DIARIO = "https://economia.awesomeapi.com.br/json/daily/{moeda}/360?start_date={ini}&end_date={fim}"
DIAS_HISTORICO = 730                  # 2 anos
JANELA_DIAS = 170
PERIODOS_DIARIOS = (30, 180, 365, 730)  # opções do painel: 1M, 6M, 1A, 2A

INTERVALO_PADRAO = 30                 # segundos entre consultas à API
INTERVALOS_PERMITIDOS = (15, 30, 60, 120, 300)

ARQUIVO_BANCO = Path(__file__).with_name("cotacoes.db")
ARQUIVO_CHAVE = Path(__file__).with_name("chave_api.txt")


def ler_chave_api():
    chave = os.environ.get("AWESOMEAPI_KEY", "").strip()
    if not chave and ARQUIVO_CHAVE.exists():
        chave = ARQUIVO_CHAVE.read_text(encoding="utf-8").strip()
    return chave


CHAVE_API = ler_chave_api()

# --------------------------------------------------------------------------
# Estado compartilhado entre a thread principal e a thread do MQTT
# --------------------------------------------------------------------------
intervalo = INTERVALO_PADRAO
acordar = threading.Event()      # usado para "atualizar agora"
conectado = threading.Event()    # sinaliza que a conexão com o broker foi feita
ultima_leitura = None            # última mensagem de cotações (para "sincronizar")
historico_pronto = threading.Event()  # histórico de 2 anos já carregado?
trava_banco = threading.Lock()   # SQLite acessado por duas threads
espera_limite = 0                # segundos de pausa após um "429 Too Many Requests"
liberado_em = 0.0                # instante em que a API pode ser chamada de novo


def log(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def agora():
    return datetime.now().isoformat(timespec="seconds")


# --------------------------------------------------------------------------
# Banco de dados (SQLite)
# --------------------------------------------------------------------------
def conectar():
    conn = sqlite3.connect(ARQUIVO_BANCO)
    conn.row_factory = sqlite3.Row
    return conn


def criar_tabelas():
    with trava_banco, conectar() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS cotacoes (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                moeda         TEXT NOT NULL,
                valor         REAL NOT NULL,
                variacao_pct  REAL,
                data_api      TEXT,
                registrado_em TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS historico_diario (
                moeda   TEXT NOT NULL,
                data    TEXT NOT NULL,          -- AAAA-MM-DD
                valor   REAL NOT NULL,          -- último valor do dia
                maxima  REAL,
                minima  REAL,
                PRIMARY KEY (moeda, data)
            );
            CREATE TABLE IF NOT EXISTS alertas (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                moeda         TEXT NOT NULL,
                condicao      TEXT NOT NULL CHECK (condicao IN ('acima', 'abaixo')),
                valor         REAL NOT NULL,
                ativo         INTEGER NOT NULL DEFAULT 1,
                criado_em     TEXT NOT NULL,
                disparado_em  TEXT,
                valor_disparo REAL
            );
            """
        )


def salvar_cotacoes(leituras):
    with trava_banco, conectar() as conn:
        conn.executemany(
            "INSERT INTO cotacoes (moeda, valor, variacao_pct, data_api, registrado_em) "
            "VALUES (:moeda, :valor, :variacao_pct, :data_api, :registrado_em)",
            leituras,
        )


def buscar_historico(moeda, limite=60):
    with trava_banco, conectar() as conn:
        linhas = conn.execute(
            "SELECT valor, registrado_em FROM cotacoes WHERE moeda = ? "
            "ORDER BY id DESC LIMIT ?",
            (moeda, limite),
        ).fetchall()
    return [dict(l) for l in reversed(linhas)]


def salvar_diario(linhas):
    """Insere ou atualiza pontos diários (um por moeda e por dia)."""
    with trava_banco, conectar() as conn:
        conn.executemany(
            "INSERT INTO historico_diario (moeda, data, valor, maxima, minima) "
            "VALUES (:moeda, :data, :valor, :maxima, :minima) "
            "ON CONFLICT (moeda, data) DO UPDATE SET valor = excluded.valor, "
            "maxima = MAX(COALESCE(maxima, excluded.maxima), excluded.maxima), "
            "minima = MIN(COALESCE(minima, excluded.minima), excluded.minima)",
            linhas,
        )


def buscar_diario(moeda, dias):
    desde = (date.today() - timedelta(days=dias)).isoformat()
    with trava_banco, conectar() as conn:
        linhas = conn.execute(
            "SELECT data, valor FROM historico_diario WHERE moeda = ? AND data >= ? "
            "ORDER BY data",
            (moeda, desde),
        ).fetchall()
    return [dict(l) for l in linhas]


def extremos_diario(moeda):
    """Primeira e última data já salvas no histórico diário da moeda."""
    with trava_banco, conectar() as conn:
        return conn.execute(
            "SELECT MIN(data), MAX(data) FROM historico_diario WHERE moeda = ?", (moeda,)
        ).fetchone()


def listar_alertas():
    with trava_banco, conectar() as conn:
        linhas = conn.execute(
            "SELECT * FROM alertas ORDER BY ativo DESC, id DESC LIMIT 30"
        ).fetchall()
    return [dict(l) for l in linhas]


def inserir_alerta(moeda, condicao, valor):
    with trava_banco, conectar() as conn:
        conn.execute(
            "INSERT INTO alertas (moeda, condicao, valor, criado_em) VALUES (?, ?, ?, ?)",
            (moeda, condicao, valor, agora()),
        )


def apagar_alerta(id_alerta):
    with trava_banco, conectar() as conn:
        conn.execute("DELETE FROM alertas WHERE id = ?", (id_alerta,))


def verificar_alertas(leituras):
    """Compara cada leitura com os alertas ativos. Retorna os que dispararam."""
    precos = {l["moeda"]: l["valor"] for l in leituras}
    disparados = []
    with trava_banco, conectar() as conn:
        ativos = conn.execute("SELECT * FROM alertas WHERE ativo = 1").fetchall()
        for a in ativos:
            preco = precos.get(a["moeda"])
            if preco is None:
                continue
            bateu = (a["condicao"] == "acima" and preco >= a["valor"]) or (
                a["condicao"] == "abaixo" and preco <= a["valor"]
            )
            if bateu:
                momento = agora()
                conn.execute(
                    "UPDATE alertas SET ativo = 0, disparado_em = ?, valor_disparo = ? "
                    "WHERE id = ?",
                    (momento, preco, a["id"]),
                )
                alerta = dict(a)
                alerta.update(ativo=0, disparado_em=momento, valor_disparo=preco)
                disparados.append(alerta)
    return disparados


# --------------------------------------------------------------------------
# API pública de cotações
# --------------------------------------------------------------------------
class LimiteAPI(Exception):
    """A API pediu para esperarmos (HTTP 429)."""


def requisitar_json(url, timeout=15):
    """GET na AwesomeAPI respeitando o limite de requisições.

    Ao receber 429, pausa todas as consultas por 60 s; se repetir, dobra a
    pausa (120 s, 240 s...) até 15 minutos.
    """
    global espera_limite, liberado_em
    restante = liberado_em - time.time()
    if restante > 0:
        raise LimiteAPI(f"limite da API atingido; nova tentativa em {int(restante)}s")

    cabecalhos = {"User-Agent": "projeto-m2m/1.0"}
    if CHAVE_API:
        cabecalhos["x-api-key"] = CHAVE_API
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=cabecalhos),
                                    timeout=timeout) as resp:
            dados = json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code != 429:
            raise
        espera_limite = min(max(espera_limite * 2, 60), 900)
        liberado_em = time.time() + espera_limite
        raise LimiteAPI(f"limite da API atingido (429); pausa de {espera_limite}s") from None
    espera_limite = 0
    return dados


def consultar_api():
    dados = requisitar_json(URL_API, timeout=10)

    momento = agora()
    leituras = []
    for moeda in MOEDAS:
        item = dados.get(moeda.replace("-", ""))
        if not item:
            continue
        leituras.append(
            {
                "moeda": moeda,
                "nome": item["name"],
                "valor": float(item["bid"]),
                "variacao_pct": float(item["pctChange"]),
                "maxima": float(item["high"]),
                "minima": float(item["low"]),
                "data_api": item["create_date"],
                "registrado_em": momento,
            }
        )
    return leituras


def baixar_janela_diaria(moeda, ini, fim):
    """Baixa os pontos diários de uma moeda entre duas datas."""
    url = URL_DIARIO.format(moeda=moeda, ini=f"{ini:%Y%m%d}", fim=f"{fim:%Y%m%d}")
    dados = requisitar_json(url, timeout=20)
    if not isinstance(dados, list):
        return []

    # A API pode devolver mais de um ponto no mesmo dia: fica o último do dia.
    por_dia = {}
    for item in sorted(dados, key=lambda x: int(x["timestamp"])):
        dia = date.fromtimestamp(int(item["timestamp"])).isoformat()
        anterior = por_dia.get(dia)
        por_dia[dia] = {
            "moeda": moeda,
            "data": dia,
            "valor": float(item["bid"]),
            "maxima": max(float(item["high"]), anterior["maxima"] if anterior else 0),
            "minima": min(float(item["low"]), anterior["minima"] if anterior else float("inf")),
        }
    return list(por_dia.values())


def carregar_historico_longo(cliente):
    """Completa o histórico diário de 2 anos (roda em segundo plano)."""
    hoje = date.today()
    for moeda in MOEDAS:
        primeira, ultima = extremos_diario(moeda)
        if primeira and primeira <= (hoje - timedelta(days=DIAS_HISTORICO - 10)).isoformat():
            ini = date.fromisoformat(ultima) - timedelta(days=1)   # só o que falta
        else:
            ini = hoje - timedelta(days=DIAS_HISTORICO + 5)       # carga completa

        total = 0
        while ini <= hoje:
            fim = min(ini + timedelta(days=JANELA_DIAS), hoje)
            falhas = 0
            while True:
                try:
                    linhas = baixar_janela_diaria(moeda, ini, fim)
                    salvar_diario(linhas)
                    total += len(linhas)
                    break
                except LimiteAPI as e:
                    # Espera a API liberar e tenta a mesma janela de novo.
                    log(f"Histórico {moeda}: {e}")
                    time.sleep(max(liberado_em - time.time(), 0) + 1)
                except Exception as e:
                    falhas += 1
                    log(f"Histórico {moeda} {ini}..{fim}: erro ({e})")
                    if falhas >= 3:
                        break  # desiste desta janela; tenta de novo no próximo início
                    time.sleep(5 * falhas)
            ini = fim + timedelta(days=1)
            time.sleep(1.5)  # gentileza com a API pública
        log(f"Histórico diário de {moeda}: {total} dias baixados/atualizados")

    historico_pronto.set()
    log("Histórico de 2 anos pronto.")
    publicar_status(cliente)


# --------------------------------------------------------------------------
# MQTT
# --------------------------------------------------------------------------
def publicar(cliente, topico, dados, retido=False):
    dados = {"gateway": GATEWAY_ID, **dados}  # toda mensagem diz de qual gateway veio
    cliente.publish(topico, json.dumps(dados, ensure_ascii=False), qos=1, retain=retido)


def publicar_status(cliente, online=True, erro=None):
    publicar(
        cliente,
        TOPICO_STATUS,
        {"online": online, "intervalo": intervalo, "erro": erro, "em": agora(),
         "historico_pronto": historico_pronto.is_set()},
        retido=True,
    )


def publicar_alertas(cliente):
    publicar(cliente, TOPICO_ALERTAS_LISTA, {"alertas": listar_alertas()}, retido=True)


def ao_conectar(cliente, userdata, flags, reason_code, properties):
    if reason_code.is_failure:
        log(f"Falha ao conectar no broker: {reason_code}")
        return
    log(f"Conectado ao broker {BROKER}")
    conectado.set()
    cliente.subscribe(TOPICO_COMANDOS, qos=1)
    publicar_status(cliente)
    publicar_alertas(cliente)


def ao_receber(cliente, userdata, msg):
    """Trata os comandos enviados pelo painel web."""
    global intervalo
    try:
        cmd = json.loads(msg.payload.decode("utf-8"))
        acao = cmd.get("acao")
    except (ValueError, AttributeError):
        log(f"Comando inválido ignorado: {msg.payload!r}")
        return

    if cmd.get("para") not in (None, GATEWAY_ID):
        return  # comando endereçado a outro gateway

    log(f"Comando recebido: {cmd}")

    if acao == "historico":
        moeda = cmd.get("moeda")
        periodo = str(cmd.get("periodo", "ao_vivo"))
        if moeda not in MOEDAS:
            return
        if periodo.isdigit() and int(periodo) in PERIODOS_DIARIOS:
            pontos = buscar_diario(moeda, int(periodo))
        else:
            periodo, pontos = "ao_vivo", buscar_historico(moeda)
        publicar(cliente, TOPICO_HISTORICO, {"moeda": moeda, "periodo": periodo, "pontos": pontos})

    elif acao == "criar_alerta":
        moeda, condicao = cmd.get("moeda"), cmd.get("condicao")
        try:
            valor = float(cmd.get("valor"))
        except (TypeError, ValueError):
            return
        if moeda in MOEDAS and condicao in ("acima", "abaixo") and valor > 0:
            inserir_alerta(moeda, condicao, valor)
            publicar_alertas(cliente)
            acordar.set()  # verifica o novo alerta já na próxima leitura

    elif acao == "remover_alerta":
        apagar_alerta(int(cmd.get("id", 0)))
        publicar_alertas(cliente)

    elif acao == "intervalo":
        novo = int(cmd.get("segundos", 0))
        if novo in INTERVALOS_PERMITIDOS:
            intervalo = novo
            publicar_status(cliente)

    elif acao == "atualizar":
        acordar.set()

    elif acao == "sincronizar":
        # O broker público não guarda mensagens retidas, então o painel pede
        # o estado atual assim que abre.
        publicar_status(cliente)
        publicar_alertas(cliente)
        if ultima_leitura:
            publicar(cliente, TOPICO_COTACOES, ultima_leitura)


def criar_cliente():
    cliente = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=GATEWAY_ID,
    )
    # "Testamento" (Last Will): se o programa cair, o broker avisa o painel.
    cliente.will_set(
        TOPICO_STATUS,
        json.dumps({"gateway": GATEWAY_ID, "online": False, "intervalo": intervalo,
                    "erro": None, "em": None}),
        qos=1,
        retain=True,
    )
    cliente.on_connect = ao_conectar
    cliente.on_message = ao_receber
    return cliente


# --------------------------------------------------------------------------
# Laço principal
# --------------------------------------------------------------------------
def ciclo(cliente):
    """Uma rodada: consulta a API, grava, publica e verifica alertas."""
    try:
        leituras = consultar_api()
    except Exception as e:  # sem internet, limite da API, etc.
        log(f"Erro ao consultar a API: {e}")
        publicar_status(cliente, erro=str(e))
        return

    global ultima_leitura
    salvar_cotacoes(leituras)
    # Mantém o dia mais recente do histórico diário sempre atualizado.
    salvar_diario([
        {"moeda": l["moeda"], "data": l["data_api"][:10], "valor": l["valor"],
         "maxima": l["maxima"], "minima": l["minima"]}
        for l in leituras
    ])
    ultima_leitura = {"em": agora(), "cotacoes": leituras}
    publicar(cliente, TOPICO_COTACOES, ultima_leitura, retido=True)
    publicar_status(cliente)
    log("Cotações: " + " | ".join(f"{l['moeda']} {l['valor']:,.2f}" for l in leituras))

    disparados = verificar_alertas(leituras)
    for alerta in disparados:
        log(f"ALERTA: {alerta['moeda']} {alerta['condicao']} de {alerta['valor']} "
            f"(atual {alerta['valor_disparo']})")
        publicar(cliente, TOPICO_ALERTAS_DISPARO, alerta)
    if disparados:
        publicar_alertas(cliente)


def main():
    criar_tabelas()
    cliente = criar_cliente()
    log(f"Gateway {GATEWAY_ID} conectando a {BROKER}:{PORTA} ...")
    log("Chave da AwesomeAPI: " + ("configurada" if CHAVE_API else "não configurada (limite menor)"))
    cliente.connect(BROKER, PORTA, keepalive=30)
    cliente.loop_start()  # rede MQTT roda em uma thread separada
    if not conectado.wait(timeout=15):
        log("Não foi possível conectar ao broker. Verifique a internet.")
        cliente.loop_stop()
        return

    threading.Thread(target=carregar_historico_longo, args=(cliente,), daemon=True).start()

    try:
        while True:
            ciclo(cliente)
            acordar.wait(timeout=intervalo)  # espera o intervalo OU um "atualizar agora"
            acordar.clear()
    except KeyboardInterrupt:
        log("Encerrando...")
    finally:
        publicar_status(cliente, online=False)
        time.sleep(0.5)
        cliente.loop_stop()
        cliente.disconnect()


if __name__ == "__main__":
    main()
