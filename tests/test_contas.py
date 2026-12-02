"""HU18 — Gerenciar contas (só o administrador da plataforma): RN02, RN63, RN64, RN66, RN67, RN74.

A conta nasce com uma comunidade e um papel iniciais (participação já Aprovada), no lugar do
antigo perfil; `administrador_plataforma` é dado e tirado aqui, com a regra do último
administrador da plataforma ativo."""

import pytest
from fastapi.testclient import TestClient

from app.main import app

cliente = TestClient(app)
MSG_SEM_PERMISSAO = "Você não tem permissão para esta ação"
MSG_ULTIMO_ADMIN = "É preciso manter pelo menos um administrador da plataforma ativo"
CAMPOS_CONTA = {"id", "email", "username", "ativa", "administrador_plataforma", "criado_em"}


def entrar(login, senha):
    return cliente.post("/auth/entrar", json={"login": login, "senha": senha})


def cab(login, senha, comunidade=None):
    headers = {"Authorization": f"Bearer {entrar(login, senha).json()['access_token']}"}
    if comunidade is not None:
        headers["X-Comunidade"] = str(comunidade["id"])
    return headers


@pytest.fixture
def admin(criar_conta):
    """Administrador da plataforma (também Administrador da `comunidade` da fixture)."""
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    return cab("admin", "admin123")


@pytest.fixture
def nova(comunidade):
    return {
        "email": "victor@exemplo.com",
        "username": "victor",
        "senha": "senha-forte-10",
        "comunidade_id": str(comunidade["id"]),
        "papel": "Membro",
    }


def cadastrar(admin, nova, **mudancas):
    return cliente.post("/contas", json={**nova, **mudancas}, headers=admin)


def participacoes_da_conta(banco, conta_id):
    with banco.cursor() as cur:
        cur.execute(
            "SELECT comunidade_id, papel::text AS papel, situacao::text AS situacao FROM participacao WHERE conta_id = %s",
            (conta_id,),
        )
        linhas = cur.fetchall()
    banco.rollback()
    return linhas


# --- Cadastrar ---------------------------------------------------------------


def test_contas_da_plataforma_cadastrar_com_comunidade_e_papel(admin, nova, comunidade, banco):
    resposta = cadastrar(admin, nova)
    assert resposta.status_code == 201
    corpo = resposta.json()
    assert set(corpo) == CAMPOS_CONTA
    assert (corpo["email"], corpo["username"], corpo["ativa"], corpo["administrador_plataforma"]) == (
        "victor@exemplo.com", "victor", True, False
    )
    # participação já Aprovada, com o papel escolhido
    assert participacoes_da_conta(banco, corpo["id"]) == [
        {"comunidade_id": comunidade["id"], "papel": "Membro", "situacao": "Aprovada"}
    ]
    # a conta cadastrada já entra e trabalha na comunidade (HU01)
    sessao = entrar("victor", "senha-forte-10").json()["conta"]
    assert [(c["id"], c["papel"]) for c in sessao["comunidades"]] == [(str(comunidade["id"]), "Membro")]


def test_cadastrar_administrador_da_comunidade(admin, nova, comunidade, banco):
    corpo = cadastrar(admin, nova, papel="Administrador").json()
    assert participacoes_da_conta(banco, corpo["id"])[0]["papel"] == "Administrador"
    assert cliente.get("/participacoes", headers=cab("victor", "senha-forte-10", comunidade)).status_code == 200


def test_lista_de_contas(admin, nova):
    cadastrar(admin, nova)
    contas = cliente.get("/contas", headers=admin).json()
    assert all(set(c) == CAMPOS_CONTA for c in contas)
    assert [(c["username"], c["administrador_plataforma"], c["ativa"]) for c in contas] == [
        ("admin", True, True), ("victor", False, True)
    ]


