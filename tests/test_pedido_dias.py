"""Pedido "Quero pegar" com dias e recado (RN112, RN116 e RN134 revistas; D83)."""

import pytest

from conftest import entrar_api, na_comunidade
from test_acervo import emprestar, novo_contato, novo_objeto
from test_isolamento_rotas import comunidade_b  # noqa: F401  (fixture)
from test_whatsapp_avisos import FRONT, RODAPE, TEL_VICTOR, mensagens, minha_conta, para, simulador  # noqa: F401

SENHA = "senha-forte-10"
INFORME = "Informe por quantos dias quer usar"
FAIXA = "O prazo deve ser de 1 a 365 dias"
RECADO_LONGO = "O recado deve ter até 200 caracteres"
PROPRIO = "Você não pode pedir o seu próprio objeto"
EXTRAVIADO = "Objeto extraviado não pode ser pedido"
ABERTO = "Você já tem um pedido em aberto para este objeto"


@pytest.fixture
def ana(criar_conta, dono):
    criar_conta("ana@exemplo.com", "ana", SENHA)
    return entrar_api("ana", SENHA)


@pytest.fixture
def livro(ana):
    """Objeto da ana, disponível."""
    return novo_objeto(ana, "Dom Casmurro")


def url(objeto):
    return f"/comunidade/objetos/{objeto}/pedidos"


def erros(resposta, codigo=422):
    assert resposta.status_code == codigo, resposta.json()
    corpo = resposta.json()
    assert corpo["detail"] == corpo["erros"][0]
    return corpo["erros"]


def total_pedidos(banco, comunidade_id):
    with na_comunidade(banco, comunidade_id) as cur:
        cur.execute("SELECT count(*) AS n FROM pedido_emprestimo")
        return cur.fetchone()["n"]


# --- dias obrigatório e faixa ---------------------------------------------------------------------


@pytest.mark.parametrize("corpo", [{}, {"dias": None}, {"dias": ""}, {"dias": "   "}, {"recado": "oi"}])
def test_dias_obrigatorio(dono, livro, corpo):
    assert erros(dono.post(url(livro), json=corpo)) == [INFORME]


def test_sem_corpo_pede_os_dias(dono, livro):
    assert erros(dono.post(url(livro))) == [INFORME]


@pytest.mark.parametrize("dias", [0, -1, 366, 1000, "7.5", "abc", 7.5, "0", "366", True])
def test_dias_fora_da_faixa(dono, livro, dias):
    assert erros(dono.post(url(livro), json={"dias": dias})) == [FAIXA]


@pytest.mark.parametrize(("dias", "gravado"), [(1, 1), (365, 365), ("7", 7), (" 12 ", 12), (30, 30)])
def test_dias_aceitos(dono, livro, dias, gravado):
    resposta = dono.post(url(livro), json={"dias": dias})
    assert resposta.status_code == 201, resposta.json()
    corpo = resposta.json()
    assert corpo["dias"] == gravado and corpo["recado"] is None
    assert corpo["objeto"] == {"id": livro, "nome": "Dom Casmurro"} and corpo["situacao"] == "Pendente"


# --- recado -------------------------------------------------------------------------------------


def test_recado_ate_200_gravado_sem_espacos_nas_pontas(dono, livro):
    recado = "a" * 200
    corpo = dono.post(url(livro), json={"dias": 3, "recado": f"  {recado}  "}).json()
    assert corpo["recado"] == recado


def test_recado_201_recusado(dono, livro):
    assert erros(dono.post(url(livro), json={"dias": 3, "recado": "a" * 201})) == [RECADO_LONGO]


@pytest.mark.parametrize("recado", ["", "    ", None])
def test_recado_vazio_vira_null(dono, livro, recado):
    corpo = dono.post(url(livro), json={"dias": 3, "recado": recado}).json()
    assert corpo["recado"] is None


# --- erros juntos, ordem e nada salvo -----------------------------------------------------------


def test_erros_do_formulario_juntos_na_ordem(dono, livro, banco, comunidade):
    assert erros(dono.post(url(livro), json={"recado": "a" * 201})) == [INFORME, RECADO_LONGO]
    assert erros(dono.post(url(livro), json={"dias": 0, "recado": "a" * 201})) == [FAIXA, RECADO_LONGO]
    assert total_pedidos(banco, comunidade["id"]) == 0


