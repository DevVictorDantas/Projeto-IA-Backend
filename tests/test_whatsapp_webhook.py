"""Webhook do WAHA (HMAC, filtros do evento "message", @lid) e rotas do simulador (só no modo
simulador; formatos do contrato da API)."""

import hashlib
import hmac
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.rotas import whatsapp as rota
from test_acervo import novo_contato

SEGREDO = "segredo-do-webhook"
TEL_VICTOR = "5511991234567"
TEL_CONTATO = "5511987654321"
MENU = "Empresta Aí 👋 O que você quer fazer?"
cliente = TestClient(app)


@pytest.fixture
def simulador(monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "simulador")
    monkeypatch.setenv("WHATSAPP_WEBHOOK_SEGREDO", SEGREDO)


@pytest.fixture
def waha(monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "waha")
    monkeypatch.setenv("WHATSAPP_WEBHOOK_SEGREDO", SEGREDO)


@pytest.fixture
def victor(dono):
    r = dono.cliente.patch("/auth/eu", json={"telefone": TEL_VICTOR, "avisos_whatsapp": True},
                           headers={"Authorization": dono.headers["Authorization"]})
    assert r.status_code == 200
    return dono


def evento(origem=f"{TEL_VICTOR}@c.us", corpo="MENU", **extra) -> dict:
    # id único por evento: o webhook ignora um id já tratado (RN153)
    payload = {"id": f"false_x@c.us_{uuid.uuid4().hex}", "from": origem, "fromMe": False, "body": corpo, "hasMedia": False, **extra}
    return {"event": "message", "session": "default", "payload": payload}


def postar(dados, segredo=SEGREDO, assinatura=None):
    corpo = json.dumps(dados).encode()
    sig = assinatura if assinatura is not None else hmac.new(segredo.encode(), corpo, hashlib.sha512).hexdigest()
    return cliente.post("/whatsapp/webhook", content=corpo,
                        headers={"Content-Type": "application/json", "X-Webhook-Hmac": sig,
                                 "X-Webhook-Hmac-Algorithm": "sha512"})


def mensagens(banco):
    with banco, banco.cursor() as cur:
        cur.execute("SELECT telefone, texto, direcao FROM mensagem_whatsapp ORDER BY criada_em, id")
        return cur.fetchall()


# --- webhook -------------------------------------------------------------------------------------


def test_webhook_valido_responde_pelo_menu(waha, victor, banco):
    r = postar(evento())
    assert r.status_code == 200 and r.json() == {"respostas": 1}
    entrada, saida = mensagens(banco)
    assert (entrada["telefone"], entrada["direcao"], entrada["texto"]) == (TEL_VICTOR, "entrada", "MENU")
    assert saida["direcao"] == "saida" and saida["texto"].startswith(MENU)


def test_webhook_hmac_invalido_ou_ausente_401(waha, victor, banco, monkeypatch):
    assert postar(evento(), segredo="outro").status_code == 401
    assert postar(evento(), assinatura="").status_code == 401
    r = cliente.post("/whatsapp/webhook", json=evento())
    assert r.status_code == 401 and r.json() == {"detail": "Assinatura inválida"}
    monkeypatch.setenv("WHATSAPP_WEBHOOK_SEGREDO", "")
    assert postar(evento(), segredo="").status_code == 401  # sem chave configurada, nada entra
    assert mensagens(banco) == []


@pytest.mark.parametrize(
    "dados",
    [
        evento(fromMe=True),
        evento(origem="120363000000000000@g.us"),
        evento(origem="status@broadcast"),
        evento(hasMedia=True),
        evento(corpo=None),
        evento(corpo="oi, tudo bem?"),
        {**evento(), "event": "message.any"},
        {"event": "message", "payload": None},
        ["não", "é", "objeto"],
    ],
)
def test_webhook_ignora(waha, victor, banco, dados):
    r = postar(dados)
    assert r.status_code == 200 and r.json() == {"respostas": 0}
    assert mensagens(banco) == []


def test_webhook_numero_sem_9_digito(waha, victor, banco):
    assert postar(evento(origem="551191234567@c.us")).json() == {"respostas": 1}


def test_webhook_lid(waha, victor, banco, monkeypatch):
    pedidos = []

    def falso(lid):
        pedidos.append(lid)
        return TEL_VICTOR if lid == "123@lid" else None

    monkeypatch.setattr(rota, "numero_do_lid", falso)
    assert postar(evento(origem="123@lid")).json() == {"respostas": 1}
    assert postar(evento(origem="999@lid")).json() == {"respostas": 0}  # WAHA não sabe: desconhecido
    assert pedidos == ["123@lid", "999@lid"]
    assert len(mensagens(banco)) == 2


