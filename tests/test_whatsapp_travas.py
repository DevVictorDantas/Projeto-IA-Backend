"""Travas de envio do WhatsApp (RN138 revista, RN148), canal, retenção (RN151), mensagens recebidas
repetidas (RN153), rotas /whatsapp/situacao e /auth/eu/avisos-whatsapp e logs sem telefone.

Nada faz rede (httpx.MockTransport) nem dorme de verdade (pausas e relógio injetados)."""

import asyncio
import hashlib
import hmac
import json
import logging
import uuid
from datetime import datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.whatsapp import envio, fila
from app.whatsapp.transporte import TransporteSimulador, TransporteWaha

URL = "http://waha.teste"
TEL = "5511987654321"
TEL_SEM_9 = "551187654321"
OUTRO = "5521999998888"
SEGREDO = "segredo-do-webhook"
cliente = TestClient(app)
DESDE = datetime.fromisoformat("2026-12-22T10:00:00-03:00")


# --- apoio ---------------------------------------------------------------------------------------


class Relogio:
    """Relógio parado (monotonic falso) e pausas registradas em vez de dormir."""

    def __init__(self, eventos):
        self.agora = 1000.0
        self.eventos = eventos

    def __call__(self):
        return self.agora

    def dormir(self, segundos):
        self.eventos.append(("dormir", round(segundos, 3)))
        self.agora += segundos


def waha(responder=None, status_sessao="WORKING", sortear=lambda a, b: 2.0):
    """TransporteWaha com MockTransport. `eventos` guarda os caminhos chamados e as pausas, em ordem."""
    eventos: list = []
    relogio = Relogio(eventos)

    def tratar(pedido: httpx.Request) -> httpx.Response:
        eventos.append(pedido.url.path)
        if responder is not None:
            resposta = responder(pedido)
            if resposta is not None:
                return resposta
        if pedido.url.path == "/api/sessions/default":
            return httpx.Response(200, json={"name": "default", "status": status_sessao})
        if pedido.url.path == "/api/sessions/default/me":
            return httpx.Response(200, json={"id": "5511900000000@c.us"})
        if pedido.url.path == "/api/contacts/check-exists":
            return httpx.Response(200, json={"numberExists": True, "chatId": f"{pedido.url.params['phone']}@c.us"})
        return httpx.Response(201, json={"id": "ok"})

    http = httpx.Client(transport=httpx.MockTransport(tratar), base_url=URL)
    transporte = TransporteWaha(URL, "chave", "default", cliente=http, dormir=relogio.dormir, sortear=sortear)
    return transporte, eventos, relogio


def enviar(transporte, relogio, **kw):
    return envio.enviar_pendentes(transporte, dormir=relogio.dormir, relogio=relogio, **kw)


@pytest.fixture
def fila_waha(banco, monkeypatch):
    """Modo waha com todos os destinos liberados; devolve a função que enfileira."""
    monkeypatch.setenv("WHATSAPP_MODO", "waha")
    monkeypatch.setenv("WHATSAPP_DESTINOS_PERMITIDOS", "*")

    def _enfileirar(telefone=TEL, texto="Olá"):
        with banco, banco.cursor() as cur:
            fila.enfileirar(cur, telefone, texto, "teste")

    return _enfileirar


def linhas(banco):
    with banco, banco.cursor() as cur:
        cur.execute(
            "SELECT id, telefone, situacao, tentativas, erro, proxima_tentativa_em - now() AS espera"
            " FROM mensagem_whatsapp ORDER BY id"
        )
        return cur.fetchall()


def canal(banco):
    with banco, banco.cursor() as cur:
        cur.execute("SELECT situacao, pausado_ate, pausado_ate > now() AS pausado FROM whatsapp_canal")
        return cur.fetchone()


def liberar_esperas(banco):
    with banco, banco.cursor() as cur:
        cur.execute("UPDATE mensagem_whatsapp SET proxima_tentativa_em = now() - interval '1 second'")


