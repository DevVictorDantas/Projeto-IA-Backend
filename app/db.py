"""Conexão com o PostgreSQL usando psycopg2 (SQL puro), configurada pelo backend/.env (python-dotenv)."""

import os
from collections.abc import Iterator
from pathlib import Path

import psycopg2
from psycopg2.extensions import connection as Conexao
from psycopg2.extras import RealDictCursor, register_uuid

from dotenv import load_dotenv

# Colunas uuid viram uuid.UUID no Python, e UUID pode ser passado como parâmetro.
register_uuid()

# Carrega backend/.env sem sobrescrever variáveis já definidas no ambiente.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

# Parâmetros de conexão com o PostgreSQL, repassados direto ao psycopg2.connect(**CONFIG).
CONFIG = {
    "host": os.getenv("DB_HOST"),
    "database": os.getenv("DB_NAME"),
    "user": os.getenv("DB_USER"),
    "password": os.getenv("DB_PASSWORD"),
    "port": os.getenv("DB_PORT"),
    # bancos gerenciados exigem SSL ("require"); localmente "prefer" funciona sem.
    "sslmode": os.getenv("DB_SSLMODE", "prefer"),
}

# Banco usado só para conectar e criar o CONFIG["database"] (padrão do PostgreSQL).
DB_ADMIN_NAME = os.getenv("DB_ADMIN_NAME", "postgres")


# Teto de execução por comando (ms). Limita o estrago de uma consulta lenta ou abusiva (ex.: pg_sleep).
TEMPO_MAXIMO_COMANDO_MS = 10_000


def conectar(dbname: str | None = None) -> Conexao:
    """Abre uma conexão nova (no banco do CONFIG ou em dbname). Os cursores devolvem linhas como dicionários.

    Proteção contra SQL injection: todo valor vindo de fora vai como parâmetro do execute
    (cur.execute("... WHERE id = %s", (valor,))), nunca concatenado no texto do SQL. Nomes de
    tabela/coluna variáveis só com psycopg2.sql.Identifier e a partir de uma lista fixa do código.
    O teste tests/test_sql_seguro.py barra execute com f-string, %, + ou .format no texto.
    """
    parametros = {**CONFIG, "database": dbname or CONFIG["database"]}
    return psycopg2.connect(
        **parametros,
        connect_timeout=5,
        options=f"-c statement_timeout={TEMPO_MAXIMO_COMANDO_MS}",
        cursor_factory=RealDictCursor,
    )


def padrao_like(texto: str) -> str:
    """Monta o padrão de um ILIKE "contém" com o texto do usuário tratado como literal.

    O parâmetro %s já impede injeção de SQL, mas dentro de um LIKE os caracteres %, _ e \\ ainda
    funcionam como curingas. Aqui eles são escapados. Uso:
        cur.execute("... WHERE nome ILIKE %s", (padrao_like(busca),))
    """
    escapado = texto.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escapado}%"


def get_conexao() -> Iterator[Conexao]:
    """Dependência do FastAPI: uma conexão por requisição, com commit ao final (ou rollback em erro)."""
    conexao = conectar()
    try:
        yield conexao
        conexao.commit()
    except Exception:
        conexao.rollback()
        raise
    finally:
        conexao.close()
