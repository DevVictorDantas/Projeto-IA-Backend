"""Telefones (normalização e 9º dígito), transporte (WAHA via httpx.MockTransport, sem rede; simulador)
e o envio da fila com até 3 tentativas."""

import json

import httpx
import pytest

from app.whatsapp import envio, fila, telefone
from app.whatsapp.transporte import ErroEnvio, TransporteSimulador, TransporteWaha, transporte_do_modo

URL = "http://waha.teste"


# --- telefone ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("(11) 98765-4321", "5511987654321"),
        ("11 8765-4321", "551187654321"),
        ("+55 11 98765-4321", "5511987654321"),
        ("5511987654321", "5511987654321"),
        ("5511987654321@c.us", "5511987654321"),
        ("", None),
        ("   ", None),
        (None, None),
        ("abc", None),
    ],
)
def test_normalizar(texto, esperado):
    assert telefone.normalizar(texto) == esperado


def test_variantes_com_e_sem_nono_digito():
    assert telefone.variantes("5511987654321") == ["5511987654321", "551187654321"]
    assert telefone.variantes("551187654321") == ["551187654321", "5511987654321"]
    assert telefone.variantes("551133334444") == ["551133334444"]  # fixo (começa com 2–5): sem 9º dígito
    assert telefone.variantes("12025550123") == ["12025550123"]  # fora do Brasil


# --- transporte ----------------------------------------------------------------------------------


def cliente(responder):
    pedidos = []

    def tratar(pedido: httpx.Request) -> httpx.Response:
        pedidos.append(pedido)
        return responder(pedido)

    return httpx.Client(transport=httpx.MockTransport(tratar), base_url=URL), pedidos


def waha_ok(me="5511900000000@c.us"):
    def responder(pedido):
        if pedido.url.path == "/api/sessions/default/me":
            return httpx.Response(200, json={"id": me, "pushName": "Victor"} if me else None)
        if pedido.url.path == "/api/sessions/default":
            return httpx.Response(200, json={"name": "default", "status": "WORKING"})
        return httpx.Response(201, json={"id": "true_x@c.us_ABC"})

    return responder


def sem_pausa(_segundos):
    """No lugar do time.sleep: os testes não esperam o "digitando" nem o intervalo."""


def waha(http):
    return TransporteWaha(URL, "chave", "default", cliente=http, dormir=sem_pausa)


def test_waha_envia_texto():
    http, pedidos = cliente(waha_ok())
    waha(http).enviar("5511987654321", "Olá")
    envio_ = [p for p in pedidos if p.url.path == "/api/sendText"]
    assert len(envio_) == 1
    assert envio_[0].method == "POST"
    assert envio_[0].headers["X-Api-Key"] == "chave"
    assert json.loads(envio_[0].content) == {"session": "default", "chatId": "5511987654321@c.us", "text": "Olá"}


def test_waha_envia_para_o_chat_id_do_check_exists():
    # "No LID for user": o WhatsApp exige o chatId que o WAHA devolve (muitas vezes @lid)
    def responder(pedido):
        if pedido.url.path == "/api/contacts/check-exists":
            assert pedido.url.params["phone"] == "5586998765432"
            assert pedido.url.params["session"] == "default"
            return httpx.Response(200, json={"numberExists": True, "chatId": "123456789@lid"})
        return waha_ok()(pedido)

    http, pedidos = cliente(responder)
    waha(http).enviar("5586998765432", "Olá")
    envio_ = [p for p in pedidos if p.url.path == "/api/sendText"]
    assert json.loads(envio_[0].content)["chatId"] == "123456789@lid"


def test_waha_numero_sem_whatsapp_falha_de_uma_vez():
    def responder(pedido):
        if pedido.url.path == "/api/contacts/check-exists":
            return httpx.Response(200, json={"numberExists": False, "chatId": None})
        return waha_ok()(pedido)

    http, pedidos = cliente(responder)
    with pytest.raises(ErroEnvio) as erro:
        waha(http).enviar("5586998765432", "Olá")
    assert str(erro.value) == "número sem WhatsApp"
    assert erro.value.definitivo is True
    assert all(p.url.path != "/api/sendText" for p in pedidos)


@pytest.mark.parametrize("me", ["5511987654321@c.us", "551187654321@c.us"])
def test_waha_recusa_o_numero_conectado(me):
    http, pedidos = cliente(waha_ok(me))
    with pytest.raises(ErroEnvio) as erro:
        waha(http).enviar("5511987654321", "Olá")
    assert str(erro.value) == "destino é o número conectado"
    assert erro.value.definitivo is True
    assert all(p.url.path != "/api/sendText" for p in pedidos)


def test_waha_sem_me_envia_mesmo_assim():
    http, pedidos = cliente(waha_ok(me=None))
    TransporteWaha(URL, "", "default", cliente=http, dormir=sem_pausa).enviar("5511987654321", "Olá")
    assert any(p.url.path == "/api/sendText" for p in pedidos)
    assert "X-Api-Key" not in [p for p in pedidos if p.url.path == "/api/sendText"][0].headers


