"""Convidado: quem pegou emprestado (conta ligada a um contato pelo código do convite) acessa só a
área "Peguei emprestado" da comunidade do contato, sem participação nem aprovação. Nunca vê os dados
da comunidade além dos empréstimos dos contatos ligados à conta dele (RN99 intacta)."""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app
from conftest import entrar_api, na_comunidade
from test_acervo import emprestar, erro, mudar_permissao, novo_contato, novo_objeto

SENHA = "senha-forte-10"
INVALIDO = "Código de convite inválido ou expirado"
SEM_PERMISSAO = "Você não tem permissão para esta ação"
cliente = TestClient(app)


def png() -> bytes:
    saida = io.BytesIO()
    Image.new("RGB", (60, 40), (200, 50, 50)).save(saida, "PNG")
    return saida.getvalue()


def sessao_de(login):
    return cliente.post("/auth/entrar", json={"login": login, "senha": SENHA}).json()


def logado(login):
    """Cliente sem X-Comunidade (como a tela "Tenho um código")."""
    return entrar_api(login, SENHA, comunidade_id=None)


def com_comunidade(login, comunidade_id):
    token = sessao_de(login)["access_token"]
    return entrar_api_cab(token, comunidade_id)


def entrar_api_cab(token, comunidade_id):
    from conftest import Api

    return Api({"Authorization": f"Bearer {token}", "X-Comunidade": str(comunidade_id)}, str(comunidade_id))


def usar(api, codigo):
    return api.post("/convites/usar", json={"codigo": codigo})


def nova_comunidade(banco, nome):
    with banco, banco.cursor() as cur:
        cur.execute("INSERT INTO comunidade (nome) VALUES (%s) RETURNING id, nome", (nome,))
        linha = cur.fetchone()
        cur.execute("SELECT criar_permissoes_padrao(%s)", (linha["id"],))
    return linha


@pytest.fixture
def cena(dono, criar_conta, hoje):
    """victor (Membro) emprestou o livro e a furadeira à Ana (contato ligado) e o CD à Bia (outro
    contato, outra conta ligada). Ana e Bia só têm acesso de convidado: sem participação nenhuma."""
    criar_conta("ana@exemplo.com", "ana", SENHA, situacao=None)
    criar_conta("bia@exemplo.com", "bia", SENHA, situacao=None)
    ana, bia = logado("ana"), logado("bia")
    c_ana, c_bia = novo_contato(dono, "Ana Souza"), novo_contato(dono, "Bia Souza")
    assert usar(ana, dono.post(f"/contatos/{c_ana}/convite").json()["codigo"]).status_code == 200
    assert usar(bia, dono.post(f"/contatos/{c_bia}/convite").json()["codigo"]).status_code == 200
    livro = emprestar(dono, novo_objeto(dono, "Dom Casmurro"), c_ana, "2026-11-02", 10)
    cd = emprestar(dono, novo_objeto(dono, "Abbey Road", categoria="CD"), c_bia, "2026-11-02", 10)
    ana, bia = com_comunidade("ana", dono.comunidade_id), com_comunidade("bia", dono.comunidade_id)
    return {"dono": dono, "ana": ana, "bia": bia, "c_ana": c_ana, "c_bia": c_bia, "livro": livro, "cd": cd}


# --- POST /convites/usar ------------------------------------------------------------------------------


def test_usar_codigo_sem_comunidade(dono, criar_conta, comunidade):
    criar_conta("ana@exemplo.com", "ana", SENHA, situacao=None)
    contato = novo_contato(dono, "Ana Souza")
    codigo = dono.post(f"/contatos/{contato}/convite").json()["codigo"]
    ana = logado("ana")  # sem X-Comunidade e sem nenhuma comunidade
    assert ana.comunidade_id is None
    resposta = usar(ana, codigo.lower().replace("-", " "))
    assert resposta.status_code == 200, resposta.json()
    assert resposta.json() == {"comunidade": {"id": str(comunidade["id"]), "nome": "Comunidade teste"}, "dono": {"username": "victor"}}
    item = dono.get(f"/contatos/{contato}").json()
    assert (item["usa_o_sistema"], item["convite"]) == (True, None)
    c = sessao_de("ana")["conta"]["comunidades"]
    assert c == [{
        "id": str(comunidade["id"]), "nome": "Comunidade teste", "papel": "Convidado",
        "modulos": ["peguei_emprestado"], "pessoal": False, "convidado": True,
    }]
    assert erro(usar(ana, codigo)) == INVALIDO  # uso único


