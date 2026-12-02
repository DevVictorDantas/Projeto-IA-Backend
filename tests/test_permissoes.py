"""Permissões por papel, módulo e comunidade — FORA DA ESPEC (RN68–RN70; tela de permissões do
administrador da comunidade ou da plataforma). Cada comunidade tem as próprias marcas para os papéis
Administrador e Membro, lidas e gravadas na comunidade do X-Comunidade."""

from typing import Annotated
from uuid import UUID

import pytest
from fastapi import APIRouter, Depends, HTTPException
from fastapi.testclient import TestClient
from psycopg2 import sql

from app.db import get_conexao
from app.main import app
from app.seguranca import Acesso, exigir_permissao, gerar_hash_senha
from conftest import na_comunidade

cliente = TestClient(app)

# --- Rotas de teste que usam exigir_permissao como as rotas de dados vão usar -----------------

rotas = APIRouter(prefix="/_teste")


@rotas.get("/objetos")
def _listar(acesso: Annotated[Acesso, Depends(exigir_permissao("objetos", "consultar"))], conexao=Depends(get_conexao)):
    condicao, params = acesso.filtro_conta("conta_id")
    with conexao.cursor() as cur:
        cur.execute(sql.SQL("SELECT nome FROM objeto WHERE {} ORDER BY nome").format(condicao), params)
        return [linha["nome"] for linha in cur.fetchall()]


@rotas.post("/objetos")
def _cadastrar(nome: str, acesso: Annotated[Acesso, Depends(exigir_permissao("objetos", "cadastrar"))], conexao=Depends(get_conexao)):
    with conexao.cursor() as cur:
        cur.execute(
            "INSERT INTO objeto (conta_id, nome, categoria, estado_conservacao) VALUES (%s, %s, 'CD', 'Bom')"
            " RETURNING id, conta_id",
            (acesso.conta_alvo, nome),
        )
        return cur.fetchone()


@rotas.delete("/objetos/{objeto_id}")
def _excluir(objeto_id: UUID, acesso: Annotated[Acesso, Depends(exigir_permissao("objetos", "excluir"))], conexao=Depends(get_conexao)):
    with conexao.cursor() as cur:
        cur.execute("SELECT conta_id FROM objeto WHERE id = %s", (objeto_id,))
        linha = cur.fetchone()
        if linha is None or not acesso.pode_agir_na_conta(linha["conta_id"]):
            raise HTTPException(404, "Objeto não encontrado")  # outra conta: tratado como inexistente (RN03)
        cur.execute("DELETE FROM objeto WHERE id = %s", (objeto_id,))
    return {"ok": True}


@rotas.get("/contatos")
def _contatos(acesso: Annotated[Acesso, Depends(exigir_permissao("contatos", "consultar"))]):
    return {"ok": True}


app.include_router(rotas)


def test_permissao_desconhecida_falha_no_codigo():
    with pytest.raises(ValueError):
        exigir_permissao("objetos", "apagar_tudo")


# --- Fixtures ----------------------------------------------------------------------------------

SENHA = "senha-forte-10"
MSG_SEM_PERMISSAO = "Você não tem permissão para esta ação"


def nova_comunidade(banco, nome):
    with banco, banco.cursor() as cur:
        cur.execute("INSERT INTO comunidade (nome) VALUES (%s) RETURNING id, nome", (nome,))
        linha = cur.fetchone()
        cur.execute("SELECT criar_permissoes_padrao(%s)", (linha["id"],))
    return linha


def nova_conta(banco, username, comunidade, papel="Membro", plataforma=False):
    with banco, banco.cursor() as cur:
        cur.execute(
            "INSERT INTO conta (email, username, senha_hash, administrador_plataforma) VALUES (%s, %s, %s, %s)"
            " RETURNING id",
            (f"{username}@exemplo.com", username, gerar_hash_senha(SENHA), plataforma),
        )
        conta_id = cur.fetchone()["id"]
        if comunidade is not None:
            cur.execute(
                "INSERT INTO participacao (conta_id, comunidade_id, papel, situacao) VALUES (%s, %s, %s, 'Aprovada')",
                (conta_id, comunidade["id"], papel),
            )
    return conta_id


