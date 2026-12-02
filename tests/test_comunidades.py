"""Comunidades da plataforma (HU27): criar, listar, renomear, ativar/desativar e indicar
administradores. Só o administrador da plataforma (o administrador da comunidade não cria
comunidades nem vê as outras)."""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from conftest import na_comunidade

cliente = TestClient(app)
SENHA = "senha-forte-10"
MSG_SEM_PERMISSAO = "Você não tem permissão para esta ação"
MSG_NOME_VAZIO = "Informe o nome da comunidade"
MSG_NOME_USADO = "Já existe uma comunidade com este nome"


# --- ajudantes ---------------------------------------------------------------------------------


def nova_comunidade(banco, nome, ativa=True):
    with banco, banco.cursor() as cur:
        cur.execute("INSERT INTO comunidade (nome, ativa) VALUES (%s, %s) RETURNING id, nome", (nome, ativa))
        linha = cur.fetchone()
        cur.execute("SELECT criar_permissoes_padrao(%s)", (linha["id"],))
    return linha


def nova_conta(banco, username, plataforma=False):
    from app.seguranca import gerar_hash_senha

    with banco, banco.cursor() as cur:
        cur.execute(
            "INSERT INTO conta (email, username, senha_hash, administrador_plataforma) VALUES (%s, %s, %s, %s)"
            " RETURNING id, email, username",
            (f"{username}@exemplo.com", username, gerar_hash_senha(SENHA), plataforma),
        )
        return cur.fetchone()


def participar(banco, conta, comunidade, papel="Membro", situacao="Aprovada"):
    with banco, banco.cursor() as cur:
        cur.execute(
            "INSERT INTO participacao (conta_id, comunidade_id, papel, situacao) VALUES (%s, %s, %s, %s) RETURNING id",
            (conta["id"], comunidade["id"], papel, situacao),
        )
        return cur.fetchone()["id"]


def participacao_no_banco(banco, conta, comunidade):
    with banco.cursor() as cur:
        cur.execute(
            "SELECT papel::text AS papel, situacao::text AS situacao FROM participacao"
            " WHERE conta_id = %s AND comunidade_id = %s",
            (conta["id"], comunidade["id"]),
        )
        linha = cur.fetchone()
    banco.rollback()
    return linha


def entrar(login):
    return cliente.post("/auth/entrar", json={"login": login, "senha": SENHA})


def sessao(login, comunidade=None) -> dict:
    resposta = entrar(login)
    assert resposta.status_code == 200, resposta.json()
    headers = {"Authorization": f"Bearer {resposta.json()['access_token']}"}
    if comunidade is not None:
        headers["X-Comunidade"] = str(comunidade["id"])
    return headers


@pytest.fixture
def cenario(banco):
    """Plataforma (TI) sem participação, comunidade A com admin e membro, comunidade B com membro."""
    a = nova_comunidade(banco, "Comunidade A")
    b = nova_comunidade(banco, "Comunidade B")
    nova_conta(banco, "suporte", plataforma=True)
    admin_a = nova_conta(banco, "admin_a")
    membro_a = nova_conta(banco, "membro_a")
    membro_b = nova_conta(banco, "membro_b")
    participar(banco, admin_a, a, papel="Administrador")
    participar(banco, membro_a, a)
    participar(banco, membro_b, b)
    return {"a": a, "b": b, "admin_a": admin_a, "membro_a": membro_a, "membro_b": membro_b, "ti": sessao("suporte")}


# --- criar (HU27) ------------------------------------------------------------------------------


