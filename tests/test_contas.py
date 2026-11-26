"""HU18 — Gerenciar contas: RN02, RN63, RN64, RN66, RN67, RN74."""

import pytest
from fastapi.testclient import TestClient

from app.main import app

cliente = TestClient(app)


def entrar(login, senha):
    resposta = cliente.post("/auth/entrar", json={"login": login, "senha": senha})
    return resposta


def cab(login, senha):
    return {"Authorization": f"Bearer {entrar(login, senha).json()['access_token']}"}


@pytest.fixture
def admin(criar_conta):
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    return cab("admin", "admin123")


NOVA = {"email": "victor@exemplo.com", "username": "victor", "senha": "senha-forte-10", "perfil": "Dono"}


def cadastrar(admin, **mudancas):
    return cliente.post("/contas", json={**NOVA, **mudancas}, headers=admin)


# --- Cadastrar ---------------------------------------------------------------


def test_cadastrar_conta_de_dono(admin):
    resposta = cadastrar(admin)
    assert resposta.status_code == 201
    corpo = resposta.json()
    assert (corpo["email"], corpo["username"], corpo["perfil"], corpo["ativa"]) == ("victor@exemplo.com", "victor", "Dono", True)
    assert "senha" not in corpo and "senha_hash" not in corpo
    # a conta cadastrada consegue entrar (HU01)
    assert entrar("victor", "senha-forte-10").status_code == 200


def test_lista_de_contas(admin):
    cadastrar(admin)
    contas = cliente.get("/contas", headers=admin).json()
    assert [(c["username"], c["perfil"], c["ativa"]) for c in contas] == [("admin", "Administrador", True), ("victor", "Dono", True)]


@pytest.mark.parametrize(
    ("mudanca", "mensagem", "codigo"),
    [
        ({"email": "VICTOR@exemplo.com", "username": "outro"}, "Já existe uma conta com este e-mail", 409),
        ({"email": "outro@exemplo.com", "username": "Victor"}, "Já existe uma conta com este nome de usuário", 409),
    ],
)
def test_duplicados(admin, mudanca, mensagem, codigo):
    cadastrar(admin)
    resposta = cadastrar(admin, **mudanca)
    assert (resposta.status_code, resposta.json()) == (codigo, {"detail": mensagem})


USERNAME_INVALIDO = "O nome de usuário deve ter de 3 a 30 caracteres: letras sem acento, números, ponto, hífen ou sublinhado"


@pytest.mark.parametrize(
    ("mudanca", "mensagem"),
    [
        ({"username": "vi"}, USERNAME_INVALIDO),
        ({"username": "a" * 31}, USERNAME_INVALIDO),
        ({"username": "vítor"}, USERNAME_INVALIDO),
        ({"username": "victor@x"}, USERNAME_INVALIDO),
        ({"senha": "123456"}, "A senha deve ter pelo menos 8 caracteres"),
        ({"email": "ana@"}, "E-mail inválido"),
        ({"perfil": "Chefe"}, "Escolha o perfil: Administrador ou Dono"),
    ],
)
def test_validacoes(admin, mudanca, mensagem):
    resposta = cadastrar(admin, **mudanca)
    assert (resposta.status_code, resposta.json()) == (422, {"detail": mensagem})
    assert len(cliente.get("/contas", headers=admin).json()) == 1  # nada foi salvo


def test_pedido_fora_do_formato(admin):
    resposta = cliente.post("/contas", json={"email": "a@b.com"}, headers=admin)
    assert resposta.status_code == 422
    assert resposta.json() == {"detail": "Dados inválidos", "campos": ["perfil", "senha", "username"]}


# --- Alterar -----------------------------------------------------------------


def test_alterar_perfil_para_administrador(admin):
    conta = cadastrar(admin).json()
    resposta = cliente.patch(f"/contas/{conta['id']}", json={"perfil": "Administrador"}, headers=admin)
    assert resposta.json()["perfil"] == "Administrador"
    # na próxima ação, a conta já tem as opções de administrador
    assert cliente.get("/contas", headers=cab("victor", "senha-forte-10")).status_code == 200


def test_desativar_e_reativar(admin):
    conta = cadastrar(admin).json()
    sessao_victor = cab("victor", "senha-forte-10")
    cliente.patch(f"/contas/{conta['id']}", json={"ativa": False}, headers=admin)
    assert entrar("victor", "senha-forte-10").json() == {"detail": "Conta desativada. Fale com o administrador do sistema"}
    assert cliente.get("/auth/eu", headers=sessao_victor).status_code == 401  # perde acesso na próxima ação
    cliente.patch(f"/contas/{conta['id']}", json={"ativa": True}, headers=admin)
    assert entrar("victor", "senha-forte-10").status_code == 200


def test_redefinir_senha(admin):
    conta = cadastrar(admin).json()
    curta = cliente.patch(f"/contas/{conta['id']}", json={"senha": "curta"}, headers=admin)
    assert (curta.status_code, curta.json()) == (422, {"detail": "A senha deve ter pelo menos 8 caracteres"})
    cliente.patch(f"/contas/{conta['id']}", json={"senha": "nova-senha-123"}, headers=admin)
    assert entrar("victor", "senha-forte-10").status_code == 401
    assert entrar("victor", "nova-senha-123").status_code == 200


@pytest.mark.parametrize("mudanca", [{"ativa": False}, {"perfil": "Dono"}])
def test_ultimo_administrador(admin, mudanca):
    eu = cliente.get("/auth/eu", headers=admin).json()
    resposta = cliente.patch(f"/contas/{eu['id']}", json=mudanca, headers=admin)
    assert (resposta.status_code, resposta.json()) == (409, {"detail": "É preciso manter pelo menos um administrador ativo"})
    assert cliente.get(f"/contas/{eu['id']}", headers=admin).json()["perfil"] == "Administrador"


def test_com_outro_administrador_pode_deixar_de_ser_admin(admin):
    cadastrar(admin, perfil="Administrador")
    eu = cliente.get("/auth/eu", headers=admin).json()
    resposta = cliente.patch(f"/contas/{eu['id']}", json={"perfil": "Dono"}, headers=admin)
    assert resposta.status_code == 200


def test_admin_desativado_nao_conta_como_ativo(admin):
    outro = cadastrar(admin, perfil="Administrador").json()
    cliente.patch(f"/contas/{outro['id']}", json={"ativa": False}, headers=admin)
    eu = cliente.get("/auth/eu", headers=admin).json()
    assert cliente.patch(f"/contas/{eu['id']}", json={"ativa": False}, headers=admin).status_code == 409


def test_conta_inexistente(admin):
    resposta = cliente.patch("/contas/00000000-0000-0000-0000-000000000000", json={"ativa": False}, headers=admin)
    assert (resposta.status_code, resposta.json()) == (404, {"detail": "Conta não encontrada"})


# --- Só o administrador (RN64) -----------------------------------------------


def test_dono_nao_gerencia_contas(admin):
    cadastrar(admin)
    dono = cab("victor", "senha-forte-10")
    for resposta in (
        cliente.get("/contas", headers=dono),
        cliente.post("/contas", json={**NOVA, "email": "x@y.com", "username": "xyz"}, headers=dono),
    ):
        assert (resposta.status_code, resposta.json()) == (403, {"detail": "Você não tem permissão para esta ação"})


def test_visitante_nao_cria_conta(banco):
    assert cliente.post("/contas", json=NOVA).status_code == 401
