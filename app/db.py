"""Conexão com o PostgreSQL usando psycopg2 (SQL puro), configurada pelo backend/.env (python-dotenv)."""

import os
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

import psycopg2
from psycopg2.extensions import connection as Conexao, parse_dsn
from psycopg2.extras import RealDictCursor, register_uuid

from dotenv import load_dotenv

# Colunas uuid viram uuid.UUID no Python, e UUID pode ser passado como parâmetro.
register_uuid()

# Carrega backend/.env sem sobrescrever variáveis já definidas no ambiente.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def ler_config(ambiente=os.environ) -> dict:
    """Parâmetros de conexão com o PostgreSQL, repassados ao psycopg2.connect(**CONFIG).

    Em produção (Neon + Render), DATABASE_URL traz tudo num endereço só
    (postgresql://usuario:senha@host/banco?sslmode=require) e tem prioridade.
    Localmente, valem DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME e DB_SSLMODE.
    """
    url = ambiente.get("DATABASE_URL", "").strip()
    if url:
        partes = parse_dsn(url)
        return {
            "host": partes.get("host"),
            "database": partes.get("dbname"),
            "user": partes.get("user"),
            "password": partes.get("password"),
            "port": partes.get("port"),
            "sslmode": partes.get("sslmode", "require"),  # bancos na nuvem exigem SSL
        }
    return {
        "host": ambiente.get("DB_HOST"),
        "database": ambiente.get("DB_NAME"),
        "user": ambiente.get("DB_USER"),
        "password": ambiente.get("DB_PASSWORD"),
        "port": ambiente.get("DB_PORT"),
        # bancos gerenciados exigem SSL ("require"); localmente "prefer" funciona sem.
        "sslmode": ambiente.get("DB_SSLMODE", "prefer"),
    }


CONFIG = ler_config()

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


def definir_comunidade(conexao: Conexao, comunidade_id: UUID) -> None:
    """Define a comunidade do pedido para o RLS (RN99): grava app.comunidade_id na transação atual.

    Com set_config(..., true) o valor vale só até o fim da transação (commit ou rollback), então
    nunca passa de um pedido para outro. As políticas isolamento_comunidade (schema.sql) só mostram
    e só aceitam linhas com essa comunidade_id; sem a variável, nenhuma linha.
    """
    with conexao.cursor() as cur:
        cur.execute("SELECT set_config('app.comunidade_id', %s, true)", (str(comunidade_id),))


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
