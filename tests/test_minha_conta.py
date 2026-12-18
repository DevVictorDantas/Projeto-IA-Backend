"""Minha conta: telefone e avisos pelo WhatsApp (PATCH /auth/eu) e os campos novos da sessão."""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from conftest import entrar_api

SENHA = "senha-forte-10"
MSG_TELEFONE = "Telefone inválido"
MSG_SEM_TELEFONE = "Informe o telefone para receber avisos pelo WhatsApp"
MSG_EM_USO = "Este telefone já está em uso por outra conta"


def patch(api, **corpo):
    return api.cliente.patch("/auth/eu", json=corpo, headers={"Authorization": api.headers["Authorization"]})


def test_sessao_traz_telefone_e_avisos(dono):
    eu = dono.get("/auth/eu").json()
    assert (eu["telefone"], eu["avisos_whatsapp"]) == (None, False)
    entrada = TestClient(app).post("/auth/entrar", json={"login": "victor", "senha": SENHA}).json()
    assert (entrada["conta"]["telefone"], entrada["conta"]["avisos_whatsapp"]) == (None, False)


def test_salvar_telefone_e_avisos(dono):
    resposta = patch(dono, telefone="(11) 98765-4321", avisos_whatsapp=True)
    assert resposta.status_code == 200, resposta.json()
    corpo = resposta.json()
    assert (corpo["telefone"], corpo["avisos_whatsapp"]) == ("5511987654321", True)
    assert corpo["username"] == "victor" and corpo["comunidades"]  # mesmo formato de /auth/eu
    assert dono.get("/auth/eu").json()["telefone"] == "5511987654321"


def test_sem_x_comunidade_funciona(dono):
    assert patch(dono, telefone="11987654321").status_code == 200


@pytest.mark.parametrize("enviado", ["5511987654321", "+55 (11) 98765-4321", "11 98765-4321"])
def test_aceita_com_e_sem_ddi(dono, enviado):
    assert patch(dono, telefone=enviado).json()["telefone"] == "5511987654321"


def test_so_um_campo_mantem_o_outro(dono):
    patch(dono, telefone="11987654321", avisos_whatsapp=True)
    assert patch(dono, avisos_whatsapp=False).json()["telefone"] == "5511987654321"
    patch(dono, avisos_whatsapp=True)
    assert patch(dono, telefone="11912345678").json()["avisos_whatsapp"] is True


def test_telefone_vazio_vira_null_e_desliga_avisos(dono):
    patch(dono, telefone="11987654321", avisos_whatsapp=True)
    corpo = patch(dono, telefone="  ").json()
    assert (corpo["telefone"], corpo["avisos_whatsapp"]) == (None, False)


@pytest.mark.parametrize("telefone", ["123", "abc 1234-5678", "1198765432100000"])
def test_telefone_invalido_422(dono, telefone):
    resposta = patch(dono, telefone=telefone)
    assert resposta.status_code == 422
    assert resposta.json() == {"detail": MSG_TELEFONE, "erros": [MSG_TELEFONE]}


def test_avisos_sem_telefone_422(dono):
    resposta = patch(dono, avisos_whatsapp=True)
    assert resposta.status_code == 422
    assert resposta.json() == {"detail": MSG_SEM_TELEFONE, "erros": [MSG_SEM_TELEFONE]}
    resposta = patch(dono, telefone="", avisos_whatsapp=True)
    assert resposta.json()["erros"] == [MSG_SEM_TELEFONE]
    assert dono.get("/auth/eu").json()["avisos_whatsapp"] is False


def test_telefone_de_outra_conta_409_inclusive_sem_o_nono_digito(dono, criar_conta):
    criar_conta("ana@exemplo.com", "ana", SENHA)
    ana = entrar_api("ana", SENHA)
    assert patch(ana, telefone="11987654321").status_code == 200
    for enviado in ("(11) 98765-4321", "551187654321"):
        resposta = patch(dono, telefone=enviado)
        assert resposta.status_code == 409
        assert resposta.json() == {"detail": MSG_EM_USO, "erros": [MSG_EM_USO]}
    assert patch(ana, telefone="11987654321").status_code == 200  # o próprio número de novo


def test_exige_login():
    assert TestClient(app).patch("/auth/eu", json={"telefone": "11987654321"}).status_code == 401


def test_avisos_tipo_errado_422(dono):
    resposta = patch(dono, avisos_whatsapp=[1])
    assert resposta.status_code == 422 and resposta.json()["detail"] == "Dados inválidos"