def test_erros_do_formulario_junto_com_o_proprio_objeto(ana, livro, banco, comunidade):
    assert erros(ana.post(url(livro))) == [INFORME, PROPRIO]
    assert erros(ana.post(url(livro), json={"dias": 400, "recado": "a" * 201})) == [FAIXA, RECADO_LONGO, PROPRIO]
    assert erros(ana.post(url(livro), json={"dias": 5})) == [PROPRIO]
    assert total_pedidos(banco, comunidade["id"]) == 0


def test_erros_do_formulario_junto_com_extraviado(dono, ana, livro):
    emp = emprestar(ana, livro, novo_contato(ana, "Beto"), "2026-10-01", 5)
    assert ana.post(f"/emprestimos/{emp}/nao-devolucao", json={"motivo": "Sumiu"}).status_code == 200
    assert erros(dono.post(url(livro), json={"dias": "abc"})) == [FAIXA, EXTRAVIADO]


def test_409_so_sem_422(dono, livro, banco, comunidade):
    assert dono.post(url(livro), json={"dias": 7}).status_code == 201
    assert erros(dono.post(url(livro), json={"dias": 0})) == [FAIXA]  # o 422 vem antes do 409
    assert erros(dono.post(url(livro)), 422) == [INFORME]
    assert erros(dono.post(url(livro), json={"dias": 7}), 409) == [ABERTO]
    assert total_pedidos(banco, comunidade["id"]) == 1


def test_403_e_404_antes_dos_422(dono, ana, criar_conta, comunidade):
    criar_conta("ti@exemplo.com", "equipe_ti", SENHA, perfil="Administrador", situacao=None)
    ti = entrar_api("equipe_ti", SENHA, comunidade["id"])
    objeto = novo_objeto(ana, "Livro")
    assert erros(ti.post(url(objeto), json={"dias": 0}), 403) == ["Você não tem permissão para esta ação"]
    assert dono.post(url("00000000-0000-0000-0000-000000000000"), json={}).json()["detail"] == "Objeto não encontrado"


def test_com_erro_nada_e_avisado(simulador, dono, ana, livro, banco):  # noqa: F811
    minha_conta(ana, telefone="5521999998888", avisos_whatsapp=True)
    dono.post(url(livro), json={"dias": 0, "recado": "a" * 201})
    dono.post(url(livro))
    assert mensagens(banco) == []


# --- leituras -----------------------------------------------------------------------------------


def test_dias_e_recado_nas_leituras(dono, ana, livro):
    pedido = dono.post(url(livro), json={"dias": 10, "recado": "Devolvo no domingo"}).json()["id"]
    esperado = {"dias": 10, "recado": "Devolvo no domingo"}

    meu = dono.get("/pedidos/meus").json()["itens"][0]
    assert meu["id"] == pedido and {k: meu[k] for k in esperado} == esperado
    recebido = ana.get("/pedidos/recebidos").json()["itens"][0]
    assert recebido["id"] == pedido and {k: recebido[k] for k in esperado} == esperado

    aprovado = ana.post(f"/pedidos/{pedido}/aprovacao").json()
    assert aprovado["situacao"] == "Aprovado" and {k: aprovado[k] for k in esperado} == esperado

    outro = dono.post(url(livro), json={"dias": 1}).json()["id"]
    recusado = ana.post(f"/pedidos/{outro}/recusa").json()
    assert recusado["situacao"] == "Recusado" and recusado["dias"] == 1 and recusado["recado"] is None

    terceiro = dono.post(url(livro), json={"dias": 365, "recado": "oi"}).json()["id"]
    cancelado = dono.post(f"/pedidos/{terceiro}/cancelamento").json()
    assert cancelado["situacao"] == "Cancelado" and cancelado["dias"] == 365 and cancelado["recado"] == "oi"


def test_pedido_antigo_sem_dias_nem_recado(dono, ana, livro, banco, comunidade):
    with na_comunidade(banco, comunidade["id"]) as cur:
        cur.execute("SELECT id FROM conta WHERE username = 'victor'")
        victor = cur.fetchone()["id"]
        cur.execute(
            "INSERT INTO pedido_emprestimo (objeto_id, conta_id) VALUES (%s, %s) RETURNING id", (livro, victor)
        )
        pedido = str(cur.fetchone()["id"])
    meu = dono.get("/pedidos/meus").json()["itens"][0]
    assert meu["id"] == pedido and meu["dias"] is None and meu["recado"] is None
    recebido = ana.get("/pedidos/recebidos").json()["itens"][0]
    assert recebido["dias"] is None and recebido["recado"] is None
    # sem dias, a aprovação (que cria o empréstimo) pede o prazo no corpo
    respondido = ana.post(f"/pedidos/{pedido}/aprovacao", json={"prazo_dias": 5}).json()
    assert respondido["dias"] is None and respondido["recado"] is None