def test_usar_codigo_ignora_o_x_comunidade_enviado(dono, criar_conta, banco):
    outra = nova_comunidade(banco, "Outra")
    criar_conta("ana@exemplo.com", "ana", SENHA, situacao=None)
    codigo = dono.post(f"/contatos/{novo_contato(dono, 'Ana')}/convite").json()["codigo"]
    ana = com_comunidade("ana", outra["id"])  # cabeçalho de uma comunidade qualquer: a do código vale
    assert usar(ana, codigo).json()["comunidade"]["nome"] == "Comunidade teste"


def test_usar_codigo_no_uso_pessoal_mostra_nome_de_convidado(banco, criar_conta, hoje):
    cliente.post("/auth/criar-conta", json={
        "email": "d@exemplo.com", "username": "dona", "nome_completo": "Dona Maria", "senha": SENHA, "confirmacao_senha": SENHA, "modo": "pessoal"})
    dona = entrar_api("dona", SENHA)
    codigo = dona.post(f"/contatos/{novo_contato(dona, 'Ana')}/convite").json()["codigo"]
    criar_conta("ana@exemplo.com", "ana", SENHA, situacao=None)
    resposta = usar(logado("ana"), codigo)
    assert resposta.json()["comunidade"]["nome"] == "Empréstimos de dona"
    assert resposta.json()["dono"] == {"username": "dona"}
    assert sessao_de("ana")["conta"]["comunidades"][0]["pessoal"] is True


def test_ja_membro_aprovado_vira_so_ligacao(dono, criar_conta, comunidade):
    criar_conta("ana@exemplo.com", "ana", SENHA)  # Membro Aprovada na mesma comunidade
    contato = novo_contato(dono, "Ana Souza")
    codigo = dono.post(f"/contatos/{contato}/convite").json()["codigo"]
    resposta = usar(logado("ana"), codigo)
    assert resposta.status_code == 200, resposta.json()
    assert resposta.json()["comunidade"]["nome"] == "Comunidade teste"
    comunidades = sessao_de("ana")["conta"]["comunidades"]
    assert [(c["papel"], c["convidado"]) for c in comunidades] == [("Membro", False)]  # acesso continua de membro
    assert dono.get(f"/contatos/{contato}").json()["usa_o_sistema"] is True


def test_usar_codigo_erros(dono, criar_conta, hoje):
    criar_conta("ana@exemplo.com", "ana", SENHA, situacao=None)
    ana = logado("ana")
    assert erro(usar(ana, "  ")) == "Informe o código do convite"
    assert erro(usar(ana, None)) == "Informe o código do convite"
    assert erro(usar(ana, "ZZZZ-ZZZZ")) == INVALIDO
    contato = novo_contato(dono, "Ana Souza")
    codigo = dono.post(f"/contatos/{contato}/convite").json()["codigo"]
    hoje("2026-11-10")  # venceu
    assert erro(usar(ana, codigo)) == INVALIDO
    assert erro(usar(dono, dono.post(f"/contatos/{novo_contato(dono, 'Eu')}/convite").json()["codigo"])) == (
        "Você não pode usar o convite de um contato seu"
    )
    assert cliente.post("/convites/usar", json={"codigo": "ZZZZ-ZZZZ"}).status_code == 401  # exige login


def test_um_contato_por_dono_na_mesma_comunidade(dono, criar_conta):
    criar_conta("ana@exemplo.com", "ana", SENHA, situacao=None)
    ana = logado("ana")
    c1, c2 = novo_contato(dono, "Ana 1"), novo_contato(dono, "Ana 2")
    assert usar(ana, dono.post(f"/contatos/{c1}/convite").json()["codigo"]).status_code == 200
    resposta = usar(ana, dono.post(f"/contatos/{c2}/convite").json()["codigo"])
    assert erro(resposta, 409) == "Sua conta já está ligada a um contato deste dono"


def test_limite_de_tentativas(dono, criar_conta, hoje):
    criar_conta("ana@exemplo.com", "ana", SENHA, situacao=None)
    ana = logado("ana")
    for _ in range(10):
        assert erro(usar(ana, "AAAA-AAAA")) == INVALIDO
    codigo = dono.post(f"/contatos/{novo_contato(dono, 'Ana')}/convite").json()["codigo"]
    assert erro(usar(ana, codigo), 429) == "Muitas tentativas. Tente novamente mais tarde"
    hoje("2026-11-02", "13:01")
    assert usar(ana, codigo).status_code == 200


