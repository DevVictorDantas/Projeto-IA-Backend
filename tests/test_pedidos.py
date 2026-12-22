"""Pedidos "Quero pegar": criar, cancelar, listar, aprovar e recusar."""

import pytest

from conftest import entrar_api
from test_acervo import emprestar, erro, mudar_permissao, novo_contato, novo_objeto
from test_isolamento_rotas import comunidade_b  # noqa: F401  (fixture)

SENHA = "senha-forte-10"
ZERO = "00000000-0000-0000-0000-000000000000"


@pytest.fixture
def ana(criar_conta, dono):
    criar_conta("ana@exemplo.com", "ana", SENHA)
    api = entrar_api("ana", SENHA)
    api.conta_id = api.get("/auth/eu").json()["id"]
    return api


@pytest.fixture
def livro(ana):
    """Objeto da ana, disponível."""
    return novo_objeto(ana, "Dom Casmurro")


def pedir(api, objeto):
    return api.post(f"/comunidade/objetos/{objeto}/pedidos", json={"dias": 7})


def pedido_de(api, objeto) -> str:
    resposta = pedir(api, objeto)
    assert resposta.status_code == 201, resposta.json()
    return resposta.json()["id"]


def suspender(banco, username):
    with banco, banco.cursor() as cur:
        cur.execute(
            "UPDATE participacao SET situacao = 'Suspensa' WHERE conta_id = (SELECT id FROM conta WHERE username = %s)",
            (username,),
        )


def test_criar_pedido(dono, livro):
    resposta = pedir(dono, livro)
    assert resposta.status_code == 201
    corpo = resposta.json()
    assert corpo["situacao"] == "Pendente" and corpo["pedido_em"]
    assert corpo["objeto"] == {"id": livro, "nome": "Dom Casmurro"}


def test_pode_pedir_e_meu_pedido(dono, ana, livro):
    assert dono.get("/comunidade/objetos").json()["itens"][0]["pode_pedir"] is True
    pedido = pedido_de(dono, livro)
    item = dono.get("/comunidade/objetos").json()["itens"][0]
    assert item["pode_pedir"] is False
    assert item["meu_pedido"]["id"] == pedido and item["meu_pedido"]["situacao"] == "Pendente"
    assert ana.get("/comunidade/objetos").json()["itens"][0]["meu_pedido"] is None  # é o pedido do victor
    assert ana.post(f"/pedidos/{pedido}/recusa").status_code == 200
    item = dono.get("/comunidade/objetos").json()["itens"][0]
    assert item["pode_pedir"] is True and item["meu_pedido"]["situacao"] == "Recusado"
    novo = pedido_de(dono, livro)
    assert dono.get("/comunidade/objetos").json()["itens"][0]["meu_pedido"]["id"] == novo


def test_pedido_duplicado_409(dono, livro):
    pedido_de(dono, livro)
    assert erro(pedir(dono, livro), 409) == "Você já tem um pedido em aberto para este objeto"


def test_pedir_o_proprio_objeto_422(ana, livro):
    assert erro(pedir(ana, livro)) == "Você não pode pedir o seu próprio objeto"


def test_pedir_extraviado_422(dono, ana, livro):
    emp = emprestar(ana, livro, novo_contato(ana, "Beto"), "2026-10-01", 5)
    assert ana.post(f"/emprestimos/{emp}/nao-devolucao", json={"motivo": "Sumiu"}).status_code == 200
    assert erro(pedir(dono, livro)) == "Objeto extraviado não pode ser pedido"


def test_pedir_emprestado_pode(dono, ana, livro):
    emprestar(ana, livro, novo_contato(ana, "Beto"), "2026-11-02", 10)
    assert pedir(dono, livro).status_code == 201


def test_pedir_objeto_inexistente_ou_de_suspenso_404(dono, ana, livro, banco):
    assert erro(pedir(dono, ZERO), 404) == "Objeto não encontrado"
    suspender(banco, "ana")
    assert erro(pedir(dono, livro), 404) == "Objeto não encontrado"


def test_pedir_de_outra_comunidade_404(dono, criar_conta, comunidade_b):
    criar_conta("bia@exemplo.com", "bia", SENHA, comunidade=comunidade_b)
    bia = entrar_api("bia", SENHA, comunidade_b["id"])
    de_b = novo_objeto(bia, "Livro de B")
    assert erro(pedir(dono, de_b), 404) == "Objeto não encontrado"