def test_banco_recusa_dias_e_recado_fora_dos_limites(dono, livro, banco, comunidade):
    import psycopg2

    with na_comunidade(banco, comunidade["id"]) as cur:
        cur.execute("SELECT id FROM conta WHERE username = 'victor'")
        victor = cur.fetchone()["id"]
    for dias, recado in ((0, None), (366, None), (5, "a" * 201)):
        with pytest.raises(psycopg2.errors.CheckViolation), na_comunidade(banco, comunidade["id"]) as cur:
            cur.execute(
                "INSERT INTO pedido_emprestimo (objeto_id, conta_id, dias, recado) VALUES (%s, %s, %s, %s)",
                (livro, victor, dias, recado),
            )


def test_isolamento_entre_comunidades(dono, ana, livro, criar_conta, comunidade_b):  # noqa: F811
    pedido = dono.post(url(livro), json={"dias": 7, "recado": "segredo"}).json()["id"]
    criar_conta("bia@exemplo.com", "bia", SENHA, comunidade=comunidade_b)
    bia = entrar_api("bia", SENHA, comunidade_b["id"])
    de_b = novo_objeto(bia, "Livro de B")
    assert dono.post(url(de_b), json={"dias": 7}).json()["detail"] == "Objeto não encontrado"
    assert dono.post(url(de_b), json={"dias": 0}).status_code == 404  # 404 antes dos 422
    assert bia.get("/pedidos/meus").json()["itens"] == []
    assert bia.get("/pedidos/recebidos").json()["itens"] == []
    assert bia.post(f"/pedidos/{pedido}/aprovacao").status_code == 404


# --- aviso do WhatsApp (RN134 revista) ----------------------------------------------------------


@pytest.fixture
def victor_com_avisos(simulador, dono):  # noqa: F811
    minha_conta(dono, telefone=TEL_VICTOR, avisos_whatsapp=True)
    return dono


def test_aviso_sem_recado(victor_com_avisos, ana, banco):
    livro = novo_objeto(victor_com_avisos, "Catan")
    cid = victor_com_avisos.comunidade_id
    assert ana.post(url(livro), json={"dias": 7}).status_code == 201
    assert para(banco, TEL_VICTOR) == [f"ana quer pegar Catan por 7 dias.\nVeja: {FRONT}/objetos/{livro}?comunidade={cid}" + RODAPE]


def test_aviso_com_recado_e_um_dia(victor_com_avisos, ana, banco):
    livro = novo_objeto(victor_com_avisos, "Catan")
    cid = victor_com_avisos.comunidade_id
    assert ana.post(url(livro), json={"dias": "1", "recado": "  Pego amanhã cedo  "}).status_code == 201
    assert para(banco, TEL_VICTOR) == [
        f'ana quer pegar Catan por 1 dia.\nRecado: "Pego amanhã cedo"\nVeja: {FRONT}/objetos/{livro}?comunidade={cid}'
        + RODAPE
    ]


def test_aviso_de_pedido_antigo_sem_dias(victor_com_avisos, ana, banco, comunidade):
    from app.whatsapp import avisos

    livro = novo_objeto(victor_com_avisos, "Catan")
    with na_comunidade(banco, comunidade["id"]) as cur:
        cur.execute("SELECT id FROM conta WHERE username = 'ana'")
        conta_ana = cur.fetchone()["id"]
        cur.execute("INSERT INTO pedido_emprestimo (objeto_id, conta_id) VALUES (%s, %s) RETURNING id", (livro, conta_ana))
        avisos.pedido_criado(cur, cur.fetchone()["id"])
    cid = victor_com_avisos.comunidade_id
    assert para(banco, TEL_VICTOR) == [f"ana quer pegar Catan.\nVeja: {FRONT}/objetos/{livro}?comunidade={cid}" + RODAPE]