def test_ligacoes_continua_existindo(dono, criar_conta):
    criar_conta("ana@exemplo.com", "ana", SENHA)
    codigo = dono.post(f"/contatos/{novo_contato(dono, 'Ana')}/convite").json()["codigo"]
    ana = entrar_api("ana", SENHA)
    assert ana.post("/peguei-emprestado/ligacoes", json={"codigo": codigo}).json() == {"dono": {"username": "victor"}}


# --- o que o convidado faz -----------------------------------------------------------------------------


def test_convidado_ve_so_os_proprios_emprestimos(cena):
    ana, bia = cena["ana"], cena["bia"]
    lista = ana.get("/peguei-emprestado").json()
    assert [i["objeto"]["nome"] for i in lista["em_aberto"]["itens"]] == ["Dom Casmurro"]
    assert lista["ligacoes"] == 1
    assert [i["objeto"]["nome"] for i in bia.get("/peguei-emprestado").json()["em_aberto"]["itens"]] == ["Abbey Road"]
    assert ana.get(f"/peguei-emprestado/{cena['livro']}").status_code == 200
    assert erro(ana.get(f"/peguei-emprestado/{cena['cd']}"), 404) == "Empréstimo não encontrado"
    assert ana.get(f"/peguei-emprestado/{cena['cd']}/foto").status_code == 404


def test_convidado_informa_devolucao_com_foto_e_dono_confirma(cena, hoje):
    ana, dono = cena["ana"], cena["dono"]
    hoje("2026-11-10")
    resposta = ana.post(
        f"/peguei-emprestado/{cena['livro']}/devolucao",
        data={"comentario": "Deixei na portaria"}, files={"foto": ("d.png", png(), "image/png")},
    )
    assert resposta.status_code == 200, resposta.json()
    assert resposta.json()["aviso_devolucao"]["comentario"] == "Deixei na portaria"
    assert resposta.json()["pode_informar_devolucao"] is False
    assert dono.get(f"/emprestimos/{cena['livro']}").json()["aviso_devolucao"]["username"] == "ana"
    assert ana.get(f"/peguei-emprestado/{cena['livro']}/foto-aviso").headers["content-type"] == "image/webp"
    sem_foto = ana.post(f"/peguei-emprestado/{cena['cd']}/devolucao", data={})
    assert sem_foto.status_code == 404  # o CD é da Bia
    assert dono.post(f"/emprestimos/{cena['livro']}/devolucao", json={"estado_conservacao_retorno": "Bom"}).status_code == 200
    assert ana.get(f"/peguei-emprestado/{cena['livro']}").json()["situacao"] == "Devolvido"


def test_convidado_sem_foto_nao_informa(cena):
    resposta = cena["ana"].post(f"/peguei-emprestado/{cena['livro']}/devolucao", data={})
    assert erro(resposta) == "Anexe uma foto do objeto"


def test_convidado_usa_codigo_na_propria_comunidade(cena, criar_conta):
    novo = novo_contato(cena["dono"], "Outro")
    codigo = cena["dono"].post(f"/contatos/{novo}/convite").json()["codigo"]
    assert cena["ana"].post("/peguei-emprestado/ligacoes", json={"codigo": codigo}).status_code == 409  # já ligada a um contato do dono


# --- 403 em tudo o resto ---------------------------------------------------------------------------------

ROTAS_PROIBIDAS = [
    ("get", "/objetos"), ("post", "/objetos"), ("get", "/contatos"), ("post", "/contatos"),
    ("get", "/emprestimos"), ("get", "/emprestimos/opcoes"), ("post", "/emprestimos"), ("get", "/painel"),
    ("get", "/configuracoes/pontos-facultativos"), ("get", "/configuracoes/datas-nao-uteis"),
    ("get", "/comunidade/objetos"), ("get", "/pedidos/meus"), ("get", "/pedidos/recebidos"),
    ("get", "/participacoes"), ("get", "/permissoes"), ("get", "/permissoes/Membro"),
    ("get", "/contas"), ("get", "/comunidades"),
]


@pytest.mark.parametrize("metodo,caminho", ROTAS_PROIBIDAS)
def test_convidado_recebe_403_no_resto(cena, metodo, caminho):
    kwargs = {"json": {}} if metodo == "post" else {}
    resposta = getattr(cena["ana"], metodo)(caminho, **kwargs)
    assert resposta.status_code == 403, (caminho, resposta.status_code, resposta.text)
    assert resposta.json()["detail"] == SEM_PERMISSAO