def enviados(eventos):
    return [e for e in eventos if e == "/api/sendText"]


# --- lista de destinos permitidos ---------------------------------------------------------------


def test_destino_fora_da_lista_falha_na_hora(fila_waha, banco, monkeypatch):
    monkeypatch.setenv("WHATSAPP_DESTINOS_PERMITIDOS", OUTRO)
    fila_waha()
    transporte, eventos, relogio = waha()
    assert enviar(transporte, relogio) == 0
    [m] = linhas(banco)
    assert (m["situacao"], m["erro"]) == ("Falhou", "destino fora da lista de permitidos")
    assert enviados(eventos) == []


@pytest.mark.parametrize("lista", [TEL_SEM_9, f" {OUTRO} , (11) 98765-4321 ", "*"])
def test_destino_na_lista_inclusive_sem_o_9_digito(fila_waha, banco, monkeypatch, lista):
    monkeypatch.setenv("WHATSAPP_DESTINOS_PERMITIDOS", lista)
    fila_waha()
    transporte, eventos, relogio = waha()
    assert enviar(transporte, relogio) == 1
    assert linhas(banco)[0]["situacao"] == "Enviada"


@pytest.mark.parametrize("lista", [None, "", "  "])
def test_lista_vazia_no_waha_nao_libera_ninguem(fila_waha, banco, monkeypatch, lista):
    if lista is None:
        monkeypatch.delenv("WHATSAPP_DESTINOS_PERMITIDOS", raising=False)
    else:
        monkeypatch.setenv("WHATSAPP_DESTINOS_PERMITIDOS", lista)
    fila_waha()
    transporte, eventos, relogio = waha()
    enviar(transporte, relogio)
    assert linhas(banco)[0]["situacao"] == "Falhou"
    assert enviados(eventos) == []


def test_simulador_ignora_a_lista_e_o_intervalo(banco, monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "simulador")
    monkeypatch.delenv("WHATSAPP_DESTINOS_PERMITIDOS", raising=False)
    with banco, banco.cursor() as cur:
        for _ in range(12):
            fila.enfileirar(cur, TEL, "Olá", "teste")
    eventos: list = []
    relogio = Relogio(eventos)
    assert envio.enviar_pendentes(TransporteSimulador(), dormir=relogio.dormir, relogio=relogio) == 12
    assert eventos == []  # nenhuma pausa, nenhum limite por hora


# --- uma por vez, intervalo e "digitando" --------------------------------------------------------


def test_digitando_e_intervalo_entre_envios(fila_waha, banco):
    fila_waha(TEL, "Primeira")
    fila_waha(OUTRO, "Segunda")
    sorteios = []
    transporte, eventos, relogio = waha(sortear=lambda a, b: sorteios.append((a, b)) or 1.5)
    assert enviar(transporte, relogio) == 2
    acoes = [e for e in eventos if e != "/api/sessions/default/me"]
    assert acoes == [
        "/api/sessions/default",
        "/api/contacts/check-exists", "/api/startTyping", ("dormir", 1.5), "/api/stopTyping", "/api/sendText",
        ("dormir", 5.0),  # 5 s desde o envio anterior, antes do "digitando" da próxima
        "/api/contacts/check-exists", "/api/startTyping", ("dormir", 1.5), "/api/stopTyping", "/api/sendText",
    ]
    assert sorteios == [(1.0, 3.0), (1.0, 3.0)]


def test_digitando_manda_sessao_e_chat_id(fila_waha, banco):
    fila_waha()
    corpos = {}

    def responder(pedido):
        if pedido.url.path in ("/api/startTyping", "/api/stopTyping", "/api/sendText"):
            corpos[pedido.url.path] = json.loads(pedido.content)
        return None

    transporte, _, relogio = waha(responder)
    enviar(transporte, relogio)
    chat = f"{TEL}@c.us"
    assert corpos["/api/startTyping"] == {"session": "default", "chatId": chat}
    assert corpos["/api/stopTyping"] == {"session": "default", "chatId": chat}
    assert corpos["/api/sendText"]["chatId"] == chat