def novo_objeto(banco, comunidade, conta_id, nome):
    with na_comunidade(banco, comunidade["id"]) as cur:
        cur.execute(
            "INSERT INTO objeto (comunidade_id, conta_id, nome, categoria, estado_conservacao)"
            " VALUES (%s, %s, %s, 'CD', 'Bom') RETURNING id",
            (comunidade["id"], conta_id, nome),
        )
        return str(cur.fetchone()["id"])


def entrar(login, comunidade=None):
    resposta = cliente.post("/auth/entrar", json={"login": login, "senha": SENHA}).json()
    headers = {"Authorization": f"Bearer {resposta['access_token']}"}
    if comunidade is not None:
        headers["X-Comunidade"] = str(comunidade["id"])
    return headers


@pytest.fixture
def contas(banco):
    """Comunidade A: chefe (Administrador), ana e bia (Membros). Comunidade B: carla (Membro).
    "suporte" é administrador da plataforma, sem participação."""
    a = nova_comunidade(banco, "Comunidade A")
    b = nova_comunidade(banco, "Comunidade B")
    nova_conta(banco, "suporte", None, plataforma=True)
    nova_conta(banco, "chefe", a, papel="Administrador")
    ana = nova_conta(banco, "ana", a)
    bia = nova_conta(banco, "bia", a)
    carla = nova_conta(banco, "carla", b)
    return {
        "a": a,
        "b": b,
        "admin": entrar("chefe", a),
        "ti_a": entrar("suporte", a),
        "ti_b": entrar("suporte", b),
        "ana": entrar("ana", a),
        "carla": entrar("carla", b),
        "ana_id": str(ana),
        "bia_id": str(bia),
        "carla_id": str(carla),
        "abbey": novo_objeto(banco, a, ana, "Abbey Road"),
        "dom": novo_objeto(banco, a, bia, "Dom Casmurro"),
        "thriller": novo_objeto(banco, b, carla, "Thriller"),
    }


TUDO = {"cadastrar": True, "consultar": True, "editar": True, "excluir": True}
MODULOS = ("objetos", "contatos", "emprestimos", "pontos_facultativos", "peguei_emprestado")


def perfil_completo(**por_modulo):
    """Corpo do "Salvar perfil": todos os módulos, tudo marcado sem exclusivo dono, com as mudanças pedidas."""
    base = {m: {**TUDO, "exclusivo_dono": False} for m in MODULOS}
    for modulo, mudancas in por_modulo.items():
        base[modulo] = {**base[modulo], **mudancas}
    return base


def salvar(headers, papel, corpo):
    return cliente.put(f"/permissoes/{papel}", json=corpo, headers=headers)


# --- Tela de permissões ------------------------------------------------------------------------


def test_permissoes_iniciais(contas):
    corpo = cliente.get("/permissoes", headers=contas["admin"]).json()
    assert set(corpo) == {"Administrador", "Membro"}
    assert corpo["Membro"]["objetos"] == {**TUDO, "exclusivo_dono": False}  # membro: só a própria conta (RN03)
    assert corpo["Membro"]["peguei_emprestado"] == {
        "cadastrar": True, "consultar": True, "editar": False, "excluir": False, "exclusivo_dono": False
    }
    assert corpo["Administrador"]["objetos"] == {**TUDO, "exclusivo_dono": True}  # admin: qualquer conta (RN72)


def test_salvar_perfil_grava_tudo(contas):
    corpo = perfil_completo(objetos={"excluir": False, "exclusivo_dono": True}, contatos={"cadastrar": False})
    resposta = salvar(contas["admin"], "Membro", corpo)
    assert resposta.status_code == 200
    assert resposta.json() == corpo
    assert cliente.get("/permissoes/Membro", headers=contas["admin"]).json() == corpo