def test_cancelar_pedido(dono, ana, livro):
    pedido = pedido_de(dono, livro)
    resposta = dono.post(f"/pedidos/{pedido}/cancelamento")
    assert resposta.status_code == 200 and resposta.json()["situacao"] == "Cancelado"
    assert erro(dono.post(f"/pedidos/{pedido}/cancelamento"), 409) == "Só um pedido pendente pode ser cancelado"
    assert pedir(dono, livro).status_code == 201  # volta a poder pedir


def test_cancelar_pedido_de_outro_404(dono, ana, livro):
    pedido = pedido_de(dono, livro)
    assert erro(ana.post(f"/pedidos/{pedido}/cancelamento"), 404) == "Pedido não encontrado"
    assert erro(dono.post(f"/pedidos/{ZERO}/cancelamento"), 404) == "Pedido não encontrado"


def test_meus_pedidos_mais_recente_primeiro(dono, ana, livro):
    emprestado = novo_objeto(ana, "Zelda", categoria="Video game")
    emprestar(ana, emprestado, novo_contato(ana, "Beto"), "2026-11-02", 10)
    primeiro = pedido_de(dono, livro)
    segundo = pedido_de(dono, emprestado)
    itens = dono.get("/pedidos/meus").json()["itens"]
    assert [i["id"] for i in itens] == [segundo, primeiro]
    assert itens[0]["situacao"] == "Pendente" and itens[0]["respondido_em"] is None
    assert itens[0]["dono"] == {"username": "ana"}
    assert itens[0]["objeto"]["nome"] == "Zelda" and itens[0]["objeto"]["status"] == "Emprestado"
    assert itens[0]["objeto"]["volta_ate"] == "2026-11-12"
    assert itens[0]["objeto"]["categoria"] == "Video game" and "foto_atualizada_em" in itens[0]["objeto"]
    assert ana.get("/pedidos/meus").json()["itens"] == []


def test_aprovar_e_recusar_so_pelo_dono(dono, ana, livro, criar_conta):
    criar_conta("caio@exemplo.com", "caio", SENHA)
    caio = entrar_api("caio", SENHA)
    pedido = pedido_de(dono, livro)
    outro = pedido_de(caio, livro)
    assert erro(caio.post(f"/pedidos/{pedido}/aprovacao"), 404) == "Pedido não encontrado"  # outro membro
    assert erro(dono.post(f"/pedidos/{pedido}/recusa"), 404) == "Pedido não encontrado"  # nem quem pediu
    aprovado = ana.post(f"/pedidos/{pedido}/aprovacao")
    assert aprovado.status_code == 200
    assert aprovado.json()["situacao"] == "Aprovado" and aprovado.json()["respondido_em"]
    # aprovar já cria o empréstimo (revisão de 22/12) e não recusa os outros pedidos
    [emprestimo] = ana.get("/emprestimos").json()["itens"]
    assert aprovado.json()["emprestimo"] == {"id": emprestimo["id"]}
    assert [i["id"] for i in ana.get("/pedidos/recebidos?situacao=Pendente").json()["itens"]] == [outro]
    assert ana.post(f"/pedidos/{outro}/recusa").json()["situacao"] == "Recusado"


def test_resposta_dupla_409(dono, ana, livro):
    pedido = pedido_de(dono, livro)
    assert ana.post(f"/pedidos/{pedido}/aprovacao").status_code == 200
    assert erro(ana.post(f"/pedidos/{pedido}/aprovacao"), 409) == "Este pedido já foi respondido"
    assert erro(ana.post(f"/pedidos/{pedido}/recusa"), 409) == "Este pedido já foi respondido"


def test_cancelado_nao_pode_ser_respondido(dono, ana, livro):
    pedido = pedido_de(dono, livro)
    dono.post(f"/pedidos/{pedido}/cancelamento")
    assert erro(ana.post(f"/pedidos/{pedido}/aprovacao"), 409) == "Este pedido já foi respondido"