def test_convidado_403_em_rotas_com_id(cena):
    ana, dono = cena["ana"], cena["dono"]
    objeto = dono.get("/objetos").json()["itens"][0]["id"]
    for metodo, caminho in [
        ("get", f"/objetos/{objeto}"), ("get", f"/objetos/{objeto}/foto"), ("get", f"/emprestimos/{cena['livro']}"),
        ("get", f"/emprestimos/{cena['livro']}/foto-devolucao"), ("get", f"/contatos/{cena['c_ana']}"),
        ("post", f"/contatos/{cena['c_ana']}/convite"), ("delete", f"/contatos/{cena['c_ana']}/ligacao"),
        ("get", f"/comunidade/objetos/{objeto}/foto"), ("post", f"/comunidade/objetos/{objeto}/pedidos"),
        ("post", f"/emprestimos/{cena['livro']}/devolucao"), ("post", f"/emprestimos/{cena['livro']}/cancelamento"),
    ]:
        kwargs = {"json": {"estado_conservacao_retorno": "Bom"}} if metodo == "post" else {}
        assert getattr(ana, metodo)(caminho, **kwargs).status_code == 403, caminho
    assert dono.get(f"/contatos/{cena['c_ana']}").json()["usa_o_sistema"] is True  # nada mudou


def test_convidado_nao_usa_conta_escolhida(cena):
    ana = cena["ana"]
    outra = ana.get("/auth/eu").json()["id"]
    assert ana.get(f"/peguei-emprestado?conta={cena['dono'].conta_id}").status_code == 403
    assert ana.get(f"/peguei-emprestado?conta={outra}").status_code == 403  # nem a própria
    assert ana.get(f"/peguei-emprestado/{cena['livro']}?conta={cena['dono'].conta_id}").status_code == 403


def test_permissoes_do_papel_membro_nao_mudam_o_convidado(cena, banco):
    mudar_permissao(banco, cena["dono"].comunidade_id, "peguei_emprestado", cadastrar=False, consultar=False)
    ana = cena["ana"]
    assert ana.get("/peguei-emprestado").status_code == 200
    resposta = ana.post(f"/peguei-emprestado/{cena['livro']}/devolucao", data={})
    assert erro(resposta) == "Anexe uma foto do objeto"  # passou pela permissão
    assert cena["dono"].get("/peguei-emprestado").status_code == 403  # o Membro continua sem


# --- isolamento (RN99) ---------------------------------------------------------------------------------------


def test_convidado_de_c_nao_acessa_d(cena, banco, criar_conta, hoje):
    d = nova_comunidade(banco, "Comunidade D")
    criar_conta("dora@exemplo.com", "dora", SENHA, comunidade=d)
    dora = entrar_api("dora", SENHA, d["id"])
    emprestar(dora, novo_objeto(dora, "Livro de D"), novo_contato(dora, "Ana de D"), "2026-11-02", 10)
    ana_em_d = com_comunidade("ana", d["id"])
    for caminho in ("/peguei-emprestado", "/objetos", "/contatos", "/emprestimos", "/painel"):
        assert ana_em_d.get(caminho).status_code == 403, caminho
    assert ana_em_d.post("/convites/usar", json={"codigo": "AAAA-AAAA"}).status_code == 422  # a rota é sem comunidade
    assert [c["nome"] for c in sessao_de("ana")["conta"]["comunidades"]] == ["Comunidade teste"]


def test_convidado_so_ve_a_ligacao_dele_mesmo_com_dois_donos(cena, criar_conta, hoje):
    """Ana também pegou algo emprestado de outro dono, na mesma comunidade: vê os dois, nada mais."""
    criar_conta("caio@exemplo.com", "caio", SENHA)
    caio = entrar_api("caio", SENHA)
    contato = novo_contato(caio, "Ana (Caio)")
    emp = emprestar(caio, novo_objeto(caio, "Furadeira"), contato, "2026-11-02", 5)
    novo_contato(caio, "Outra pessoa")
    assert usar(logado("ana"), caio.post(f"/contatos/{contato}/convite").json()["codigo"]).status_code == 200
    ana = cena["ana"]
    itens = ana.get("/peguei-emprestado").json()["em_aberto"]["itens"]
    assert sorted((i["objeto"]["nome"], i["dono"]["username"]) for i in itens) == [
        ("Dom Casmurro", "victor"), ("Furadeira", "caio")]
    assert ana.get(f"/peguei-emprestado/{emp}").status_code == 200