def test_waha_erro_http_vira_erro_de_envio():
    http, _ = cliente(lambda p: httpx.Response(500, json={"erro": "x"}))
    with pytest.raises(ErroEnvio) as erro:
        waha(http).enviar("5511987654321", "Olá")
    assert erro.value.definitivo is False


def test_waha_timeout_vira_erro_de_envio():
    def estoura(pedido):
        raise httpx.ConnectTimeout("tempo esgotado", request=pedido)

    http, _ = cliente(estoura)
    with pytest.raises(ErroEnvio):
        waha(http).enviar("5511987654321", "Olá")


def test_waha_numero_do_lid():
    def responder(pedido):
        assert pedido.url.path == "/api/default/lids/123123"
        return httpx.Response(200, json={"lid": "123123@lid", "pn": "5511987654321@c.us"})

    http, _ = cliente(responder)
    assert TransporteWaha(URL, "chave", "default", cliente=http).numero_do_lid("123123@lid") == "5511987654321"
    http, _ = cliente(lambda p: httpx.Response(200, json={"lid": "1@lid", "pn": None}))
    assert TransporteWaha(URL, "chave", "default", cliente=http).numero_do_lid("1@lid") is None


def test_transporte_do_modo(monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "desligado")
    assert transporte_do_modo() is None
    monkeypatch.setenv("WHATSAPP_MODO", "simulador")
    assert isinstance(transporte_do_modo(), TransporteSimulador)
    monkeypatch.setenv("WHATSAPP_MODO", "waha")
    monkeypatch.setenv("WAHA_URL", URL)
    assert isinstance(transporte_do_modo(), TransporteWaha)


# --- envio da fila -------------------------------------------------------------------------------


@pytest.fixture
def na_fila(banco, monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "simulador")
    monkeypatch.setenv("WHATSAPP_DESTINOS_PERMITIDOS", "*")  # transporte WAHA: todos liberados

    def _enfileirar(telefone_="5511987654321", texto="Olá"):
        with banco, banco.cursor() as cur:
            fila.enfileirar(cur, telefone_, texto, "teste")

    return _enfileirar


def situacoes(banco):
    with banco, banco.cursor() as cur:
        cur.execute("SELECT situacao, tentativas, erro, enviada_em IS NOT NULL AS enviada FROM mensagem_whatsapp ORDER BY id")
        return cur.fetchall()


def test_simulador_marca_enviada_sem_rede(na_fila, banco):
    na_fila()
    assert envio.enviar_pendentes(TransporteSimulador()) == 1
    [m] = situacoes(banco)
    assert (m["situacao"], m["tentativas"], m["enviada"]) == ("Enviada", 1, True)
    assert envio.enviar_pendentes(TransporteSimulador()) == 0  # nada mais pendente


def test_waha_falha_ate_3_tentativas_depois_falhou(na_fila, banco):
    na_fila()
    http, pedidos = cliente(lambda p: httpx.Response(200, json=None) if p.url.path.endswith("/me")
                            else waha_ok()(p) if p.url.path == "/api/sessions/default"
                            else httpx.Response(500, json={}))
    transporte = waha(http)
    for esperado in (("Pendente", 1), ("Pendente", 2), ("Falhou", 3)):
        envio.enviar_pendentes(transporte, dormir=sem_pausa)
        with banco, banco.cursor() as cur:  # pula a espera entre tentativas (30 s, 2 min)
            cur.execute("UPDATE mensagem_whatsapp SET proxima_tentativa_em = now() - interval '1 second'")
        m = situacoes(banco)[0]
        assert (m["situacao"], m["tentativas"]) == esperado
    assert situacoes(banco)[0]["erro"]
    envio.enviar_pendentes(transporte, dormir=sem_pausa)
    assert len([p for p in pedidos if p.url.path == "/api/sendText"]) == 3  # Falhou não é tentada de novo


def test_waha_destino_conectado_falha_de_uma_vez(na_fila, banco):
    na_fila()
    http, _ = cliente(waha_ok("5511987654321@c.us"))
    envio.enviar_pendentes(waha(http), dormir=sem_pausa)
    [m] = situacoes(banco)
    assert (m["situacao"], m["erro"]) == ("Falhou", "destino é o número conectado")


def test_waha_ok_marca_enviada(na_fila, banco):
    na_fila()
    na_fila("5521999998888", "Outra")
    http, pedidos = cliente(waha_ok())
    assert envio.enviar_pendentes(waha(http), dormir=sem_pausa) == 2
    assert [m["situacao"] for m in situacoes(banco)] == ["Enviada", "Enviada"]
    textos = [json.loads(p.content)["text"] for p in pedidos if p.url.path == "/api/sendText"]
    assert textos == ["Olá", "Outra"]  # ordem de criação


def test_entrada_nunca_e_enviada(banco, monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "simulador")
    with banco, banco.cursor() as cur:
        fila.enfileirar(cur, "5511987654321", "MENU", "menu", direcao="entrada")
    assert envio.enviar_pendentes(TransporteSimulador()) == 0