def test_criar_comunidade(cenario, banco):
    ti = cenario["ti"]
    resposta = cliente.post("/comunidades", json={"nome": "  Residencial Aurora  "}, headers=ti)
    assert resposta.status_code == 201
    corpo = resposta.json()
    assert set(corpo) == {"id", "nome", "ativa", "pessoal"}
    assert (corpo["nome"], corpo["ativa"]) == ("Residencial Aurora", True)

    # já existe (outra caixa)
    repetida = cliente.post("/comunidades", json={"nome": "residencial AURORA"}, headers=ti)
    assert (repetida.status_code, repetida.json()["detail"]) == (409, MSG_NOME_USADO)
    # vazio
    for nome in ("", "   "):
        vazio = cliente.post("/comunidades", json={"nome": nome}, headers=ti)
        assert (vazio.status_code, vazio.json()["detail"]) == (422, MSG_NOME_VAZIO)

    # a nova comunidade tem as permissões padrão (Administrador: tudo; Membro: os módulos do dono)
    with na_comunidade(banco, corpo["id"]) as cur:
        cur.execute(
            "SELECT papel::text AS papel, modulo::text AS modulo, cadastrar, consultar, editar, excluir, exclusivo_dono"
            " FROM permissao_papel WHERE comunidade_id = %s",
            (corpo["id"],),
        )
        marcas = {(l["papel"], l["modulo"]): l for l in cur.fetchall()}
    assert len(marcas) == 10
    assert marcas[("Administrador", "objetos")]["exclusivo_dono"] is True
    assert marcas[("Membro", "objetos")]["excluir"] is True and marcas[("Membro", "objetos")]["exclusivo_dono"] is False
    assert marcas[("Membro", "peguei_emprestado")]["editar"] is False

    # aparece na busca pública e na lista da plataforma
    assert [c["nome"] for c in cliente.get("/comunidades/busca", params={"q": "auro"}).json()] == ["Residencial Aurora"]
    lista = cliente.get("/comunidades", headers=ti).json()
    assert [c["nome"] for c in lista] == ["Comunidade A", "Comunidade B", "Residencial Aurora"]


def test_membro_e_admin_de_comunidade_nao_gerenciam_comunidades(cenario):
    a = cenario["a"]
    for login in ("admin_a", "membro_a"):
        headers = sessao(login, a)
        for resposta in (
            cliente.get("/comunidades", headers=headers),
            cliente.post("/comunidades", json={"nome": "Outra"}, headers=headers),
            cliente.patch(f"/comunidades/{a['id']}", json={"nome": "Renomeada"}, headers=headers),
            cliente.post(f"/comunidades/{a['id']}/administradores", json={"login": "membro_a"}, headers=headers),
        ):
            assert (resposta.status_code, resposta.json()["detail"]) == (403, MSG_SEM_PERMISSAO)


def test_lista_de_comunidades(cenario, banco):
    pendente = nova_conta(banco, "pendente")
    participar(banco, pendente, cenario["a"], situacao="Pendente")
    suspenso = nova_conta(banco, "suspenso")
    participar(banco, suspenso, cenario["a"], situacao="Suspensa")
    lista = cliente.get("/comunidades", headers=cenario["ti"]).json()
    assert lista == [
        {"id": str(cenario["a"]["id"]), "nome": "Comunidade A", "ativa": True, "pessoal": False, "membros": 3, "pendentes": 1},  # admin, membro e o suspenso
        {"id": str(cenario["b"]["id"]), "nome": "Comunidade B", "ativa": True, "pessoal": False, "membros": 1, "pendentes": 0},
    ]


def test_renomear_comunidade(cenario):
    ti, a = cenario["ti"], cenario["a"]
    resposta = cliente.patch(f"/comunidades/{a['id']}", json={"nome": "Condomínio Aurora"}, headers=ti)
    assert resposta.status_code == 200
    assert resposta.json() == {"id": str(a["id"]), "nome": "Condomínio Aurora", "ativa": True, "pessoal": False}
    # mesmo nome com outra caixa na própria comunidade: pode
    assert cliente.patch(f"/comunidades/{a['id']}", json={"nome": "CONDOMÍNIO AURORA"}, headers=ti).status_code == 200
    repetido = cliente.patch(f"/comunidades/{a['id']}", json={"nome": "comunidade b"}, headers=ti)
    assert (repetido.status_code, repetido.json()["detail"]) == (409, MSG_NOME_USADO)
    vazio = cliente.patch(f"/comunidades/{a['id']}", json={"nome": " "}, headers=ti)
    assert (vazio.status_code, vazio.json()["detail"]) == (422, MSG_NOME_VAZIO)
    inexistente = cliente.patch("/comunidades/00000000-0000-0000-0000-000000000000", json={"ativa": False}, headers=ti)
    assert inexistente.status_code == 404