def test_falha_no_digitando_nao_impede_o_envio(fila_waha, banco):
    fila_waha()

    def responder(pedido):
        if pedido.url.path == "/api/startTyping":
            raise httpx.ConnectTimeout("x", request=pedido)
        if pedido.url.path == "/api/stopTyping":
            return httpx.Response(500, json={})
        return None

    transporte, eventos, relogio = waha(responder)
    assert enviar(transporte, relogio) == 1
    assert enviados(eventos) == ["/api/sendText"]


def test_intervalo_vale_entre_execucoes(fila_waha, banco):
    fila_waha()
    transporte, eventos, relogio = waha()
    enviar(transporte, relogio)
    fila_waha(OUTRO)
    relogio.agora += 1.0  # 1 s depois (o ciclo roda a cada 3 s): ainda espera o resto
    eventos.clear()
    enviar(transporte, relogio)
    assert eventos[eventos.index("/api/contacts/check-exists") - 1] == ("dormir", 4.0)


# --- limite por número ---------------------------------------------------------------------------


def _ja_enviadas(banco, telefone, quantas, ha="10 minutes"):
    with banco, banco.cursor() as cur:
        for _ in range(quantas):
            cur.execute(
                "INSERT INTO mensagem_whatsapp (telefone, texto, evento, situacao, tentativas, enviada_em)"
                " VALUES (%s, 'antes', 'teste', 'Enviada', 1, now() - %s::interval)",
                (telefone, ha),
            )


def test_limite_de_10_por_numero_na_ultima_hora(fila_waha, banco):
    _ja_enviadas(banco, TEL_SEM_9, 4)  # a outra forma do número também conta
    _ja_enviadas(banco, TEL, 6)
    _ja_enviadas(banco, TEL, 5, ha="61 minutes")  # fora da última hora
    fila_waha(TEL, "Décima primeira")
    fila_waha(OUTRO, "Outro número")
    transporte, eventos, relogio = waha()
    assert enviar(transporte, relogio) == 1
    segurada, outra = [m for m in linhas(banco) if m["situacao"] != "Enviada" or m["telefone"] == OUTRO]
    assert (segurada["situacao"], segurada["tentativas"], segurada["erro"]) == ("Pendente", 0, None)
    assert 9 * 60 < segurada["espera"].total_seconds() <= 10 * 60
    assert outra["situacao"] == "Enviada"
    assert enviar(transporte, relogio) == 0  # continua esperando


def test_abaixo_do_limite_envia(fila_waha, banco):
    _ja_enviadas(banco, TEL, 9)
    fila_waha()
    transporte, _, relogio = waha()
    assert enviar(transporte, relogio) == 1


# --- esperas entre tentativas --------------------------------------------------------------------


def test_esperas_30s_2min_e_falhou(fila_waha, banco):
    fila_waha()
    transporte, eventos, relogio = waha(lambda p: httpx.Response(500, json={}) if p.url.path == "/api/sendText" else None)
    enviar(transporte, relogio)
    [m] = linhas(banco)
    assert (m["situacao"], m["tentativas"], m["erro"]) == ("Pendente", 1, "WAHA respondeu 500")
    assert 25 < m["espera"].total_seconds() <= 30
    assert enviar(transporte, relogio) == 0 and len(enviados(eventos)) == 1  # ainda esperando
    liberar_esperas(banco)
    enviar(transporte, relogio)
    [m] = linhas(banco)
    assert (m["situacao"], m["tentativas"]) == ("Pendente", 2)
    assert 110 < m["espera"].total_seconds() <= 120
    liberar_esperas(banco)
    enviar(transporte, relogio)
    [m] = linhas(banco)
    assert (m["situacao"], m["tentativas"]) == ("Falhou", 3)
    assert len(enviados(eventos)) == 3


