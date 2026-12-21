"""HU40, RN140: a própria conta troca a senha em "Minha conta", com a senha atual. As outras
sessões acabam; a de quem trocou continua, com o token novo de X-Token."""

import pytest
from fastapi.testclient import TestClient

from app.main import app

cliente = TestClient(app)
SENHA = "senha-forte-10"


def entrar(login, senha):
    return cliente.post("/auth/entrar", json={"login": login, "senha": senha})


def cabecalho(token):
    return {"Authorization": f"Bearer {token}"}


def trocar(headers, atual=SENHA, nova="senha-nova-123", confirmacao=None):
    corpo = {"senha_atual": atual, "nova_senha": nova, "confirmacao_senha": nova if confirmacao is None else confirmacao}
    return cliente.post("/auth/senha", json=corpo, headers=headers)


@pytest.fixture
def victor(criar_conta):
    return criar_conta("victor@exemplo.com", "victor", SENHA)


@pytest.fixture
def sessao(victor):
    return cabecalho(entrar("victor", SENHA).json()["access_token"])


def test_troca_a_senha_e_entra_com_a_nova(sessao):
    resposta = trocar(sessao)
    assert resposta.status_code == 204
    assert entrar("victor", SENHA).status_code == 401
    assert entrar("victor", "senha-nova-123").status_code == 200


def test_mantem_a_sessao_atual_e_encerra_as_outras(victor, sessao):
    outra = cabecalho(entrar("victor@exemplo.com", SENHA).json()["access_token"])
    resposta = trocar(sessao)
    assert resposta.status_code == 204
    novo = resposta.headers["X-Token"]
    assert "X-Token-Expira-Em" in resposta.headers
    # logo em seguida, no mesmo segundo: o token novo vale, os de antes não
    assert cliente.get("/auth/eu", headers=cabecalho(novo)).status_code == 200
    assert cliente.get("/auth/eu", headers=outra).status_code == 401
    assert cliente.get("/auth/eu", headers=sessao).status_code == 401


def test_erros_juntos_na_ordem_do_formulario(sessao):
    resposta = trocar(sessao, atual="errada-123", nova="curta", confirmacao="outra")
    assert resposta.status_code == 422
    assert resposta.json()["erros"] == [
        "Senha atual incorreta",
        "A senha deve ter pelo menos 8 caracteres",
        "As senhas não conferem",
    ]
    assert entrar("victor", SENHA).status_code == 200  # nada mudou


def test_senha_atual_vazia(sessao):
    resposta = trocar(sessao, atual="")
    assert resposta.status_code == 422
    assert resposta.json()["erros"] == ["Informe a senha atual"]


def test_nova_senha_longa(sessao):
    resposta = trocar(sessao, nova="a" * 73)
    assert resposta.json()["erros"] == ["A senha deve ter no máximo 72 caracteres"]


def test_nova_igual_a_atual(sessao):
    resposta = trocar(sessao, nova=SENHA)
    assert resposta.status_code == 422
    assert resposta.json()["erros"] == ["A nova senha deve ser diferente da atual"]


def test_senha_atual_errada_nao_revela_igualdade(sessao):
    # com a atual errada, não diz se a nova é igual à senha guardada
    resposta = trocar(sessao, atual="errada-123", nova=SENHA)
    assert resposta.json()["erros"] == ["Senha atual incorreta"]


def test_sessao_continua_valendo_depois_de_um_erro(sessao):
    trocar(sessao, atual="errada-123")
    assert cliente.get("/auth/eu", headers=sessao).status_code == 200


def test_exige_login():
    assert cliente.post("/auth/senha", json={"senha_atual": "a", "nova_senha": "b", "confirmacao_senha": "b"}).status_code == 401


def test_campo_a_mais_e_recusado(sessao):
    corpo = {"senha_atual": SENHA, "nova_senha": "senha-nova-123", "confirmacao_senha": "senha-nova-123", "conta_id": "x"}
    resposta = cliente.post("/auth/senha", json=corpo, headers=sessao)
    assert resposta.status_code == 422
    assert resposta.json()["detail"] == "Dados inválidos"


def test_convidado_e_conta_sem_comunidade_tambem_trocam(criar_conta):
    criar_conta("ana@exemplo.com", "ana", SENHA, situacao=None)
    sessao_ana = cabecalho(entrar("ana", SENHA).json()["access_token"])
    assert trocar(sessao_ana).status_code == 204
