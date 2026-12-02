"""Isolamento entre comunidades (RN96–RN99, D55): o cabeçalho X-Comunidade só abre a comunidade em
que a conta tem participação Aprovada (ou a plataforma), e o RLS do PostgreSQL esconde e barra as
linhas de outra comunidade mesmo numa consulta sem filtro."""

from datetime import date

import psycopg2
import pytest
from psycopg2 import sql

from app.db import definir_comunidade
from app.seguranca import MSG_CONTA_NAO_ENCONTRADA, MSG_SEM_PERMISSAO
from conftest import entrar_api, na_comunidade

TABELAS_DE_DADOS = ("objeto", "contato", "emprestimo", "data_nao_util")


@pytest.fixture
def outra_comunidade(banco):
    """Segunda comunidade ("Comunidade B"), com as permissões padrão."""
    with banco, banco.cursor() as cur:
        cur.execute("INSERT INTO comunidade (nome) VALUES ('Comunidade B') RETURNING id, nome, ativa")
        linha = cur.fetchone()
        cur.execute("SELECT criar_permissoes_padrao(%s)", (linha["id"],))
    return linha


def _dados(banco, comunidade_id, conta_id, nome: str) -> None:
    """Um objeto, um contato, um empréstimo e uma data não útil da conta, na comunidade."""
    with na_comunidade(banco, comunidade_id) as cur:
        cur.execute(
            "INSERT INTO objeto (conta_id, nome, categoria, estado_conservacao) VALUES (%s, %s, 'Livro', 'Bom')"
            " RETURNING id",
            (conta_id, nome),
        )
        objeto_id = cur.fetchone()["id"]
        cur.execute("INSERT INTO contato (conta_id, nome) VALUES (%s, %s) RETURNING id", (conta_id, f"Contato {nome}"))
        contato_id = cur.fetchone()["id"]
        cur.execute(
            "INSERT INTO emprestimo (conta_id, objeto_id, contato_id, data_emprestimo, prazo_dias, data_limite,"
            " estado_conservacao_saida) VALUES (%s, %s, %s, %s, 15, %s, 'Bom')",
            (conta_id, objeto_id, contato_id, date(2026, 11, 2), date(2026, 11, 17)),
        )
        cur.execute(
            "INSERT INTO data_nao_util (conta_id, data, nome) VALUES (%s, %s, %s)",
            (conta_id, date(2026, 12, 24), f"Folga {nome}"),
        )


@pytest.fixture
def duas_comunidades(banco, comunidade, outra_comunidade, criar_conta):
    """Comunidade A (a da fixture) e B, cada uma com um membro e os dados dele."""
    ana = criar_conta("ana@exemplo.com", "ana", "senha-forte-10")
    bia = criar_conta("bia@exemplo.com", "bia", "senha-forte-10", comunidade=outra_comunidade)
    _dados(banco, comunidade["id"], ana["id"], "Livro de A")
    _dados(banco, outra_comunidade["id"], bia["id"], "Livro de B")
    return {"a": comunidade, "b": outra_comunidade, "ana": ana, "bia": bia}


def test_consulta_sem_filtro_nao_ve_outra_comunidade(banco, duas_comunidades):
    with na_comunidade(banco, duas_comunidades["a"]["id"]) as cur:
        for tabela in TABELAS_DE_DADOS:
            cur.execute(
                sql.SQL("SELECT count(*) AS n, count(*) FILTER (WHERE comunidade_id = %s) AS de_a FROM {}").format(
                    sql.Identifier(tabela)
                ),
                (duas_comunidades["a"]["id"],),
            )
            linha = cur.fetchone()
            assert linha["n"] == 1, tabela
            assert linha["de_a"] == 1, tabela
        cur.execute("SELECT nome FROM objeto")
        assert [l["nome"] for l in cur.fetchall()] == ["Livro de A"]
    with banco, banco.cursor() as cur:  # sem a variável, nada aparece
        for tabela in TABELAS_DE_DADOS:
            cur.execute(sql.SQL("SELECT count(*) AS n FROM {}").format(sql.Identifier(tabela)))
            assert cur.fetchone()["n"] == 0, tabela


def test_insert_com_comunidade_de_outra_falha(banco, duas_comunidades):
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):
        with na_comunidade(banco, duas_comunidades["a"]["id"]) as cur:
            cur.execute(
                "INSERT INTO objeto (conta_id, nome, categoria, estado_conservacao, comunidade_id)"
                " VALUES (%s, 'Intruso', 'CD', 'Bom', %s)",
                (duas_comunidades["ana"]["id"], duas_comunidades["b"]["id"]),
            )
    with na_comunidade(banco, duas_comunidades["b"]["id"]) as cur:
        cur.execute("SELECT nome FROM objeto")
        assert [l["nome"] for l in cur.fetchall()] == ["Livro de B"]


def test_definir_comunidade_vale_so_na_transacao(banco, comunidade):
    with banco, banco.cursor() as cur:
        definir_comunidade(banco, comunidade["id"])
        cur.execute("SELECT current_setting('app.comunidade_id', true) AS v")
        assert cur.fetchone()["v"] == str(comunidade["id"])
    with banco, banco.cursor() as cur:
        cur.execute("SELECT coalesce(current_setting('app.comunidade_id', true), '') AS v")
        assert cur.fetchone()["v"] == ""


# --- cabeçalho X-Comunidade ----------------------------------------------------------------------


