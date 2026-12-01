"""HU01/RN77 — O visitante cria a própria conta: "Sou dono" (perfil Dono) ou "Peguei emprestado" (perfil Contato)."""

import pytest
from fastapi.testclient import TestClient

from app.main import app

cliente = TestClient(app)

NOVA = {
    "email": "victor@exemplo.com", "username": "victor", "senha": "senha-forte-10", "confirmacao_senha": "senha-forte-10",
    "tipo": "dono",
}


def criar(**mudancas):
    return cliente.post("/auth/criar-conta", json={**NOVA, **mudancas})


def test_visitante_cria_conta_de_dono_sem_login(banco):
    resposta = criar()
    assert resposta.status_code == 201
    corpo = resposta.json()
    assert (corpo["email"], corpo["username"], corpo["perfil"]) == ("victor@exemplo.com", "victor", "Dono")
    assert "senha" not in corpo and "senha_hash" not in corpo
    assert "access_token" not in corpo  # depois de criar, a pessoa entra pela tela de entrar
    entrou = cliente.post("/auth/entrar", json={"login": "Victor", "senha": "senha-forte-10"})
    assert entrou.status_code == 200
    assert entrou.json()["conta"]["perfil"] == "Dono"


def test_visitante_nao_escolhe_o_perfil(banco):
    resposta = criar(perfil="Administrador")
    assert resposta.status_code == 422
    assert resposta.json()["detail"] == "Dados inválidos"
    assert cliente.post("/auth/entrar", json={"login": "victor", "senha": "senha-forte-10"}).status_code == 401


def test_confirmacao_diferente_da_senha(banco):
    resposta = criar(confirmacao_senha="outra-senha-10")
    assert resposta.status_code == 422
    assert resposta.json()["erros"] == ["As senhas não conferem"]
    assert cliente.post("/auth/entrar", json={"login": "victor", "senha": "senha-forte-10"}).status_code == 401


def test_mostra_todos_os_erros_de_uma_vez(banco):
    resposta = criar(email="sem-arroba", username="v", senha="curta", confirmacao_senha="outra")
    assert resposta.status_code == 422
    assert resposta.json()["erros"] == [
        "E-mail inválido",
        "O nome de usuário deve ter de 3 a 30 caracteres: letras sem acento, números, ponto, hífen ou sublinhado",
        "A senha deve ter pelo menos 8 caracteres",
        "As senhas não conferem",
    ]


def test_senha_acima_do_limite_do_bcrypt(banco):
    longa = "a" * 73
    resposta = criar(senha=longa, confirmacao_senha=longa)
    assert resposta.json()["erros"] == ["A senha deve ter no máximo 72 caracteres"]


@pytest.mark.parametrize(
    ("mudanca", "erros"),
    [
        ({"email": "VICTOR@exemplo.com", "username": "outro"}, ["Já existe uma conta com este e-mail"]),
        ({"email": "outro@exemplo.com", "username": "Victor"}, ["Já existe uma conta com este nome de usuário"]),
        ({"email": "Victor@Exemplo.com", "username": "VICTOR"}, ["Já existe uma conta com este e-mail", "Já existe uma conta com este nome de usuário"]),
    ],
)
def test_email_ou_usuario_ja_usados(banco, mudanca, erros):
    assert criar().status_code == 201
    resposta = criar(**mudanca)
    assert resposta.status_code == 409
    assert resposta.json()["erros"] == erros


def test_espacos_em_volta_sao_ignorados(banco):
    resposta = criar(email="  victor@exemplo.com ", username=" victor ")
    assert resposta.status_code == 201
    assert resposta.json()["username"] == "victor"
