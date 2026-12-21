"""HU01/RN77 — O visitante cria a própria conta escolhendo a comunidade: a conta nasce ativa, com
participação Pendente e papel Membro, e só entra depois que o administrador da comunidade aprova."""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import app

cliente = TestClient(app)

NOVA = {
    "email": "victor@exemplo.com", "username": "victor", "nome_completo": "Victor Dantas",
    "senha": "senha-forte-10", "confirmacao_senha": "senha-forte-10",
}
MSG_AGUARDANDO = "Seu cadastro ainda está aguardando aprovação"


@pytest.fixture
def criar(comunidade):
    """POST /auth/criar-conta com os dados de NOVA, na comunidade de teste, e as mudanças pedidas."""

    def _criar(**mudancas):
        return cliente.post("/auth/criar-conta", json={**NOVA, "comunidade_id": str(comunidade["id"]), **mudancas})

    return _criar


def entrar(login="victor"):
    return cliente.post("/auth/entrar", json={"login": login, "senha": "senha-forte-10"})


def test_criar_conta_fica_pendente(criar, comunidade, banco):
    resposta = criar()
    assert resposta.status_code == 201
    corpo = resposta.json()
    assert corpo == {
        "id": corpo["id"], "email": "victor@exemplo.com", "username": "victor",
        "comunidade": {"id": str(comunidade["id"]), "nome": "Comunidade teste"},
    }
    assert "access_token" not in corpo  # depois de criar, a pessoa espera a aprovação
    with banco.cursor() as cur:
        cur.execute(
            "SELECT p.papel::text AS papel, p.situacao::text AS situacao, c.ativa, c.administrador_plataforma"
            " FROM participacao p JOIN conta c ON c.id = p.conta_id WHERE p.conta_id = %s",
            (corpo["id"],),
        )
        assert cur.fetchall() == [{"papel": "Membro", "situacao": "Pendente", "ativa": True, "administrador_plataforma": False}]
    banco.rollback()
    negado = entrar("Victor")
    assert (negado.status_code, negado.json()) == (401, {"detail": MSG_AGUARDANDO})


def test_aprovado_entra(criar, banco):
    conta_id = criar().json()["id"]
    with banco, banco.cursor() as cur:
        cur.execute("UPDATE participacao SET situacao = 'Aprovada' WHERE conta_id = %s", (conta_id,))
    entrou = entrar()
    assert entrou.status_code == 200
    assert [c["nome"] for c in entrou.json()["conta"]["comunidades"]] == ["Comunidade teste"]


@pytest.fixture
def inativa(banco):
    with banco, banco.cursor() as cur:
        cur.execute("INSERT INTO comunidade (nome, ativa) VALUES ('Comunidade fechada', false) RETURNING id")
        return cur.fetchone()["id"]


@pytest.mark.parametrize("escolha", ["sem-campo", None, "", "   ", "nao-e-uuid", "inexistente", "inativa"])
def test_criar_conta_sem_comunidade(criar, inativa, escolha):
    valores = {"inexistente": str(uuid.uuid4()), "inativa": str(inativa)}
    mudancas = {"confirmacao_senha": "outra-senha-10", "comunidade_id": valores.get(escolha, escolha)}
    if escolha == "sem-campo":
        corpo = {**NOVA, "confirmacao_senha": "outra-senha-10"}
        resposta = cliente.post("/auth/criar-conta", json=corpo)
    else:
        resposta = criar(**mudancas)
    assert resposta.status_code == 422
    assert resposta.json()["erros"] == ["As senhas não conferem", "Escolha a comunidade"]
    assert entrar().status_code == 401  # nada foi salvo
    assert entrar().json()["detail"] == "Usuário ou senha incorretos"


@pytest.mark.parametrize(
    "campo", [{"tipo": "dono"}, {"tipo": "peguei_emprestado"}, {"perfil": "Administrador"}]
)
def test_criar_conta_campos_antigos_422(criar, campo):
    resposta = criar(**campo)
    assert resposta.status_code == 422
    assert resposta.json()["detail"] == "Dados inválidos"
    assert entrar().json()["detail"] == "Usuário ou senha incorretos"  # nada foi salvo


def test_confirmacao_diferente_da_senha(criar):
    resposta = criar(confirmacao_senha="outra-senha-10")
    assert resposta.status_code == 422
    assert resposta.json()["erros"] == ["As senhas não conferem"]
    assert entrar().status_code == 401


def test_mostra_todos_os_erros_de_uma_vez(criar):
    resposta = criar(email="sem-arroba", username="v", senha="curta", confirmacao_senha="outra", comunidade_id="")
    assert resposta.status_code == 422
    assert resposta.json()["erros"] == [
        "E-mail inválido",
        "O nome de usuário deve ter de 3 a 30 caracteres: letras sem acento, números, ponto, hífen ou sublinhado",
        "A senha deve ter pelo menos 8 caracteres",
        "As senhas não conferem",
        "Escolha a comunidade",
    ]


def test_senha_acima_do_limite_do_bcrypt(criar):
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
def test_email_ou_usuario_ja_usados(criar, mudanca, erros):
    assert criar().status_code == 201
    resposta = criar(**mudanca)
    assert resposta.status_code == 409
    assert resposta.json()["erros"] == erros


def test_espacos_em_volta_sao_ignorados(criar, comunidade):
    resposta = criar(email="  victor@exemplo.com ", username=" victor ", comunidade_id=f"  {comunidade['id']} ")
    assert resposta.status_code == 201
    assert resposta.json()["username"] == "victor"