def _get_objetos(api, cabecalho):
    headers = {k: v for k, v in api.headers.items() if k != "X-Comunidade"}
    if cabecalho is not None:
        headers["X-Comunidade"] = cabecalho
    return api.cliente.get("/objetos", headers=headers)


def _proibido(resposta):
    assert resposta.status_code == 403, resposta.text
    assert resposta.json()["detail"] == MSG_SEM_PERMISSAO


def test_sem_cabecalho_403(duas_comunidades, hoje):
    api = entrar_api("ana", "senha-forte-10")
    assert _get_objetos(api, str(duas_comunidades["a"]["id"])).status_code == 200
    _proibido(_get_objetos(api, None))


def test_cabecalho_invalido_403(duas_comunidades, hoje):
    api = entrar_api("ana", "senha-forte-10")
    _proibido(_get_objetos(api, "nao-e-uuid"))


def test_cabecalho_de_comunidade_pendente_403(banco, duas_comunidades, criar_conta, hoje):
    caio = criar_conta("caio@exemplo.com", "caio", "senha-forte-10")  # Aprovada em A
    with banco, banco.cursor() as cur:  # e Pendente em B
        cur.execute(
            "INSERT INTO participacao (conta_id, comunidade_id, situacao) VALUES (%s, %s, 'Pendente')",
            (caio["id"], duas_comunidades["b"]["id"]),
        )
    api = entrar_api("caio", "senha-forte-10", duas_comunidades["a"]["id"])
    _proibido(_get_objetos(api, str(duas_comunidades["b"]["id"])))


def test_cabecalho_de_comunidade_suspensa_403(duas_comunidades, criar_conta, hoje):
    criar_conta("caio@exemplo.com", "caio", "senha-forte-10", situacao="Suspensa")
    api = entrar_api("caio", "senha-forte-10", duas_comunidades["a"]["id"])
    _proibido(_get_objetos(api, str(duas_comunidades["a"]["id"])))


def test_cabecalho_de_comunidade_que_nao_participa_403(duas_comunidades, hoje):
    api = entrar_api("ana", "senha-forte-10")
    _proibido(_get_objetos(api, str(duas_comunidades["b"]["id"])))


def test_cabecalho_de_comunidade_desativada_403(banco, duas_comunidades, hoje):
    api = entrar_api("ana", "senha-forte-10")
    with banco, banco.cursor() as cur:
        cur.execute("UPDATE comunidade SET ativa = false WHERE id = %s", (duas_comunidades["a"]["id"],))
    _proibido(_get_objetos(api, str(duas_comunidades["a"]["id"])))


def test_plataforma_entra_em_qualquer_comunidade(duas_comunidades, criar_conta, hoje):
    criar_conta("ti@exemplo.com", "equipe_ti", "senha-forte-10", perfil="Administrador")  # participa só de A
    api = entrar_api("equipe_ti", "senha-forte-10", duas_comunidades["b"]["id"])
    resposta = api.get("/objetos")
    assert resposta.status_code == 200, resposta.text
    assert [o["nome"] for o in resposta.json()["itens"]] == ["Livro de B"]


def test_conta_de_outra_comunidade_em_query_conta_404(duas_comunidades, criar_conta, hoje):
    criar_conta("adm@exemplo.com", "adm_a", "senha-forte-10", perfil="Administrador")
    api = entrar_api("adm_a", "senha-forte-10", duas_comunidades["a"]["id"])
    assert api.get(f"/objetos?conta={duas_comunidades['ana']['id']}").status_code == 200
    resposta = api.get(f"/objetos?conta={duas_comunidades['bia']['id']}")
    assert resposta.status_code == 404, resposta.text
    assert resposta.json()["detail"] == MSG_CONTA_NAO_ENCONTRADA


def test_admin_da_comunidade_com_conta_de_outra_comunidade_404(banco, duas_comunidades, criar_conta, hoje):
    """Administrador só da comunidade A (não da plataforma): ?conta= de membro de B → 404."""
    dani = criar_conta("dani@exemplo.com", "dani", "senha-forte-10")
    with banco, banco.cursor() as cur:
        cur.execute("UPDATE participacao SET papel = 'Administrador' WHERE conta_id = %s", (dani["id"],))
    api = entrar_api("dani", "senha-forte-10", duas_comunidades["a"]["id"])
    assert api.get(f"/objetos?conta={duas_comunidades['ana']['id']}").status_code == 200
    resposta = api.get(f"/objetos?conta={duas_comunidades['bia']['id']}")
    assert resposta.status_code == 404, resposta.text
    assert resposta.json()["detail"] == MSG_CONTA_NAO_ENCONTRADA


def test_plataforma_membro_da_comunidade_age_como_administrador(banco, duas_comunidades, criar_conta, hoje):
    """Administrador da plataforma com participação Membro em A usa as permissões de Administrador."""
    ti = criar_conta("ti@exemplo.com", "equipe_ti", "senha-forte-10", perfil="Administrador")
    with banco, banco.cursor() as cur:
        cur.execute("UPDATE participacao SET papel = 'Membro' WHERE conta_id = %s", (ti["id"],))
    api = entrar_api("equipe_ti", "senha-forte-10", duas_comunidades["a"]["id"])
    resposta = api.get(f"/objetos?conta={duas_comunidades['ana']['id']}")
    assert resposta.status_code == 200, resposta.text
    assert [o["nome"] for o in resposta.json()["itens"]] == ["Livro de A"]
