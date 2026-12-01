"""Perfil Contato (quem pegou emprestado), módulo "Peguei emprestado", criação de conta com escolha e
"Quero emprestar meus objetos". Também a atualização de um banco criado antes desta etapa."""

import subprocess

import psycopg2
import pytest
from fastapi.testclient import TestClient
from psycopg2 import sql

from app import db
from app.main import app
from conftest import entrar_api

cliente = TestClient(app)
MODULOS_DONO = ["objetos", "contatos", "emprestimos", "pontos_facultativos", "peguei_emprestado"]


def criar(tipo, **extra):
    return cliente.post("/auth/criar-conta", json={
        "email": "ana@exemplo.com", "username": "ana", "senha": "senha-forte-10", "confirmacao_senha": "senha-forte-10",
        "tipo": tipo, **extra,
    })


def entrar(login="ana"):
    return cliente.post("/auth/entrar", json={"login": login, "senha": "senha-forte-10"}).json()


def test_criar_conta_sou_dono(banco):
    assert criar("dono").json()["perfil"] == "Dono"
    conta = entrar()["conta"]
    assert conta["perfil"] == "Dono"
    assert conta["modulos"] == MODULOS_DONO


def test_criar_conta_peguei_emprestado(banco):
    resposta = criar("peguei_emprestado")
    assert resposta.status_code == 201
    assert resposta.json()["perfil"] == "Contato"
    login = entrar()
    assert login["conta"]["modulos"] == ["peguei_emprestado"]
    eu = cliente.get("/auth/eu", headers={"Authorization": f"Bearer {login['access_token']}"}).json()
    assert eu["modulos"] == ["peguei_emprestado"]


@pytest.mark.parametrize("tipo", [None, "", "admin", "Contato"])
def test_criar_conta_sem_tipo_valido_e_422(banco, tipo):
    corpo = {"email": "ana@exemplo.com", "username": "ana", "senha": "senha-forte-10", "confirmacao_senha": "senha-forte-10"}
    if tipo is not None:
        corpo["tipo"] = tipo
    resposta = cliente.post("/auth/criar-conta", json=corpo)
    assert resposta.status_code == 422
    assert resposta.json()["detail"] == "Dados inválidos"


@pytest.mark.parametrize(
    ("metodo", "caminho"),
    [
        ("get", "/objetos"), ("post", "/objetos"), ("get", "/contatos"), ("get", "/emprestimos"),
        ("get", "/emprestimos/opcoes"), ("get", "/painel"), ("get", "/configuracoes/pontos-facultativos"),
        ("get", "/configuracoes/datas-nao-uteis"),
    ],
)
def test_contato_nao_acessa_rotas_do_dono(banco, metodo, caminho):
    criar("peguei_emprestado")
    ana = entrar_api("ana", "senha-forte-10")
    kw = {"json": {}} if metodo == "post" else {}
    resposta = getattr(ana, metodo)(caminho, **kw)
    assert resposta.status_code == 403, resposta.json()
    assert resposta.json()["detail"] == "Você não tem permissão para esta ação"


def test_quero_emprestar_vira_dono(banco):
    criar("peguei_emprestado")
    ana = entrar_api("ana", "senha-forte-10")
    resposta = ana.post("/auth/quero-emprestar")
    assert resposta.status_code == 200
    assert resposta.json()["perfil"] == "Dono"
    assert resposta.json()["modulos"] == MODULOS_DONO
    assert ana.get("/objetos").status_code == 200


def test_dono_nao_usa_quero_emprestar(banco):
    criar("dono")
    victor = entrar_api("ana", "senha-forte-10")
    assert victor.post("/auth/quero-emprestar").status_code == 403


def test_permissoes_listam_tres_perfis_e_cinco_modulos(banco, criar_conta):
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    admin = entrar_api("admin", "admin123")
    todas = admin.get("/permissoes").json()
    assert list(todas) == ["Administrador", "Dono", "Contato"]
    assert all(list(p) == MODULOS_DONO for p in todas.values())
    contato = todas["Contato"]
    assert not any(contato["objetos"].values())
    assert contato["peguei_emprestado"] == {
        "cadastrar": True, "consultar": True, "editar": False, "excluir": False, "exclusivo_dono": False,
    }
    assert todas["Dono"]["peguei_emprestado"]["consultar"] is True
    contas = admin.post("/contas", json={"email": "c@ex.com", "username": "cris", "senha": "senha-forte-10", "perfil": "Contato"})
    assert contas.status_code == 201, contas.json()


