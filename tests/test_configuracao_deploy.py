"""Configuração de produção (Neon + Render): DATABASE_URL e documentação desligável."""

import importlib

from fastapi.testclient import TestClient

from app.db import ler_config


def test_database_url_do_neon_tem_prioridade():
    config = ler_config({
        "DATABASE_URL": "postgresql://empresta:s3nh4@ep-exemplo-123.us-east-1.aws.neon.tech/neondb?sslmode=require",
        "DB_HOST": "localhost", "DB_NAME": "empresta_ai",
    })
    assert config == {
        "host": "ep-exemplo-123.us-east-1.aws.neon.tech", "database": "neondb", "user": "empresta",
        "password": "s3nh4", "port": None, "sslmode": "require",
    }


def test_database_url_sem_sslmode_usa_ssl():
    assert ler_config({"DATABASE_URL": "postgresql://u:p@host:5433/banco"})["sslmode"] == "require"
    assert ler_config({"DATABASE_URL": "postgresql://u:p@host:5433/banco"})["port"] == "5433"


def test_sem_database_url_usa_as_variaveis_locais():
    config = ler_config({"DB_HOST": "localhost", "DB_PORT": "5432", "DB_USER": "u", "DB_PASSWORD": "p", "DB_NAME": "empresta_ai"})
    assert (config["host"], config["database"], config["sslmode"]) == ("localhost", "empresta_ai", "prefer")


def test_api_docs_0_desliga_a_documentacao(monkeypatch):
    import app.main as principal

    monkeypatch.setenv("API_DOCS", "0")
    try:
        desligada = importlib.reload(principal)
        cliente = TestClient(desligada.app)
        assert cliente.get("/docs").status_code == 404
        assert cliente.get("/openapi.json").status_code == 404
    finally:
        monkeypatch.delenv("API_DOCS")
        importlib.reload(principal)