def test_salvar_perfil_incompleto_nao_grava_nada(contas):
    corpo = perfil_completo(objetos={"excluir": False})
    del corpo["contatos"]
    resposta = salvar(contas["admin"], "Membro", corpo)
    assert resposta.status_code == 422
    assert cliente.get("/permissoes/Membro", headers=contas["admin"]).json()["objetos"]["excluir"] is True


@pytest.mark.parametrize("papel", ["Contato", "Dono", "Chefe"])
def test_perfil_inexistente(contas, papel):
    for resposta in (
        cliente.get(f"/permissoes/{papel}", headers=contas["admin"]),
        salvar(contas["admin"], papel, perfil_completo()),
    ):
        assert (resposta.status_code, resposta.json()) == (404, {"detail": "Perfil não encontrado"})


def test_membro_nao_acessa_a_tela(contas):
    for resposta in (
        cliente.get("/permissoes", headers=contas["ana"]),
        cliente.get("/permissoes/Membro", headers=contas["ana"]),
        salvar(contas["ana"], "Membro", perfil_completo()),
    ):
        assert (resposta.status_code, resposta.json()) == (403, {"detail": MSG_SEM_PERMISSAO})


def test_admin_de_a_nao_mexe_nas_permissoes_de_b(contas):
    admin_em_b = {**contas["admin"], "X-Comunidade": str(contas["b"]["id"])}
    sem_cabecalho = {"Authorization": contas["admin"]["Authorization"]}
    for headers in (admin_em_b, sem_cabecalho):
        for resposta in (
            cliente.get("/permissoes", headers=headers),
            salvar(headers, "Membro", perfil_completo(objetos={"excluir": False})),
        ):
            assert (resposta.status_code, resposta.json()) == (403, {"detail": MSG_SEM_PERMISSAO})
    assert cliente.get("/permissoes/Membro", headers=contas["ti_b"]).json()["objetos"]["excluir"] is True


def test_plataforma_configura_qualquer_comunidade(contas):
    corpo = perfil_completo(contatos={"editar": False})
    assert salvar(contas["ti_b"], "Membro", corpo).json() == corpo
    assert cliente.get("/permissoes/Membro", headers=contas["ti_b"]).json() == corpo
    assert cliente.get("/permissoes/Membro", headers=contas["ti_a"]).json()["contatos"]["editar"] is True


def test_permissoes_por_comunidade(contas):
    # admin de A desmarca "excluir" de objetos para o papel Membro
    resposta = salvar(contas["admin"], "Membro", perfil_completo(objetos={"excluir": False}))
    assert resposta.status_code == 200
    # membro de A recebe 403 ao excluir
    recusado = cliente.delete(f"/_teste/objetos/{contas['abbey']}", headers=contas["ana"])
    assert (recusado.status_code, recusado.json()) == (403, {"detail": MSG_SEM_PERMISSAO})
    # membro de B continua excluindo
    assert cliente.delete(f"/_teste/objetos/{contas['thriller']}", headers=contas["carla"]).status_code == 200
    # e a tela de B continua com o padrão
    assert cliente.get("/permissoes/Membro", headers=contas["ti_b"]).json()["objetos"]["excluir"] is True


# --- CRUD por módulo ---------------------------------------------------------------------------


def test_operacao_desmarcada_e_recusada_na_hora(contas):
    sessao_ana = contas["ana"]  # sessão aberta antes da mudança
    assert cliente.get("/_teste/objetos", headers=sessao_ana).status_code == 200
    salvar(contas["admin"], "Membro", perfil_completo(objetos={"consultar": False}))
    resposta = cliente.get("/_teste/objetos", headers=sessao_ana)
    assert (resposta.status_code, resposta.json()) == (403, {"detail": MSG_SEM_PERMISSAO})
    # outro módulo não é afetado
    assert cliente.get("/_teste/contatos", headers=sessao_ana).status_code == 200