def test_banco_antigo_ganha_perfil_e_modulo(_banco_sessao, monkeypatch):
    """Banco criado com o schema.sql do último commit (antes desta etapa), com dados: subir a API
    de novo acrescenta perfil, módulo, colunas e tabelas, sem perder nada."""
    from db.criar_banco import criar_tabelas_que_faltam

    antigo = subprocess.run(["git", "show", "HEAD:db/schema.sql"], capture_output=True, text=True, check=True).stdout
    nome = f"{_banco_sessao}_antigo"
    admin = db.conectar(db.DB_ADMIN_NAME)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(nome)))
        cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nome)))
    try:
        monkeypatch.setitem(db.CONFIG, "database", nome)
        con = db.conectar()
        con.autocommit = True
        with con.cursor() as cur:
            cur.execute(antigo)
            cur.execute("UPDATE permissao_perfil SET excluir = false WHERE perfil = 'Dono' AND modulo = 'objetos'")
            cur.execute("INSERT INTO conta (email, username, senha_hash) VALUES ('v@ex.com', 'victor', 'x') RETURNING id")
            conta = cur.fetchone()["id"]
            cur.execute("INSERT INTO objeto (conta_id, nome, categoria, estado_conservacao) VALUES (%s, 'Livro A', 'Livro', 'Bom')", (conta,))
        con.close()

        criar_tabelas_que_faltam()
        criar_tabelas_que_faltam()  # e de novo, sem erro

        con = db.conectar()
        with con, con.cursor() as cur:
            cur.execute("SELECT enum_range(NULL::perfil_conta)::text AS p, enum_range(NULL::modulo_permissao)::text AS m")
            tipos = cur.fetchone()
            assert "Contato" in tipos["p"] and "peguei_emprestado" in tipos["m"]
            cur.execute("SELECT nome, observacao FROM objeto")
            assert cur.fetchall() == [{"nome": "Livro A", "observacao": None}]
            cur.execute("SELECT excluir FROM permissao_perfil WHERE perfil = 'Dono' AND modulo = 'objetos'")
            assert cur.fetchone()["excluir"] is False  # o que o administrador marcou continua
            cur.execute("SELECT modulo, consultar FROM permissao_perfil WHERE perfil = 'Contato' ORDER BY modulo")
            assert {l["modulo"]: l["consultar"] for l in cur.fetchall()} == {
                "objetos": False, "contatos": False, "emprestimos": False, "pontos_facultativos": False, "peguei_emprestado": True,
            }
            cur.execute("SELECT consultar FROM permissao_perfil WHERE perfil = 'Dono' AND modulo = 'peguei_emprestado'")
            assert cur.fetchone()["consultar"] is True
        con.close()
    finally:
        with admin.cursor() as cur:
            cur.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(nome)))
        admin.close()


def test_observacao_do_objeto(dono):
    resposta = dono.post("/objetos", json={
        "nome": "Furadeira", "categoria": "Ferramentas", "estado_conservacao": "Bom", "observacao": "  220 V, com maleta  ",
    })
    assert resposta.status_code == 201
    objeto = resposta.json()
    assert objeto["observacao"] == "220 V, com maleta"
    editado = dono.put(f"/objetos/{objeto['id']}", json={
        "nome": "Furadeira", "categoria": "Ferramentas", "estado_conservacao": "Bom", "observacao": "   ",
    }).json()
    assert editado["observacao"] is None
    erro = dono.post("/objetos", json={"nome": "", "categoria": "Ferramentas", "estado_conservacao": "Bom", "observacao": "x" * 501})
    assert erro.json()["erros"] == ["Informe o nome do objeto", "A observação deve ter até 500 caracteres"]
    assert dono.get("/objetos").json()["itens"][0]["observacao"] is None
