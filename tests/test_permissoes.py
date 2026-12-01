"""Permissões por perfil e módulo — FORA DA ESPEC (tela de permissões do administrador)."""

from typing import Annotated
from uuid import UUID

import pytest
from fastapi import APIRouter, Depends, HTTPException
from fastapi.testclient import TestClient
from psycopg2 import sql

from app.db import get_conexao
from app.main import app
from app.seguranca import Acesso, exigir_permissao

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


def entrar(login, senha):
    return {"Authorization": f"Bearer {cliente.post('/auth/entrar', json={'login': login, 'senha': senha}).json()['access_token']}"}


@pytest.fixture
def contas(criar_conta, banco):
    admin = criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    ana = criar_conta("ana@exemplo.com", "ana", "senha-da-ana", perfil="Dono")
    bia = criar_conta("bia@exemplo.com", "bia", "senha-da-bia", perfil="Dono")
    with banco, banco.cursor() as cur:
        for conta, nome in ((ana, "Abbey Road"), (bia, "Dom Casmurro")):
            cur.execute(
                "INSERT INTO objeto (conta_id, nome, categoria, estado_conservacao) VALUES (%s, %s, 'CD', 'Bom')",
                (conta["id"], nome),
            )
    return {
        "admin": entrar("admin", "admin123"),
        "ana": entrar("ana", "senha-da-ana"),
        "bia_id": str(bia["id"]),
        "ana_id": str(ana["id"]),
    }


TUDO = {"cadastrar": True, "consultar": True, "editar": True, "excluir": True}


def perfil_completo(**por_modulo):
    """Corpo do "Salvar perfil": todos os módulos, com o padrão do dono e as mudanças pedidas."""
    base = {m: {**TUDO, "exclusivo_dono": False} for m in ("objetos", "contatos", "emprestimos", "pontos_facultativos", "peguei_emprestado")}
    for modulo, mudancas in por_modulo.items():
        base[modulo] = {**base[modulo], **mudancas}
    return base


def salvar(admin, perfil, corpo):
    return cliente.put(f"/permissoes/{perfil}", json=corpo, headers=admin)


# --- Tela de permissões ------------------------------------------------------------------------


def test_permissoes_iniciais(contas):
    corpo = cliente.get("/permissoes", headers=contas["admin"]).json()
    assert set(corpo) == {"Administrador", "Dono", "Contato"}
    assert corpo["Dono"]["objetos"] == {**TUDO, "exclusivo_dono": False}  # dono: só a própria conta (RN03)
    assert corpo["Administrador"]["objetos"] == {**TUDO, "exclusivo_dono": True}  # admin: qualquer conta (RN72)


def test_salvar_perfil_grava_tudo(contas):
    corpo = perfil_completo(objetos={"excluir": False, "exclusivo_dono": True}, contatos={"cadastrar": False})
    resposta = salvar(contas["admin"], "Dono", corpo)
    assert resposta.status_code == 200
    assert resposta.json() == corpo
    assert cliente.get("/permissoes/Dono", headers=contas["admin"]).json() == corpo


def test_salvar_perfil_incompleto_nao_grava_nada(contas):
    corpo = perfil_completo(objetos={"excluir": False})
    del corpo["contatos"]
    resposta = salvar(contas["admin"], "Dono", corpo)
    assert resposta.status_code == 422
    assert cliente.get("/permissoes/Dono", headers=contas["admin"]).json()["objetos"]["excluir"] is True


def test_perfil_inexistente(contas):
    resposta = salvar(contas["admin"], "Chefe", perfil_completo())
    assert (resposta.status_code, resposta.json()) == (404, {"detail": "Perfil não encontrado"})


def test_dono_nao_acessa_a_tela(contas):
    for resposta in (
        cliente.get("/permissoes", headers=contas["ana"]),
        salvar(contas["ana"], "Dono", perfil_completo()),
    ):
        assert (resposta.status_code, resposta.json()) == (403, {"detail": "Você não tem permissão para esta ação"})


# --- CRUD por módulo ---------------------------------------------------------------------------