def test_administrador_tambem_e_configuravel_menos_a_gestao(contas):
    admin = contas["admin"]
    salvar(admin, "Administrador", perfil_completo(objetos={"consultar": False}))
    assert cliente.get("/_teste/objetos", headers=admin).status_code == 403
    # gerenciar participações e permissões continua liberado para ele
    assert cliente.get("/participacoes", headers=admin).status_code == 200
    assert salvar(admin, "Administrador", perfil_completo()).status_code == 200
    assert cliente.get("/_teste/objetos", headers=admin).status_code == 200


# --- Exclusivo dono ----------------------------------------------------------------------------


def test_desmarcado_ve_so_os_proprios(contas):
    assert cliente.get("/_teste/objetos", headers=contas["ana"]).json() == ["Abbey Road"]


def test_desmarcado_nao_escolhe_outra_conta(contas):
    resposta = cliente.get(f"/_teste/objetos?conta={contas['bia_id']}", headers=contas["ana"])
    assert (resposta.status_code, resposta.json()) == (403, {"detail": MSG_SEM_PERMISSAO})


def test_desmarcado_nao_exclui_objeto_de_outra_conta(contas):
    assert cliente.delete(f"/_teste/objetos/{contas['dom']}", headers=contas["ana"]).status_code == 404


def test_propria_conta_na_url_e_aceita(contas):
    resposta = cliente.get(f"/_teste/objetos?conta={contas['ana_id']}", headers=contas["ana"])
    assert resposta.json() == ["Abbey Road"]


def test_marcado_ve_as_outras_contas_da_comunidade(contas):
    salvar(contas["admin"], "Membro", perfil_completo(objetos={"exclusivo_dono": True}))
    assert cliente.get("/_teste/objetos", headers=contas["ana"]).json() == ["Abbey Road", "Dom Casmurro"]
    so_bia = cliente.get(f"/_teste/objetos?conta={contas['bia_id']}", headers=contas["ana"])
    assert so_bia.json() == ["Dom Casmurro"]
    # conta de outra comunidade no ?conta=: como inexistente
    de_b = cliente.get(f"/_teste/objetos?conta={contas['carla_id']}", headers=contas["ana"])
    assert (de_b.status_code, de_b.json()) == (404, {"detail": "Conta não encontrada"})


def test_marcado_vale_so_para_o_modulo(contas):
    salvar(contas["admin"], "Membro", perfil_completo(contatos={"exclusivo_dono": True}))
    assert cliente.get("/_teste/objetos", headers=contas["ana"]).json() == ["Abbey Road"]
    assert cliente.get(f"/_teste/contatos?conta={contas['bia_id']}", headers=contas["ana"]).status_code == 200


def test_marcado_cadastra_na_conta_escolhida(contas):
    salvar(contas["admin"], "Membro", perfil_completo(objetos={"exclusivo_dono": True}))
    criado = cliente.post(f"/_teste/objetos?nome=Thriller&conta={contas['bia_id']}", headers=contas["ana"]).json()
    assert criado["conta_id"] == contas["bia_id"]
    proprio = cliente.post("/_teste/objetos?nome=Kind of Blue", headers=contas["ana"]).json()
    assert proprio["conta_id"] == contas["ana_id"]


def test_conta_escolhida_inexistente(contas):
    resposta = cliente.get("/_teste/objetos?conta=00000000-0000-0000-0000-000000000000", headers=contas["admin"])
    assert (resposta.status_code, resposta.json()) == (404, {"detail": "Conta não encontrada"})


def test_admin_por_padrao_ve_todas_as_contas_da_comunidade(contas):
    assert cliente.get("/_teste/objetos", headers=contas["admin"]).json() == ["Abbey Road", "Dom Casmurro"]
    assert cliente.get("/_teste/objetos", headers=contas["ti_b"]).json() == ["Thriller"]