def test_definitivo_continua_falhou_na_hora(fila_waha, banco):
    fila_waha()
    transporte, _, relogio = waha(
        lambda p: httpx.Response(200, json={"numberExists": False}) if p.url.path == "/api/contacts/check-exists" else None
    )
    enviar(transporte, relogio)
    [m] = linhas(banco)
    assert (m["situacao"], m["erro"]) == ("Falhou", "número sem WhatsApp")


# --- bloqueio do WhatsApp ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "resposta",
    [
        httpx.Response(429, json={"message": "Too Many Requests"}),
        httpx.Response(500, json={"message": "Error: 463 - reachout timelock"}),
        httpx.Response(400, text="erro 475"),
    ],
)
def test_bloqueio_pausa_30_min_sem_gastar_tentativa(fila_waha, banco, resposta):
    fila_waha(TEL, "Primeira")
    fila_waha(OUTRO, "Segunda")
    transporte, eventos, relogio = waha(lambda p: resposta if p.url.path == "/api/sendText" else None)
    assert enviar(transporte, relogio) == 0
    assert len(enviados(eventos)) == 1  # a segunda não sai
    primeira, segunda = linhas(banco)
    assert (primeira["situacao"], primeira["tentativas"]) == ("Pendente", 0)
    assert segunda["situacao"] == "Pendente"
    c = canal(banco)
    assert c["pausado"] is True
    with banco, banco.cursor() as cur:
        cur.execute("SELECT pausado_ate - now() AS falta FROM whatsapp_canal")
        assert 29 * 60 < cur.fetchone()["falta"].total_seconds() <= 30 * 60
    eventos.clear()
    assert enviar(transporte, relogio) == 0
    assert eventos == []  # pausado: nem consulta o WAHA


def test_numero_463_em_outro_contexto_nao_pausa(fila_waha, banco):
    fila_waha()
    transporte, _, relogio = waha(
        lambda p: httpx.Response(500, json={"message": "falha 14630"}) if p.url.path == "/api/sendText" else None
    )
    enviar(transporte, relogio)
    assert linhas(banco)[0]["tentativas"] == 1
    assert canal(banco)["pausado"] is not True


def test_pausa_vencida_volta_a_enviar(fila_waha, banco):
    fila_waha()
    with banco, banco.cursor() as cur:
        cur.execute("INSERT INTO whatsapp_canal (id, situacao, pausado_ate) VALUES (1, 'WORKING', now() - interval '1 minute')")
    transporte, _, relogio = waha()
    assert enviar(transporte, relogio) == 1


# --- sessão caída --------------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["STOPPED", "FAILED", "SCAN_QR_CODE", "STARTING"])
def test_sessao_fora_segura_a_fila(fila_waha, banco, status):
    fila_waha()
    transporte, eventos, relogio = waha(status_sessao=status)
    assert enviar(transporte, relogio) == 0
    assert eventos == ["/api/sessions/default"]
    [m] = linhas(banco)
    assert (m["situacao"], m["tentativas"]) == ("Pendente", 0)
    assert canal(banco)["situacao"] == status


def test_waha_fora_do_ar_segura_a_fila(fila_waha, banco):
    fila_waha()

    def estoura(pedido):
        raise httpx.ConnectError("recusada", request=pedido)

    transporte, _, relogio = waha(estoura)
    assert enviar(transporte, relogio) == 0
    assert linhas(banco)[0]["tentativas"] == 0
    assert canal(banco)["situacao"] == "INDISPONIVEL"


def test_sem_pendentes_nao_consulta_a_sessao(fila_waha, banco):
    transporte, eventos, relogio = waha()
    assert enviar(transporte, relogio) == 0
    assert eventos == []


def test_sessao_working_grava_no_canal(fila_waha, banco):
    fila_waha()
    transporte, _, relogio = waha()
    enviar(transporte, relogio)
    assert canal(banco)["situacao"] == "WORKING"


