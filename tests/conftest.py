"""Fixtures compartilhadas.

`banco` cria um banco descartável (CONFIG["database"] + "_teste") com o schema.sql, aponta a
aplicação para ele e o apaga no fim. Se o PostgreSQL não estiver disponível, os testes que
dependem dele são pulados.
"""

from contextlib import contextmanager

import psycopg2
import pytest
from psycopg2 import sql

from app import db, seguranca

SEGREDO_TESTE = "segredo-de-teste-com-mais-de-32-caracteres-123"


@pytest.fixture(autouse=True)
def segredo_jwt(monkeypatch):
    monkeypatch.setattr(seguranca, "JWT_SECRET", SEGREDO_TESTE)


@pytest.fixture(autouse=True)
def whatsapp_desligado(monkeypatch):
    """WhatsApp desligado em todo teste, mesmo que o .env ligue o simulador ou o WAHA (nenhum teste
    faz rede). Os testes do WhatsApp ligam o modo com monkeypatch.setenv("WHATSAPP_MODO", ...)."""
    monkeypatch.setenv("WHATSAPP_MODO", "desligado")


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
    """Banco de teste limpo a cada teste: contas e comunidades apagadas (os dados, as participações
    e as permissões de cada comunidade vão junto, em cascata)."""
    monkeypatch.setitem(db.CONFIG, "database", _banco_sessao)
    conexao = db.conectar()
    with conexao, conexao.cursor() as cur:
        cur.execute("DELETE FROM conta")
        cur.execute("DELETE FROM comunidade")
        cur.execute("DELETE FROM tentativa_codigo")  # tentativas por IP (sem conta) não saem em cascata
        cur.execute("DELETE FROM mensagem_whatsapp")  # fila do WhatsApp e SAIR: por telefone, sem conta
        cur.execute("DELETE FROM whatsapp_descadastro")
        cur.execute("DELETE FROM aviso_prazo")  # lembretes já gerados: só ids, fora do RLS
        cur.execute("DELETE FROM whatsapp_canal")  # situação do canal e pausa (uma linha só)
        cur.execute("DELETE FROM whatsapp_entrada_vista")  # ids das mensagens recebidas já tratadas
    yield conexao
    conexao.close()


@contextmanager
def na_comunidade(conexao, comunidade_id):
    """Bloco numa transação com a comunidade definida para o RLS (definir_comunidade).

    Para testes que leem ou gravam direto nas tabelas de dados:
        with na_comunidade(banco, comunidade["id"]) as cur:
            cur.execute("INSERT INTO objeto (...) VALUES (...)")
    Commit no fim (rollback em erro); a variável vale só nessa transação.
    """
    with conexao, conexao.cursor() as cur:
        db.definir_comunidade(conexao, comunidade_id)
        yield cur


@pytest.fixture
def comunidade(banco):
    """Comunidade "Comunidade teste", ativa e com as permissões padrão. Devolve a linha."""
    with banco, banco.cursor() as cur:
        cur.execute("INSERT INTO comunidade (nome) VALUES ('Comunidade teste') RETURNING id, nome, ativa")
        linha = cur.fetchone()
        cur.execute("SELECT criar_permissoes_padrao(%s)", (linha["id"],))
    return linha


@pytest.fixture
def criar_conta(banco, comunidade):
    """Cria uma conta direto no banco, com participação. Devolve a linha criada.

    perfil="Administrador" → administrador da plataforma e papel Administrador; outro valor
    (ex.: "Dono", "Membro") → papel Membro. A participação é na `comunidade` passada (linha ou id)
    ou, sem ela, na fixture `comunidade`; situacao=None → conta sem participação.
    """

    def _criar(email, username, senha, perfil="Dono", ativa=True, comunidade=None, situacao="Aprovada"):
        admin = perfil == "Administrador"
        alvo = comunidade if comunidade is not None else comunidade_padrao
        comunidade_id = alvo["id"] if isinstance(alvo, dict) else alvo
        with banco, banco.cursor() as cur:
            cur.execute(
                "INSERT INTO conta (email, username, senha_hash, perfil, ativa, administrador_plataforma)"
                " VALUES (%s, %s, %s, %s, %s, %s)"
                " RETURNING id, email, username, perfil, ativa, administrador_plataforma",
                (email, username, seguranca.gerar_hash_senha(senha), "Administrador" if admin else "Dono", ativa, admin),
            )
            conta = cur.fetchone()
            if situacao is not None:
                cur.execute(
                    "INSERT INTO participacao (conta_id, comunidade_id, papel, situacao) VALUES (%s, %s, %s, %s)",
                    (conta["id"], comunidade_id, "Administrador" if admin else "Membro", situacao),
                )
            return {**conta, "comunidade_id": comunidade_id if situacao is not None else None}

    comunidade_padrao = comunidade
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
    """TestClient com o token de uma conta e o X-Comunidade já aplicados."""

    def __init__(self, headers: dict, comunidade_id=None):
        self.cliente = TestClient(app)
        self.headers = headers
        self.comunidade_id = comunidade_id

    def __getattr__(self, metodo):
        chamada = getattr(self.cliente, metodo)
        return lambda url, **kw: chamada(url, headers=self.headers, **kw)


def _primeira_comunidade(resposta: dict):
    """Primeira comunidade da sessão (`conta.comunidades` do /auth/entrar, por nome), ou None."""
    comunidades = resposta["conta"]["comunidades"]
    return comunidades[0]["id"] if comunidades else None


def entrar_api(login: str, senha: str, comunidade_id=None) -> Api:
    """Entra e devolve o cliente com o token e o X-Comunidade (a comunidade passada ou a primeira
    da sessão; sem nenhuma, sem o cabeçalho)."""
    resposta = TestClient(app).post("/auth/entrar", json={"login": login, "senha": senha}).json()
    comunidade_id = comunidade_id or _primeira_comunidade(resposta)
    headers = {"Authorization": f"Bearer {resposta['access_token']}"}
    if comunidade_id is not None:
        headers[seguranca.CABECALHO_COMUNIDADE] = str(comunidade_id)
    return Api(headers, str(comunidade_id) if comunidade_id is not None else None)


@pytest.fixture
def dono(criar_conta, hoje):
    """Conta de perfil Dono ("victor") já conectada, com o relógio em 02/11/2026."""
    conta = criar_conta("victor@exemplo.com", "victor", "senha-forte-10")
    api = entrar_api("victor", "senha-forte-10")
    api.conta_id = str(conta["id"])
    return api
