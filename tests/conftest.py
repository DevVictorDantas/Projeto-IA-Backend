"""Fixtures compartilhadas.

`banco` cria um banco descartável (CONFIG["database"] + "_teste") com o schema.sql, aponta a
aplicação para ele e o apaga no fim. Se o PostgreSQL não estiver disponível, os testes que
dependem dele são pulados.
"""

import psycopg2
import pytest
from psycopg2 import sql

from app import db, seguranca

SEGREDO_TESTE = "segredo-de-teste-com-mais-de-32-caracteres-123"


@pytest.fixture(autouse=True)
def segredo_jwt(monkeypatch):
    monkeypatch.setattr(seguranca, "JWT_SECRET", SEGREDO_TESTE)


@pytest.fixture(autouse=True)
def bcrypt_rapido(monkeypatch):
    """Nos testes, bcrypt com custo 4 (o sistema usa 12): mesmo formato, muito mais rápido."""
    from pwdlib import PasswordHash
    from pwdlib.hashers.argon2 import Argon2Hasher
    from pwdlib.hashers.bcrypt import BcryptHasher

    monkeypatch.setattr(seguranca, "_hash", PasswordHash((BcryptHasher(rounds=4), Argon2Hasher())))


@pytest.fixture(scope="session")
def _banco_sessao():
    original = db.CONFIG["database"]
    nome = f"{original}_teste"
    try:
        admin = db.conectar(db.DB_ADMIN_NAME)
    except psycopg2.OperationalError as erro:
        pytest.skip(f"PostgreSQL indisponível: {erro}")
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(nome)))
        cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nome)))
    db.CONFIG["database"] = nome
    try:
        from db.criar_banco import criar_tabelas_que_faltam

        criar_tabelas_que_faltam()
        yield nome
    finally:
        db.CONFIG["database"] = original
        with admin.cursor() as cur:
            cur.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(nome)))
        admin.close()


@pytest.fixture
def banco(_banco_sessao, monkeypatch):
    """Banco de teste limpo a cada teste (contas apagadas, permissões de volta ao padrão)."""
    monkeypatch.setitem(db.CONFIG, "database", _banco_sessao)
    conexao = db.conectar()
    with conexao, conexao.cursor() as cur:
        cur.execute("DELETE FROM conta")
        cur.execute(  # padrão do schema.sql (perfil Contato só com "Peguei emprestado")
            "UPDATE permissao_perfil SET"
            " cadastrar = (perfil <> 'Contato' OR modulo = 'peguei_emprestado'),"
            " consultar = (perfil <> 'Contato' OR modulo = 'peguei_emprestado'),"
            " editar = (perfil = 'Administrador' OR (perfil = 'Dono' AND modulo <> 'peguei_emprestado')),"
            " excluir = (perfil = 'Administrador' OR (perfil = 'Dono' AND modulo <> 'peguei_emprestado')),"
            " exclusivo_dono = (perfil = 'Administrador')"
        )
    yield conexao
    conexao.close()


@pytest.fixture
def criar_conta(banco):
    """Cria uma conta direto no banco. Devolve a linha criada."""

    def _criar(email, username, senha, perfil="Dono", ativa=True):
        with banco, banco.cursor() as cur:
            cur.execute(
                "INSERT INTO conta (email, username, senha_hash, perfil, ativa)"
                " VALUES (%s, %s, %s, %s, %s) RETURNING id, email, username, perfil, ativa",
                (email, username, seguranca.gerar_hash_senha(senha), perfil, ativa),
            )
            return cur.fetchone()

    return _criar


# --- Relógio fixo e cliente autenticado (testes de aceite das HUs) -----------------------------

from datetime import datetime  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.servicos import momento_atual  # noqa: E402

BRASILIA = ZoneInfo("America/Sao_Paulo")


@pytest.fixture
def hoje():
    """Fixa o "agora" da API (seção 10 — Testabilidade). Uso: hoje("2026-11-02") ou hoje("2026-11-17", "23:59")."""
    instante = {"valor": datetime(2026, 11, 2, 12, tzinfo=BRASILIA)}

    def definir(data: str, hora: str = "12:00"):
        instante["valor"] = datetime.fromisoformat(f"{data}T{hora}").replace(tzinfo=BRASILIA)

    app.dependency_overrides[momento_atual] = lambda: instante["valor"]
    yield definir
    app.dependency_overrides.pop(momento_atual, None)


class Api:
    """TestClient com o token de uma conta já aplicado."""

    def __init__(self, headers: dict):
        self.cliente = TestClient(app)
        self.headers = headers

    def __getattr__(self, metodo):
        chamada = getattr(self.cliente, metodo)
        return lambda url, **kw: chamada(url, headers=self.headers, **kw)


def entrar_api(login: str, senha: str) -> Api:
    resposta = TestClient(app).post("/auth/entrar", json={"login": login, "senha": senha})
    return Api({"Authorization": f"Bearer {resposta.json()['access_token']}"})


@pytest.fixture
def dono(criar_conta, hoje):
    """Conta de perfil Dono ("victor") já conectada, com o relógio em 02/11/2026."""
    conta = criar_conta("victor@exemplo.com", "victor", "senha-forte-10")
    api = entrar_api("victor", "senha-forte-10")
    api.conta_id = str(conta["id"])
    return api