# --- retenção ------------------------------------------------------------------------------------


def test_retencao(banco):
    with banco, banco.cursor() as cur:
        for situacao, dias in [("Enviada", 91), ("Falhou", 91), ("Pendente", 91), ("Enviada", 89)]:
            cur.execute(
                "INSERT INTO mensagem_whatsapp (telefone, texto, evento, situacao, criada_em)"
                " VALUES (%s, %s, 'teste', %s, now() - %s * interval '1 day')",
                (TEL, f"{situacao}-{dias}", situacao, dias),
            )
        cur.execute(
            "INSERT INTO mensagem_whatsapp (telefone, texto, direcao, evento, situacao, criada_em)"
            " VALUES (%s, 'entrada-91', 'entrada', 'entrada', 'Recebida', now() - interval '91 days')",
            (TEL,),
        )
        cur.execute("INSERT INTO whatsapp_entrada_vista (id, em) VALUES ('velha', now() - interval '8 days'), ('nova', now() - interval '6 days')")
        cur.execute("SELECT to_regclass('aviso_prazo') IS NOT NULL AS existe")
        tem_aviso_prazo = cur.fetchone()["existe"]
        if tem_aviso_prazo:
            cur.execute("DELETE FROM aviso_prazo")
            cur.execute(
                "INSERT INTO aviso_prazo (emprestimo_id, tipo, data_limite, numero, gerado_em) VALUES"
                " (%s, 'atraso', '2026-01-01', 1, now() - interval '91 days'),"
                " (%s, 'atraso', '2026-01-01', 1, now() - interval '89 days')",
                (uuid.uuid4(), uuid.uuid4()),
            )
    envio.limpar_antigos()
    with banco, banco.cursor() as cur:
        cur.execute("SELECT texto FROM mensagem_whatsapp ORDER BY texto")
        assert [m["texto"] for m in cur.fetchall()] == ["Enviada-89", "Pendente-91"]
        cur.execute("SELECT id FROM whatsapp_entrada_vista")
        assert [v["id"] for v in cur.fetchall()] == ["nova"]
        if tem_aviso_prazo:
            cur.execute("SELECT count(*) AS n FROM aviso_prazo")
            assert cur.fetchone()["n"] == 1
            cur.execute("DELETE FROM aviso_prazo")


def test_ciclo_limpa_uma_vez_por_hora(monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "simulador")
    chamadas = {"envio": 0, "limpeza": 0}
    monkeypatch.setattr(envio, "enviar_pendentes", lambda *a, **k: chamadas.__setitem__("envio", chamadas["envio"] + 1))
    monkeypatch.setattr(envio, "limpar_antigos", lambda: chamadas.__setitem__("limpeza", chamadas["limpeza"] + 1))
    instante = {"t": 0.0}
    voltas = {"n": 0}

    async def dormir(_):
        voltas["n"] += 1
        instante["t"] += 1200.0  # cada volta "dura" 20 minutos
        if voltas["n"] >= 7:
            raise asyncio.CancelledError

    monkeypatch.setattr(envio.asyncio, "sleep", dormir)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(envio.ciclo_de_envio(relogio=lambda: instante["t"]))
    assert chamadas["envio"] == 7
    assert chamadas["limpeza"] == 3  # t = 0, 3600 e 7200


# --- webhook: session.status e id repetido -------------------------------------------------------


def postar(dados):
    corpo = json.dumps(dados).encode()
    sig = hmac.new(SEGREDO.encode(), corpo, hashlib.sha512).hexdigest()
    return cliente.post("/whatsapp/webhook", content=corpo,
                        headers={"Content-Type": "application/json", "X-Webhook-Hmac": sig})


@pytest.fixture
def webhook_waha(monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "waha")
    monkeypatch.setenv("WHATSAPP_WEBHOOK_SEGREDO", SEGREDO)