def test_recebidos_ordem_de_chegada_e_filtros(dono, ana, livro, criar_conta):
    outro_objeto = novo_objeto(ana, "Zelda", categoria="Video game")
    criar_conta("caio@exemplo.com", "caio", SENHA)
    caio = entrar_api("caio", SENHA)
    p1 = pedido_de(dono, livro)
    p2 = pedido_de(caio, livro)
    p3 = pedido_de(caio, outro_objeto)
    corpo = ana.get("/pedidos/recebidos").json()
    assert [i["id"] for i in corpo["itens"]] == [p1, p2, p3]
    primeiro = corpo["itens"][0]
    assert primeiro["solicitante"] == {"username": "victor"} and primeiro["situacao"] == "Pendente"
    assert primeiro["objeto"]["nome"] == "Dom Casmurro" and primeiro["objeto"]["status"] == "Disponível"
    assert primeiro["pedido_em"] and primeiro["respondido_em"] is None
    ana.post(f"/pedidos/{p1}/aprovacao")
    assert [i["id"] for i in ana.get("/pedidos/recebidos?situacao=Pendente").json()["itens"]] == [p2, p3]
    assert [i["id"] for i in ana.get(f"/pedidos/recebidos?objeto={livro}").json()["itens"]] == [p1, p2]
    assert dono.get("/pedidos/recebidos").json()["itens"] == []  # o victor não tem objetos pedidos
    assert erro(ana.get("/pedidos/recebidos?situacao=Xis")).startswith("Situação inválida")


def test_recebidos_esconde_solicitante_suspenso(dono, ana, livro, banco):
    pedido_de(dono, livro)
    suspender(banco, "victor")
    assert ana.get("/pedidos/recebidos").json()["itens"] == []


def test_recebidos_respeita_permissao_do_modulo(dono, ana, livro, banco, comunidade):
    pedido = pedido_de(dono, livro)
    mudar_permissao(banco, comunidade["id"], "objetos", consultar=False, editar=False)
    assert ana.get("/pedidos/recebidos").status_code == 403
    assert ana.post(f"/pedidos/{pedido}/aprovacao").status_code == 403


def test_admin_com_conta_na_url(dono, ana, livro, criar_conta, banco):
    pedido = pedido_de(dono, livro)
    adm = criar_conta("adm@exemplo.com", "adm_a", SENHA)
    with banco, banco.cursor() as cur:
        cur.execute("UPDATE participacao SET papel = 'Administrador' WHERE conta_id = %s", (adm["id"],))
    admin = entrar_api("adm_a", SENHA)
    assert [i["id"] for i in admin.get("/pedidos/recebidos").json()["itens"]] == [pedido]  # sem ?conta=: toda a comunidade
    assert [i["id"] for i in admin.get(f"/pedidos/recebidos?conta={ana.conta_id}").json()["itens"]] == [pedido]
    assert admin.get(f"/pedidos/recebidos?conta={dono.conta_id}").json()["itens"] == []
    assert admin.post(f"/pedidos/{pedido}/aprovacao?conta={dono.conta_id}").status_code == 404  # conta errada
    assert admin.post(f"/pedidos/{pedido}/aprovacao?conta={ana.conta_id}").status_code == 200


def test_excluir_o_objeto_apaga_os_pedidos(dono, ana, livro, banco, comunidade):
    from conftest import na_comunidade

    pedido_de(dono, livro)
    assert ana.delete(f"/objetos/{livro}").status_code == 204
    assert dono.get("/pedidos/meus").json()["itens"] == []
    with na_comunidade(banco, comunidade["id"]) as cur:
        cur.execute("SELECT count(*) AS n FROM pedido_emprestimo")
        assert cur.fetchone()["n"] == 0


def test_pedidos_entre_comunidades_isolados(dono, ana, livro, criar_conta, comunidade_b):
    pedido = pedido_de(dono, livro)
    criar_conta("bia@exemplo.com", "bia", SENHA, comunidade=comunidade_b)
    bia = entrar_api("bia", SENHA, comunidade_b["id"])
    for rota in ("cancelamento", "aprovacao", "recusa"):
        assert erro(bia.post(f"/pedidos/{pedido}/{rota}"), 404) == "Pedido não encontrado"
    assert bia.get("/pedidos/meus").json()["itens"] == []
    assert bia.get("/pedidos/recebidos").json()["itens"] == []


def test_rotas_exigem_login(dono):
    from fastapi.testclient import TestClient

    from app.main import app

    c = TestClient(app)
    for metodo, caminho in (
        ("get", "/comunidade/objetos"),
        ("get", "/pedidos/meus"),
        ("get", "/pedidos/recebidos"),
        ("post", f"/pedidos/{ZERO}/recusa"),
    ):
        assert getattr(c, metodo)(caminho).status_code == 401
