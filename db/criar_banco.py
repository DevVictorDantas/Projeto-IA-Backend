"""Cria as tabelas do Empresta Aí que faltarem no banco DB_NAME (que já precisa existir).

Roda sozinho ao iniciar a API e também pode ser executado à mão, de dentro de backend/:

    python -m db.criar_banco

1. Conecta no banco do CONFIG e aplica db/schema.sql, que cria só os tipos, tabelas e índices que
   faltarem (IF NOT EXISTS): num banco vazio cria tudo; num banco já em uso, só as tabelas novas.
   Nada que já existe é apagado ou alterado.
2. Cria o primeiro administrador da plataforma (ADMIN_EMAIL, ADMIN_USERNAME, ADMIN_SENHA) se não
   houver nenhum (RN65), sem participação em comunidade.
"""

import logging
import os
from pathlib import Path

from app.db import CONFIG, conectar

log = logging.getLogger("empresta_ai.banco")
SCHEMA_SQL = Path(__file__).resolve().parent / "schema.sql"
TIPOS_SQL = Path(__file__).resolve().parent / "tipos.sql"  # antes do schema, em execução separada


TABELAS_SQL = (
    "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
)


def criar_tabelas_que_faltam() -> list[str]:
    """Aplica schema.sql no banco do CONFIG, que já precisa existir. Cria só os tipos, tabelas
    e índices que faltarem; o que já existe (e os dados) fica como está. Devolve as tabelas criadas."""
    conexao = conectar()
    conexao.autocommit = True  # o schema.sql controla a própria transação (BEGIN/COMMIT)
    try:
        with conexao.cursor() as cur:
            cur.execute(TABELAS_SQL)
            antes = {linha["tablename"] for linha in cur.fetchall()}
            cur.execute(TIPOS_SQL.read_text(encoding="utf-8"))  # confirma os valores novos de enum antes do uso
            cur.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
            cur.execute(TABELAS_SQL)
            return sorted({linha["tablename"] for linha in cur.fetchall()} - antes)
    finally:
        conexao.close()


def criar_admin_se_faltar() -> bool:
    """RN65: cria o primeiro administrador da plataforma a partir do .env, se ainda não houver nenhum.
    Ele não ganha participação em comunidade: as comunidades são criadas pela plataforma (POST
    /comunidades), e num banco migrado o antigo Administrador já é da plataforma."""
    from app.seguranca import gerar_hash_senha, senha_cabe_no_bcrypt

    email = os.getenv("ADMIN_EMAIL", "").strip()
    username = os.getenv("ADMIN_USERNAME", "").strip()
    senha = os.getenv("ADMIN_SENHA", "")
    conexao = conectar()
    try:
        with conexao, conexao.cursor() as cur:
            cur.execute("SELECT 1 FROM conta WHERE administrador_plataforma LIMIT 1")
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
            # perfil fica 'Administrador' só por coerência com bancos antigos; quem vale é administrador_plataforma.
            cur.execute(
                "INSERT INTO conta (email, username, senha_hash, perfil, administrador_plataforma)"
                " VALUES (%s, %s, %s, 'Administrador', true)",
                (email, username, gerar_hash_senha(senha)),
            )
            return True
    finally:
        conexao.close()


def preparar_banco() -> None:
    criadas = criar_tabelas_que_faltam()
    if criadas:
        log.info("Tabelas criadas a partir de %s: %s", SCHEMA_SQL.name, ", ".join(criadas))
    if criar_admin_se_faltar():
        log.info("Administrador inicial criado (RN65)")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    preparar_banco()
    print(f"Banco {CONFIG['database']} pronto em {CONFIG['host']}:{CONFIG['port']}.")