def test_desativar_comunidade(cenario):
    ti, a = cenario["ti"], cenario["a"]
    sessao_membro = sessao("membro_a", a)  # sessão aberta antes da desativação
    assert cliente.get("/painel", headers=sessao_membro).status_code == 200

    resposta = cliente.patch(f"/comunidades/{a['id']}", json={"ativa": False}, headers=ti)
    assert resposta.json() == {"id": str(a["id"]), "nome": "Comunidade A", "ativa": False, "pessoal": False}

    # membros dela recebem 403 com o X-Comunidade dela
    for headers in (sessao_membro, sessao("admin_a", a)):
        recusado = cliente.get("/painel", headers=headers)
        assert (recusado.status_code, recusado.json()["detail"]) == (403, MSG_SEM_PERMISSAO)
    # some da busca e das comunidades do login; a B continua
    assert cliente.get("/comunidades/busca", params={"q": "Comunidade"}).json() == [
        {"id": str(cenario["b"]["id"]), "nome": "Comunidade B"}
    ]
    assert entrar("membro_a").json()["conta"]["comunidades"] == []
    assert [c["nome"] for c in entrar("suporte").json()["conta"]["comunidades"]] == ["Comunidade B"]
    # a plataforma continua vendo e pode reativar
    assert [c["ativa"] for c in cliente.get("/comunidades", headers=ti).json()] == [False, True]
    cliente.patch(f"/comunidades/{a['id']}", json={"ativa": True}, headers=ti)
    assert cliente.get("/painel", headers=sessao_membro).status_code == 200


# --- indicar administrador --------------------------------------------------------------------


def test_indicar_administrador(cenario, banco):
    ti, a = cenario["ti"], cenario["a"]
    nova = nova_conta(banco, "nova")  # conta sem participação nenhuma

    # por e-mail (sem diferenciar maiúsculas): conta sem participação → criada Aprovada Administrador
    resposta = cliente.post(f"/comunidades/{a['id']}/administradores", json={"login": "NOVA@exemplo.com"}, headers=ti)
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert (corpo["conta_id"], corpo["username"], corpo["papel"], corpo["situacao"]) == (
        str(nova["id"]), "nova", "Administrador", "Aprovada"
    )
    assert participacao_no_banco(banco, nova, a) == {"papel": "Administrador", "situacao": "Aprovada"}

    # por username: Membro Aprovado → promovido
    cliente.post(f"/comunidades/{a['id']}/administradores", json={"login": "Membro_A"}, headers=ti)
    assert participacao_no_banco(banco, cenario["membro_a"], a) == {"papel": "Administrador", "situacao": "Aprovada"}
    # e o promovido já administra a comunidade
    assert cliente.get("/participacoes", headers=sessao("membro_a", a)).status_code == 200

    # participação Pendente ou Suspensa também vira Aprovada Administrador
    pendente = nova_conta(banco, "pendente")
    participar(banco, pendente, a, situacao="Pendente")
    suspenso = nova_conta(banco, "suspenso")
    participar(banco, suspenso, a, situacao="Suspensa")
    for conta in (pendente, suspenso):
        cliente.post(f"/comunidades/{a['id']}/administradores", json={"login": conta["username"]}, headers=ti)
        assert participacao_no_banco(banco, conta, a) == {"papel": "Administrador", "situacao": "Aprovada"}

    # não mexe nas outras comunidades da conta
    assert participacao_no_banco(banco, cenario["membro_b"], cenario["b"]) == {"papel": "Membro", "situacao": "Aprovada"}

    # login inexistente
    nada = cliente.post(f"/comunidades/{a['id']}/administradores", json={"login": "ninguem"}, headers=ti)
    assert (nada.status_code, nada.json()["detail"]) == (404, "Conta não encontrada")
    # comunidade inexistente
    sem_comunidade = cliente.post(
        "/comunidades/00000000-0000-0000-0000-000000000000/administradores", json={"login": "nova"}, headers=ti
    )
    assert sem_comunidade.status_code == 404


def test_busca_publica_continua_funcionando(cenario):
    resposta = cliente.get("/comunidades/busca", params={"q": "comunidade"})
    assert resposta.status_code == 200
    assert [c["nome"] for c in resposta.json()] == ["Comunidade A", "Comunidade B"]