def test_webhook_desligado_nao_grava(victor, banco, monkeypatch):
    monkeypatch.setenv("WHATSAPP_WEBHOOK_SEGREDO", SEGREDO)
    assert postar(evento()).json() == {"respostas": 0}
    assert mensagens(banco) == []


# --- simulador -----------------------------------------------------------------------------------


@pytest.mark.parametrize("modo", ["desligado", "waha"])
def test_simulador_404_fora_do_modo(monkeypatch, banco, modo):
    monkeypatch.setenv("WHATSAPP_MODO", modo)
    for metodo, caminho, corpo in [
        ("GET", "/simulador-whatsapp/telefones", None),
        ("GET", f"/simulador-whatsapp/conversas/{TEL_VICTOR}", None),
        ("POST", "/simulador-whatsapp/mensagens", {"telefone": TEL_VICTOR, "texto": "MENU"}),
        ("POST", "/simulador-whatsapp/mensagens", {}),
    ]:
        r = cliente.request(metodo, caminho, json=corpo)
        assert r.status_code == 404 and r.json() == {"detail": "Não encontrado"}, (metodo, caminho)


def test_simulador_telefones(simulador, victor, banco):
    novo_contato(victor, "Caio", telefone="(11) 98765-4321")
    r = cliente.get("/simulador-whatsapp/telefones")
    assert r.status_code == 200
    assert r.json() == {"itens": [
        {"telefone": TEL_CONTATO, "nome": "Caio", "tipo": "contato"},
        {"telefone": TEL_VICTOR, "nome": "victor", "tipo": "conta"},
    ]}


def test_simulador_conversa_e_envio(simulador, victor, banco):
    vazia = cliente.get(f"/simulador-whatsapp/conversas/{TEL_VICTOR}")
    assert vazia.status_code == 200
    assert vazia.json() == {"telefone": TEL_VICTOR, "nome": "victor", "mensagens": []}

    r = cliente.post("/simulador-whatsapp/mensagens", json={"telefone": TEL_VICTOR, "texto": "menu"})
    assert r.status_code == 200 and r.json() == {"respostas": 1}
    assert cliente.post("/simulador-whatsapp/mensagens", json={"telefone": TEL_VICTOR, "texto": "oi"}).json() == {
        "respostas": 0
    }
    # caminho com máscara e sem o DDI: normalizado
    conversa = cliente.get("/simulador-whatsapp/conversas/(11) 99123-4567").json()
    assert conversa["telefone"] == TEL_VICTOR and conversa["nome"] == "victor"
    assert [(m["direcao"], m["texto"][:20]) for m in conversa["mensagens"]] == [
        ("entrada", "menu"), ("saida", MENU[:20])
    ]
    assert set(conversa["mensagens"][0]) == {"id", "direcao", "texto", "criada_em"}

    # depois do envio (Enviada) continua aparecendo; Falhou não aparece
    from app.whatsapp.envio import enviar_pendentes

    assert enviar_pendentes() == 1
    with banco, banco.cursor() as cur:
        cur.execute("INSERT INTO mensagem_whatsapp (telefone, texto, direcao, evento, situacao)"
                    " VALUES (%s, 'falhou', 'saida', 'teste', 'Falhou')", (TEL_VICTOR,))
    textos = [m["texto"] for m in cliente.get(f"/simulador-whatsapp/conversas/{TEL_VICTOR}").json()["mensagens"]]
    assert len(textos) == 2 and "falhou" not in textos


def test_simulador_conversa_de_numero_desconhecido(simulador, banco):
    r = cliente.get("/simulador-whatsapp/conversas/5511900000000")
    assert r.status_code == 200
    assert r.json() == {"telefone": "5511900000000", "nome": None, "mensagens": []}


def test_simulador_contato_sem_conta(simulador, victor, banco, monkeypatch):
    monkeypatch.setenv("FRONTEND_URL", "http://front.teste")
    novo_contato(victor, "Caio", telefone="(11) 98765-4321")
    assert cliente.post("/simulador-whatsapp/mensagens", json={"telefone": TEL_CONTATO, "texto": "1"}).json() == {
        "respostas": 1
    }
    [_, saida] = cliente.get(f"/simulador-whatsapp/conversas/{TEL_CONTATO}").json()["mensagens"]
    assert saida["texto"] == (
        "O menu do Empresta Aí é para quem tem conta: com ela você cadastra e empresta seus objetos, pede emprestado e reserva o que outras pessoas oferecem.\nVocê continua recebendo aqui os avisos dos empréstimos registrados para você.\nSe quiser usar, crie sua conta em http://front.teste/criar-conta e informe este telefone em Minha conta.\nPara não receber mais avisos, responda SAIR."
    )
