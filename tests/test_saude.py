"""Endpoint /saude, sem depender de um banco real (a conexão é substituída)."""

import psycopg2
from psycopg2 import sql
from fastapi.testclient import TestClient

from app.db import get_conexao
from app.main import app


class CursorFalso:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, sql: str):
        return None


class ConexaoFalsa:
    def cursor(self):
        return CursorFalso()


def test_saude_com_banco_ok():
    app.dependency_overrides[get_conexao] = lambda: ConexaoFalsa()
    try:
        resposta = TestClient(app).get("/saude")
    finally:
        app.dependency_overrides.clear()
    assert resposta.status_code == 200
    assert resposta.json() == {"api": "ok", "banco": "ok"}


def test_saude_com_banco_fora_do_ar():
    def sem_banco():
        raise psycopg2.OperationalError("sem conexão")

    app.dependency_overrides[get_conexao] = sem_banco
    try:
        resposta = TestClient(app).get("/saude")
    finally:
        app.dependency_overrides.clear()
    assert resposta.status_code == 503
    assert resposta.json() == {"detail": "Banco de dados indisponível"}


def test_cors_libera_o_frontend_e_expoe_o_token_renovado():
    resposta = TestClient(app).options(
        "/auth/eu",
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET",
                 "Access-Control-Request-Headers": "authorization"},
    )
    assert resposta.headers["access-control-allow-origin"] == "http://localhost:5173"
    simples = TestClient(app).get("/saude", headers={"Origin": "http://localhost:5173"})
    expostos = simples.headers.get("access-control-expose-headers", "").lower()
    assert "x-token" in expostos and "x-token-expira-em" in expostos


def test_cors_recusa_outra_origem():
    resposta = TestClient(app).options(
        "/auth/eu", headers={"Origin": "http://site-estranho.com", "Access-Control-Request-Method": "GET"}
    )
    assert "access-control-allow-origin" not in resposta.headers


def test_schema_roda_de_novo_e_so_cria_o_que_falta(banco):
    """A API aplica o schema.sql a cada subida: num banco em uso, cria só as tabelas que faltam."""
    from db.criar_banco import criar_tabelas_que_faltam

    with banco, banco.cursor() as cur:
        cur.execute("UPDATE permissao_perfil SET excluir = false WHERE perfil = 'Dono' AND modulo = 'objetos'")
        cur.execute("DROP TABLE ponto_facultativo_data")
    assert criar_tabelas_que_faltam() == ["ponto_facultativo_data"]
    assert criar_tabelas_que_faltam() == []  # nada a fazer na segunda vez
    with banco, banco.cursor() as cur:
        cur.execute("SELECT excluir FROM permissao_perfil WHERE perfil = 'Dono' AND modulo = 'objetos'")
        assert cur.fetchone()["excluir"] is False  # o que o administrador marcou continua


def test_apagar_todas_as_tabelas_e_subir_de_novo_recria_tudo(banco):
    """O dono apaga as tabelas à mão (os tipos enumerados ficam no banco) e sobe a API de novo."""
    from db.criar_banco import criar_tabelas_que_faltam

    with banco, banco.cursor() as cur:
        cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        todas = sorted(linha["tablename"] for linha in cur.fetchall())
        for tabela in todas:
            cur.execute(sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(sql.Identifier(tabela)))
    assert criar_tabelas_que_faltam() == todas
    with banco, banco.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM permissao_perfil")
        assert cur.fetchone()["n"] == 15  # 3 perfis x 5 módulos, no padrão