def test_operacao_desmarcada_e_recusada_na_hora(contas):
    sessao_ana = contas["ana"]  # sessão aberta antes da mudança
    assert cliente.get("/_teste/objetos", headers=sessao_ana).status_code == 200
    salvar(contas["admin"], "Dono", perfil_completo(objetos={"consultar": False}))
    resposta = cliente.get("/_teste/objetos", headers=sessao_ana)
    assert (resposta.status_code, resposta.json()) == (403, {"detail": "Você não tem permissão para esta ação"})
    # outro módulo não é afetado
    assert cliente.get("/_teste/contatos", headers=sessao_ana).status_code == 200


def test_administrador_tambem_e_configuravel_menos_a_gestao(contas):
    admin = contas["admin"]
    salvar(admin, "Administrador", perfil_completo(objetos={"consultar": False}))
    assert cliente.get("/_teste/objetos", headers=admin).status_code == 403
    # gerenciar contas e permissões continua liberado para ele
    assert cliente.get("/contas", headers=admin).status_code == 200
    assert salvar(admin, "Administrador", perfil_completo()).status_code == 200
    assert cliente.get("/_teste/objetos", headers=admin).status_code == 200


# --- Exclusivo dono ----------------------------------------------------------------------------


def test_desmarcado_ve_so_os_proprios(contas):
    assert cliente.get("/_teste/objetos", headers=contas["ana"]).json() == ["Abbey Road"]


def test_desmarcado_nao_escolhe_outra_conta(contas):
    resposta = cliente.get(f"/_teste/objetos?conta={contas['bia_id']}", headers=contas["ana"])
    assert (resposta.status_code, resposta.json()) == (403, {"detail": "Você não tem permissão para esta ação"})


def test_desmarcado_nao_exclui_objeto_de_outra_conta(contas, banco):
    with banco.cursor() as cur:
        cur.execute("SELECT id FROM objeto WHERE nome = 'Dom Casmurro'")
        da_bia = cur.fetchone()["id"]
    assert cliente.delete(f"/_teste/objetos/{da_bia}", headers=contas["ana"]).status_code == 404


def test_propria_conta_na_url_e_aceita(contas):
    resposta = cliente.get(f"/_teste/objetos?conta={contas['ana_id']}", headers=contas["ana"])
    assert resposta.json() == ["Abbey Road"]


def test_marcado_ve_as_outras_contas(contas):
    salvar(contas["admin"], "Dono", perfil_completo(objetos={"exclusivo_dono": True}))
    assert cliente.get("/_teste/objetos", headers=contas["ana"]).json() == ["Abbey Road", "Dom Casmurro"]
    so_bia = cliente.get(f"/_teste/objetos?conta={contas['bia_id']}", headers=contas["ana"])
    assert so_bia.json() == ["Dom Casmurro"]


def test_marcado_vale_so_para_o_modulo(contas):
    salvar(contas["admin"], "Dono", perfil_completo(contatos={"exclusivo_dono": True}))
    assert cliente.get("/_teste/objetos", headers=contas["ana"]).json() == ["Abbey Road"]
    assert cliente.get(f"/_teste/contatos?conta={contas['bia_id']}", headers=contas["ana"]).status_code == 200


def test_marcado_cadastra_na_conta_escolhida(contas):
    salvar(contas["admin"], "Dono", perfil_completo(objetos={"exclusivo_dono": True}))
    criado = cliente.post(f"/_teste/objetos?nome=Thriller&conta={contas['bia_id']}", headers=contas["ana"]).json()
    assert criado["conta_id"] == contas["bia_id"]
    proprio = cliente.post("/_teste/objetos?nome=Kind of Blue", headers=contas["ana"]).json()
    assert proprio["conta_id"] == contas["ana_id"]


def test_conta_escolhida_inexistente(contas):
    resposta = cliente.get("/_teste/objetos?conta=00000000-0000-0000-0000-000000000000", headers=contas["admin"])
    assert (resposta.status_code, resposta.json()) == (404, {"detail": "Conta não encontrada"})


def test_admin_por_padrao_ve_todas_as_contas(contas):
    assert cliente.get("/_teste/objetos", headers=contas["admin"]).json() == ["Abbey Road", "Dom Casmurro"]