@pytest.mark.parametrize(
    ("mudanca", "mensagem"),
    [
        ({"email": "VICTOR@exemplo.com", "username": "outro"}, "Já existe uma conta com este e-mail"),
        ({"email": "outro@exemplo.com", "username": "Victor"}, "Já existe uma conta com este nome de usuário"),
    ],
)
def test_duplicados(admin, nova, mudanca, mensagem):
    cadastrar(admin, nova)
    resposta = cadastrar(admin, nova, **mudanca)
    assert (resposta.status_code, resposta.json()) == (409, {"detail": mensagem})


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
        ({"comunidade_id": ""}, "Escolha a comunidade"),
        ({"comunidade_id": "00000000-0000-0000-0000-000000000000"}, "Escolha a comunidade"),
        ({"papel": "Dono"}, "Escolha o papel: Administrador ou Membro"),
    ],
)
def test_validacoes(admin, nova, mudanca, mensagem):
    resposta = cadastrar(admin, nova, **mudanca)
    assert (resposta.status_code, resposta.json()["detail"]) == (422, mensagem)
    assert len(cliente.get("/contas", headers=admin).json()) == 1  # nada foi salvo


def test_senha_acima_de_72_bytes(admin, nova):
    resposta = cadastrar(admin, nova, senha="a" * 73)
    assert (resposta.status_code, resposta.json()["detail"]) == (422, "A senha deve ter no máximo 72 caracteres")
    assert cadastrar(admin, nova, senha="a" * 72).status_code == 201


def test_comunidade_desativada_nao_serve(admin, nova, comunidade, banco):
    with banco, banco.cursor() as cur:
        cur.execute("UPDATE comunidade SET ativa = false WHERE id = %s", (comunidade["id"],))
    resposta = cadastrar(admin, nova)
    assert (resposta.status_code, resposta.json()["detail"]) == (422, "Escolha a comunidade")


def test_pedido_fora_do_formato(admin):
    resposta = cliente.post("/contas", json={"email": "a@b.com"}, headers=admin)
    assert resposta.status_code == 422
    assert resposta.json() == {"detail": "Dados inválidos", "campos": ["comunidade_id", "papel", "senha", "username"]}


def test_perfil_nao_existe_mais(admin, nova):
    resposta = cadastrar(admin, nova, perfil="Dono")
    assert (resposta.status_code, resposta.json()["detail"]) == (422, "Dados inválidos")
    conta = cadastrar(admin, nova).json()
    alteracao = cliente.patch(f"/contas/{conta['id']}", json={"perfil": "Administrador"}, headers=admin)
    assert (alteracao.status_code, alteracao.json()["detail"]) == (422, "Dados inválidos")


# --- Alterar -----------------------------------------------------------------


def test_dar_e_tirar_administrador_da_plataforma(admin, nova):
    conta = cadastrar(admin, nova).json()
    resposta = cliente.patch(f"/contas/{conta['id']}", json={"administrador_plataforma": True}, headers=admin)
    assert resposta.json()["administrador_plataforma"] is True
    # na próxima ação, a conta já tem as opções da plataforma
    sessao_victor = cab("victor", "senha-forte-10")
    assert cliente.get("/contas", headers=sessao_victor).status_code == 200
    cliente.patch(f"/contas/{conta['id']}", json={"administrador_plataforma": False}, headers=admin)
    assert cliente.get("/contas", headers=sessao_victor).status_code == 403


def test_desativar_e_reativar(admin, nova):
    conta = cadastrar(admin, nova).json()
    sessao_victor = cab("victor", "senha-forte-10")
    cliente.patch(f"/contas/{conta['id']}", json={"ativa": False}, headers=admin)
    assert entrar("victor", "senha-forte-10").json() == {"detail": "Conta desativada. Fale com o administrador do sistema"}
    assert cliente.get("/auth/eu", headers=sessao_victor).status_code == 401  # perde acesso na próxima ação
    cliente.patch(f"/contas/{conta['id']}", json={"ativa": True}, headers=admin)
    assert entrar("victor", "senha-forte-10").status_code == 200


