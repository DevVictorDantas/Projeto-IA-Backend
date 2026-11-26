"""Endpoint /saude, sem depender de um banco real (a conexão é substituída)."""

import psycopg2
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
