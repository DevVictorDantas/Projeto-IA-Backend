"""Proteções contra SQL injection.

1. Varredura do código: nenhum execute/executemany/mogrify recebe SQL montado com f-string,
   %, + ou "texto".format(...). Valores vão sempre como parâmetros (%s).
2. padrao_like trata %, _ e \\ do usuário como texto literal dentro de um ILIKE.
3. Erros de banco não vazam detalhes (SQL, tabelas, constraints) para o cliente.
"""

import ast
from pathlib import Path

import psycopg2
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from app.db import get_conexao, padrao_like
from app.main import app

RAIZ = Path(__file__).resolve().parent.parent
PASTAS_COM_SQL = ("app", "db")
METODOS_SQL = {"execute", "executemany", "mogrify"}


def _sql_montado_com_texto(no: ast.expr) -> bool:
    """True se o primeiro argumento do execute é SQL montado por interpolação de string."""
    if isinstance(no, ast.JoinedStr):  # f"... {valor}"
        return True
    if isinstance(no, ast.BinOp) and isinstance(no.op, (ast.Mod, ast.Add)):  # "..." % v  /  "..." + v
        return True
    # "...".format(v) — sql.SQL("...").format(...) é permitido (monta identificadores com segurança)
    return (
        isinstance(no, ast.Call)
        and isinstance(no.func, ast.Attribute)
        and no.func.attr == "format"
        and isinstance(no.func.value, (ast.Constant, ast.JoinedStr))
    )


def _chamadas_inseguras() -> list[str]:
    problemas = []
    for pasta in PASTAS_COM_SQL:
        for arquivo in (RAIZ / pasta).rglob("*.py"):
            arvore = ast.parse(arquivo.read_text(encoding="utf-8"))
            for no in ast.walk(arvore):
                if (
                    isinstance(no, ast.Call)
                    and isinstance(no.func, ast.Attribute)
                    and no.func.attr in METODOS_SQL
                    and no.args
                    and _sql_montado_com_texto(no.args[0])
                ):
                    problemas.append(f"{arquivo.relative_to(RAIZ)}:{no.lineno}")
    return problemas


def test_nenhum_sql_montado_com_interpolacao():
    assert _chamadas_inseguras() == [], "use parâmetros %s em vez de montar o SQL com texto"


@pytest.mark.parametrize(
    "codigo",
    [
        'cur.execute(f"SELECT * FROM objeto WHERE nome = \'{nome}\'")',
        'cur.execute("SELECT * FROM objeto WHERE nome = \'%s\'" % nome)',
        'cur.execute("SELECT * FROM objeto WHERE nome = \'" + nome + "\'")',
        'cur.execute("SELECT * FROM objeto WHERE nome = \'{}\'".format(nome))',
    ],
)
def test_varredura_detecta_sql_inseguro(codigo):
    chamada = ast.parse(codigo).body[0].value
    assert _sql_montado_com_texto(chamada.args[0])


@pytest.mark.parametrize(
    "codigo",
    [
        'cur.execute("SELECT * FROM objeto WHERE nome = %s", (nome,))',
        'cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nome)))',
    ],
)
def test_varredura_aceita_sql_parametrizado(codigo):
    chamada = ast.parse(codigo).body[0].value
    assert not _sql_montado_com_texto(chamada.args[0])


@pytest.mark.parametrize(
    ("busca", "padrao"),
    [
        ("Zelda", "%Zelda%"),
        ("100%", "%100\\%%"),
        ("a_b", "%a\\_b%"),
        ("c:\\jogos", "%c:\\\\jogos%"),
        ("' OR 1=1 --", "%' OR 1=1 --%"),  # o aspas segue como texto; quem protege é o parâmetro %s
    ],
)
def test_padrao_like_escapa_curingas(busca, padrao):
    assert padrao_like(busca) == padrao


def test_erro_de_banco_nao_vaza_detalhes():
    def conexao_com_erro():
        raise psycopg2.errors.SyntaxError('syntax error at or near "DROP" — SELECT * FROM conta')

    @app.get("/_teste_erro_banco")
    def rota_teste(_=Depends(conexao_com_erro)):
        return {}

    try:
        resposta = TestClient(app).get("/_teste_erro_banco")
    finally:
        app.router.routes.pop()
    assert resposta.status_code == 500
    assert resposta.json() == {"detail": "Erro interno"}