def test_redefinir_senha(admin, nova):
    conta = cadastrar(admin, nova).json()
    curta = cliente.patch(f"/contas/{conta['id']}", json={"senha": "curta"}, headers=admin)
    assert (curta.status_code, curta.json()) == (422, {"detail": "A senha deve ter pelo menos 8 caracteres"})
    cliente.patch(f"/contas/{conta['id']}", json={"senha": "nova-senha-123"}, headers=admin)
    assert entrar("victor", "senha-forte-10").status_code == 401
    assert entrar("victor", "nova-senha-123").status_code == 200


@pytest.mark.parametrize("mudanca", [{"ativa": False}, {"administrador_plataforma": False}])
def test_ultimo_administrador_da_plataforma(admin, mudanca):
    eu = cliente.get("/auth/eu", headers=admin).json()
    resposta = cliente.patch(f"/contas/{eu['id']}", json=mudanca, headers=admin)
    assert (resposta.status_code, resposta.json()) == (409, {"detail": MSG_ULTIMO_ADMIN})
    detalhe = cliente.get(f"/contas/{eu['id']}", headers=admin).json()
    assert (detalhe["administrador_plataforma"], detalhe["ativa"]) == (True, True)


def test_com_outro_administrador_pode_deixar_de_ser_admin(admin, nova):
    outro = cadastrar(admin, nova).json()
    cliente.patch(f"/contas/{outro['id']}", json={"administrador_plataforma": True}, headers=admin)
    eu = cliente.get("/auth/eu", headers=admin).json()
    resposta = cliente.patch(f"/contas/{eu['id']}", json={"administrador_plataforma": False}, headers=admin)
    assert resposta.status_code == 200


def test_admin_desativado_nao_conta_como_ativo(admin, nova):
    outro = cadastrar(admin, nova).json()
    cliente.patch(f"/contas/{outro['id']}", json={"administrador_plataforma": True}, headers=admin)
    cliente.patch(f"/contas/{outro['id']}", json={"ativa": False}, headers=admin)
    eu = cliente.get("/auth/eu", headers=admin).json()
    assert cliente.patch(f"/contas/{eu['id']}", json={"ativa": False}, headers=admin).status_code == 409
    # reativar um administrador desativado não esbarra na regra
    assert cliente.patch(f"/contas/{outro['id']}", json={"ativa": True}, headers=admin).status_code == 200
    assert cliente.patch(f"/contas/{eu['id']}", json={"ativa": False}, headers=admin).status_code == 200


def test_conta_inexistente(admin):
    resposta = cliente.patch("/contas/00000000-0000-0000-0000-000000000000", json={"ativa": False}, headers=admin)
    assert (resposta.status_code, resposta.json()) == (404, {"detail": "Conta não encontrada"})


# --- Só o administrador da plataforma (RN64) ---------------------------------


def test_membro_e_admin_de_comunidade_nao_gerenciam_contas(admin, nova, comunidade):
    cadastrar(admin, nova)
    cadastrar(admin, nova, email="chefe@exemplo.com", username="chefe", papel="Administrador")
    for headers in (cab("victor", "senha-forte-10", comunidade), cab("chefe", "senha-forte-10", comunidade)):
        conta = cliente.get("/auth/eu", headers=headers).json()
        for resposta in (
            cliente.get("/contas", headers=headers),
            cliente.post("/contas", json={**nova, "email": "x@y.com", "username": "xyz"}, headers=headers),
            cliente.patch(f"/contas/{conta['id']}", json={"senha": "outra-senha-1"}, headers=headers),
        ):
            assert (resposta.status_code, resposta.json()) == (403, {"detail": MSG_SEM_PERMISSAO})


def test_visitante_nao_cria_conta(banco, nova):
    assert cliente.post("/contas", json=nova).status_code == 401