def test_webhook_session_status_atualiza_o_canal(webhook_waha, banco):
    r = postar({"event": "session.status", "session": "default", "payload": {"status": "SCAN_QR_CODE"}})
    assert r.status_code == 200 and r.json() == {"respostas": 0}
    assert canal(banco)["situacao"] == "SCAN_QR_CODE"
    postar({"event": "session.status", "session": "default", "payload": {"status": "WORKING"}})
    assert canal(banco)["situacao"] == "WORKING"
    assert postar({"event": "session.status", "payload": {}}).json() == {"respostas": 0}
    assert canal(banco)["situacao"] == "WORKING"


@pytest.fixture
def victor_com_telefone(dono):
    r = dono.cliente.patch("/auth/eu", json={"telefone": "5511991234567", "avisos_whatsapp": True},
                           headers={"Authorization": dono.headers["Authorization"]})
    assert r.status_code == 200
    return dono


def test_webhook_mensagem_repetida_e_ignorada(webhook_waha, victor_com_telefone, banco):
    dados = {"event": "message", "session": "default",
             "payload": {"id": "false_5511991234567@c.us_AAA", "from": "5511991234567@c.us", "fromMe": False,
                         "body": "MENU", "hasMedia": False}}
    assert postar(dados).json() == {"respostas": 1}
    assert postar(dados).json() == {"respostas": 0}  # o WAHA reenviou: nada de novo
    outro = {**dados, "payload": {**dados["payload"], "id": "false_5511991234567@c.us_BBB"}}
    assert postar(outro).json() == {"respostas": 1}
    with banco, banco.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM mensagem_whatsapp WHERE direcao = 'entrada'")
        assert cur.fetchone()["n"] == 2
        cur.execute("SELECT id FROM whatsapp_entrada_vista ORDER BY id")
        assert [v["id"] for v in cur.fetchall()] == ["false_5511991234567@c.us_AAA", "false_5511991234567@c.us_BBB"]


# --- GET /whatsapp/situacao ----------------------------------------------------------------------


def test_situacao_exige_login(banco):
    assert cliente.get("/whatsapp/situacao").status_code == 401


@pytest.mark.parametrize(("modo", "canal_esperado"), [("desligado", "desligado"), ("simulador", "ok"), ("waha", "ok")])
def test_situacao_por_modo(dono, banco, monkeypatch, modo, canal_esperado):
    monkeypatch.setenv("WHATSAPP_MODO", modo)
    r = dono.get("/whatsapp/situacao")
    assert r.status_code == 200
    assert r.json() == {"modo": modo, "canal": canal_esperado, "desde": None}


def test_situacao_do_canal_no_waha(dono, banco, monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "waha")

    def gravar(situacao, pausado):
        with banco, banco.cursor() as cur:
            cur.execute("DELETE FROM whatsapp_canal")
            cur.execute(
                "INSERT INTO whatsapp_canal (id, situacao, pausado_ate, atualizado_em)"
                " VALUES (1, %s, now() + %s::interval, '2026-12-22T10:00:00-03:00')",
                (situacao, pausado),
            )

    gravar("WORKING", "-1 minute")
    assert dono.get("/whatsapp/situacao").json() == {"modo": "waha", "canal": "ok", "desde": None}
    gravar("desconhecida", "-1 minute")
    assert dono.get("/whatsapp/situacao").json()["canal"] == "ok"
    gravar("STOPPED", "-1 minute")
    r = dono.get("/whatsapp/situacao").json()
    assert r["canal"] == "fora" and datetime.fromisoformat(r["desde"]) == DESDE
    gravar("WORKING", "10 minutes")
    r = dono.get("/whatsapp/situacao").json()
    assert r["canal"] == "pausado" and datetime.fromisoformat(r["desde"]) == DESDE


# --- GET /auth/eu/avisos-whatsapp ----------------------------------------------------------------


