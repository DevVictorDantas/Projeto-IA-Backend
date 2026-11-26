"""Cria o banco do Empresta Aí e as tabelas, se ainda não existirem.

Roda sozinho ao iniciar a API e também pode ser executado à mão, de dentro de backend/:

    python -m db.criar_banco

1. Conecta no banco administrativo (DB_ADMIN_NAME, normalmente "postgres") e cria o banco do CONFIG se faltar.
   O usuário do .env precisa da permissão CREATEDB.
2. Conecta nesse banco e aplica db/schema.sql se as tabelas ainda não existirem.
3. Cria o primeiro administrador (ADMIN_EMAIL, ADMIN_USERNAME, ADMIN_SENHA) se não houver
   nenhuma conta de perfil Administrador (RN65).
"""

import logging
import os
from pathlib import Path

from psycopg2 import sql

from app.db import CONFIG, DB_ADMIN_NAME, conectar

log = logging.getLogger("empresta_ai.banco")
SCHEMA_SQL = Path(__file__).resolve().parent / "schema.sql"


def criar_banco_se_faltar() -> bool:
    """Cria o banco do CONFIG. Devolve True se criou, False se já existia."""
    conexao = conectar(DB_ADMIN_NAME)
    conexao.autocommit = True  # CREATE DATABASE não roda dentro de transação
    try:
        with conexao.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (CONFIG["database"],))
            if cur.fetchone():
                return False
            cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(CONFIG["database"])))
            return True
    finally:
        conexao.close()


def criar_tabelas_se_faltar() -> bool:
    """Aplica schema.sql. Devolve True se criou, False se as tabelas já existiam."""
    conexao = conectar()
    conexao.autocommit = True  # o schema.sql controla a própria transação (BEGIN/COMMIT)
    try:
        with conexao.cursor() as cur:
            cur.execute("SELECT to_regclass('public.conta') IS NOT NULL AS existe")
            if cur.fetchone()["existe"]:
                return False
        with conexao.cursor() as cur:
            cur.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
        return True
    finally:
        conexao.close()


def criar_admin_se_faltar() -> bool:
    """RN65: cria a primeira conta Administrador a partir do .env, se ainda não houver nenhuma."""
    from app.seguranca import PERFIL_ADMIN, gerar_hash_senha, senha_cabe_no_bcrypt

    email = os.getenv("ADMIN_EMAIL", "").strip()
    username = os.getenv("ADMIN_USERNAME", "").strip()
    senha = os.getenv("ADMIN_SENHA", "")
    conexao = conectar()
    try:
        with conexao, conexao.cursor() as cur:
            cur.execute("SELECT 1 FROM conta WHERE perfil = %s LIMIT 1", (PERFIL_ADMIN,))
            if cur.fetchone():
                return False
            if not (email and username and senha):
                log.warning("Nenhum administrador cadastrado: preencha ADMIN_EMAIL, ADMIN_USERNAME e ADMIN_SENHA no .env")
                return False
            if len(senha) < 8:  # RN02
                log.warning("ADMIN_SENHA precisa ter pelo menos 8 caracteres (RN02); administrador não criado")
                return False
            if not senha_cabe_no_bcrypt(senha):
                log.warning("ADMIN_SENHA precisa ter no máximo 72 caracteres (limite do bcrypt); administrador não criado")
                return False
            cur.execute(
                "INSERT INTO conta (email, username, senha_hash, perfil) VALUES (%s, %s, %s, %s)",
                (email, username, gerar_hash_senha(senha), PERFIL_ADMIN),
            )
            return True
    finally:
        conexao.close()


def preparar_banco() -> None:
    if criar_banco_se_faltar():
        log.info("Banco %s criado", CONFIG["database"])
    if criar_tabelas_se_faltar():
        log.info("Tabelas criadas a partir de %s", SCHEMA_SQL.name)
    if criar_admin_se_faltar():
        log.info("Administrador inicial criado (RN65)")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    preparar_banco()
    print(f"Banco {CONFIG['database']} pronto em {CONFIG['host']}:{CONFIG['port']}.")