def test_rls_convidado_so_enxerga_a_comunidade_do_pedido(cena, banco):
    """Direto no banco, com a variável de A, nenhuma linha de B; e a tabela espelho só tem ids."""
    with na_comunidade(banco, cena["dono"].comunidade_id) as cur:
        cur.execute("SELECT count(*) AS n FROM contato")
        assert cur.fetchone()["n"] == 2
    with banco, banco.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM contato")  # sem a variável: nada
        assert cur.fetchone()["n"] == 0
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'ligacao_convidado' ORDER BY 1")
        assert [c["column_name"] for c in cur.fetchall()] == ["comunidade_id", "conta_id", "contato_id", "ligado_em"]
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'convite_indice' ORDER BY 1")
        assert [c["column_name"] for c in cur.fetchall()] == ["codigo", "comunidade_id", "contato_id"]


# --- perder o acesso ----------------------------------------------------------------------------------------------


def espelho(banco, contato_id):
    with banco, banco.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM ligacao_convidado WHERE contato_id = %s", (contato_id,))
        return cur.fetchone()["n"]


def test_desfazer_ligacao_tira_o_acesso(cena, banco):
    ana, dono = cena["ana"], cena["dono"]
    assert espelho(banco, cena["c_ana"]) == 1
    assert dono.delete(f"/contatos/{cena['c_ana']}/ligacao").status_code == 204
    assert erro(ana.get("/peguei-emprestado"), 403) == SEM_PERMISSAO  # no próximo pedido
    assert sessao_de("ana")["conta"]["comunidades"] == []
    assert espelho(banco, cena["c_ana"]) == 0
    assert dono.get(f"/emprestimos/{cena['livro']}").status_code == 200  # os dados continuam do dono
    # e o código novo devolve o acesso
    codigo = dono.post(f"/contatos/{cena['c_ana']}/convite").json()["codigo"]
    assert usar(logado("ana"), codigo).status_code == 200
    assert ana.get("/peguei-emprestado").status_code == 200


def test_excluir_contato_tira_o_acesso(cena, banco):
    ana, dono = cena["ana"], cena["dono"]
    dono.post(f"/emprestimos/{cena['livro']}/devolucao", json={"estado_conservacao_retorno": "Bom"})
    assert dono.delete(f"/contatos/{cena['c_ana']}").status_code == 204
    assert erro(ana.get("/peguei-emprestado"), 403) == SEM_PERMISSAO
    assert espelho(banco, cena["c_ana"]) == 0
    assert dono.get("/emprestimos").status_code == 200
    assert cena["bia"].get("/peguei-emprestado").status_code == 200  # só a ligação excluída


def test_ligacao_some_com_a_conta_ou_a_comunidade(cena, banco):
    with banco, banco.cursor() as cur:
        cur.execute("DELETE FROM conta WHERE username = 'bia'")
    assert espelho(banco, cena["c_bia"]) == 0
    with banco, banco.cursor() as cur:
        cur.execute("DELETE FROM comunidade")
        cur.execute("SELECT count(*) AS n FROM ligacao_convidado")
        assert cur.fetchone()["n"] == 0
        cur.execute("SELECT count(*) AS n FROM convite_indice")
        assert cur.fetchone()["n"] == 0


def test_conta_desativada_ou_comunidade_desativada_perde_o_acesso(cena, banco):
    with banco, banco.cursor() as cur:
        cur.execute("UPDATE comunidade SET ativa = false")
    assert cena["ana"].get("/peguei-emprestado").status_code == 403
    assert sessao_de("ana")["conta"]["comunidades"] == []


def test_indice_de_convites_acompanha_gerar_trocar_e_usar(dono, criar_conta, banco):
    contato = novo_contato(dono, "Ana")
    primeiro = dono.post(f"/contatos/{contato}/convite").json()["codigo"].replace("-", "")
    segundo = dono.post(f"/contatos/{contato}/convite").json()["codigo"].replace("-", "")
    with banco, banco.cursor() as cur:
        cur.execute("SELECT codigo, comunidade_id::text AS comunidade_id FROM convite_indice")
        assert cur.fetchall() == [{"codigo": segundo, "comunidade_id": dono.comunidade_id}]
    assert primeiro != segundo
    criar_conta("ana@exemplo.com", "ana", SENHA, situacao=None)
    assert usar(logado("ana"), segundo).status_code == 200
    with banco, banco.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM convite_indice")
        assert cur.fetchone()["n"] == 0  # usado