def test_avisos_da_conta(dono, banco, monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "simulador")
    sem_cabecalho = {"Authorization": dono.headers["Authorization"]}
    r = cliente.get("/auth/eu/avisos-whatsapp", headers=sem_cabecalho)
    assert r.status_code == 200 and r.json() == {"itens": []}  # sem telefone

    assert dono.cliente.patch("/auth/eu", json={"telefone": "(11) 99123-4567"}, headers=sem_cabecalho).status_code == 200
    with banco, banco.cursor() as cur:
        for i in range(22):
            fila.enfileirar(cur, "5511991234567" if i % 2 else "551191234567", f"aviso {i}", "teste")
        fila.enfileirar(cur, "5511991234567", "MENU", "entrada", direcao="entrada")
        fila.enfileirar(cur, OUTRO, "de outro", "teste")
        cur.execute("UPDATE mensagem_whatsapp SET situacao = 'Falhou', erro = 'WAHA respondeu 500' WHERE texto = 'aviso 21'")
    r = cliente.get("/auth/eu/avisos-whatsapp", headers=sem_cabecalho)
    assert r.status_code == 200
    itens = r.json()["itens"]
    assert len(itens) == 20
    assert [i["texto"] for i in itens[:3]] == ["aviso 21", "aviso 20", "aviso 19"]
    assert set(itens[0]) == {"id", "evento", "texto", "situacao", "criada_em", "enviada_em", "erro"}
    assert (itens[0]["situacao"], itens[0]["erro"]) == ("Falhou", "WAHA respondeu 500")
    assert "telefone" not in r.text


def test_avisos_da_conta_exige_login(banco):
    assert cliente.get("/auth/eu/avisos-whatsapp").status_code == 401


# --- logs sem telefone ---------------------------------------------------------------------------


def test_logs_sem_telefone(fila_waha, banco, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    fila_waha(TEL, "Ok")
    fila_waha(OUTRO, "Falha")
    respostas = iter([None, httpx.Response(500, json={"phone": OUTRO})])

    def responder(pedido):
        if pedido.url.path == "/api/sendText":
            return next(respostas)
        return None

    transporte, _, relogio = waha(responder)
    enviar(transporte, relogio)
    # erro inesperado no ciclo (com telefone na mensagem) e linha de acesso do simulador
    logging.getLogger("empresta_ai.whatsapp").error("falhou para %s", "5511987654321@c.us")
    try:
        raise ValueError(f"telefone {TEL}")
    except ValueError:
        logging.getLogger("empresta_ai.whatsapp").exception("Falha no envio das mensagens do WhatsApp")
    logging.getLogger("uvicorn.access").info(
        '%s - "%s %s HTTP/%s" %d', "127.0.0.1", "GET", f"/simulador-whatsapp/conversas/{TEL}", "1.1", 200
    )
    texto = caplog.text + "".join(r.getMessage() for r in caplog.records)
    assert caplog.records  # houve linhas (o httpx registra cada pedido)
    for proibido in (TEL, TEL_SEM_9, OUTRO, "@c.us", "phone="):
        assert proibido not in texto, proibido


def test_filtro_mantem_os_argumentos_do_log_de_acesso_do_uvicorn():
    """O formatador de acesso do uvicorn desempacota 5 argumentos: o filtro mascara cada um sem
    trocar o formato (antes virava None e o uvicorn registrava "Logging error")."""
    from uvicorn.logging import AccessFormatter

    from app.whatsapp.logs import SemTelefone

    registro = logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", "/simulador-whatsapp/conversas/5511987654321", "1.1", 200), None,
    )
    assert SemTelefone().filter(registro)
    linha = AccessFormatter('%(client_addr)s - "%(request_line)s" %(status_code)s', use_colors=False).format(registro)
    assert "5511987654321" not in linha
    assert "/simulador-whatsapp/conversas/[telefone]" in linha
    assert "200" in linha
