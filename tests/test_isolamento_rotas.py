"""Isolamento entre comunidades nas rotas de dados (RN96–RN99, RN107): com o X-Comunidade de A,
nenhuma rota lê, altera ou usa registros de B, e o calendário, os convites e o bloqueio por atraso
valem só dentro da comunidade."""

import io

import pytest
from PIL import Image

from conftest import entrar_api
from test_acervo import emprestar, erro, novo_contato, novo_objeto

SENHA = "senha-forte-10"


def png() -> bytes:
    saida = io.BytesIO()
    Image.new("RGB", (20, 10), (200, 30, 30)).save(saida, "PNG")
    return saida.getvalue()


@pytest.fixture
def comunidade_b(banco):
    """Segunda comunidade ("Comunidade B"), com as permissões padrão."""
    with banco, banco.cursor() as cur:
        cur.execute("INSERT INTO comunidade (nome) VALUES ('Comunidade B') RETURNING id, nome, ativa")
        linha = cur.fetchone()
        cur.execute("SELECT criar_permissoes_padrao(%s)", (linha["id"],))
    return linha


def aprovar(banco, conta_id, comunidade_id, papel="Membro"):
    """Participação Aprovada da conta em mais uma comunidade."""
    with banco, banco.cursor() as cur:
        cur.execute(
            "INSERT INTO participacao (conta_id, comunidade_id, papel, situacao) VALUES (%s, %s, %s, 'Aprovada')",
            (conta_id, comunidade_id, papel),
        )


def dados_de(api, nome: str) -> dict:
    """Objeto, contato, empréstimo atrasado (01/10, 5 dias) e uma data não útil, pela API."""
    objeto = novo_objeto(api, nome)
    contato = novo_contato(api, f"Contato {nome}")
    emprestimo = emprestar(api, objeto, contato, "2026-10-01", 5)
    resposta = api.post("/configuracoes/datas-nao-uteis", json={"data": "2026-12-24", "nome": f"Folga {nome}"})
    assert resposta.status_code == 201, resposta.json()
    return {"objeto": objeto, "contato": contato, "emprestimo": emprestimo, "data": resposta.json()["id"]}


@pytest.fixture
def cena(dono, criar_conta, comunidade_b):
    """victor na comunidade A e bia na B, cada um com os próprios dados."""
    criar_conta("bia@exemplo.com", "bia", SENHA, comunidade=comunidade_b)
    bia = entrar_api("bia", SENHA, comunidade_b["id"])
    de_b = dados_de(bia, "Livro de B")
    assert bia.put(f"/objetos/{de_b['objeto']}/foto", files={"foto": ("f.png", png(), "image/png")}).status_code == 200
    return {"victor": dono, "bia": bia, "b": comunidade_b, "de_a": dados_de(dono, "Livro de A"), "de_b": de_b}


@pytest.fixture
def agentes(cena, criar_conta, banco):
    """Quem pede os dados de B estando em A, sempre com alcance sobre as OUTRAS contas da comunidade
    (papel Administrador, marca "exclusivo dono"): a camada de conta (pode_agir_na_conta /
    filtro_conta) deixaria passar qualquer conta, então só as camadas de comunidade (filtro por
    comunidade_id no código + RLS) produzem o 404 e as listas sem B.

    Devolve {nome: (api, sufixo da URL)}:
    - admin_a: administrador da comunidade A, sem ?conta=;
    - plataforma: administrador da plataforma (participa de A como Administrador), sem ?conta=;
    - plataforma_conta: o mesmo, com ?conta=<victor, membro de A> (pedido no contrato; aqui a
      camada de conta também barra os registros da bia, então é o caso mais fraco).
    """
    adm = criar_conta("adm@exemplo.com", "adm_a", SENHA)
    with banco, banco.cursor() as cur:
        cur.execute("UPDATE participacao SET papel = 'Administrador' WHERE conta_id = %s", (adm["id"],))
    criar_conta("ti@exemplo.com", "equipe_ti", SENHA, perfil="Administrador")
    a = cena["victor"].comunidade_id
    plataforma = entrar_api("equipe_ti", SENHA, a)
    return {
        "admin_a": (entrar_api("adm_a", SENHA, a), ""),
        "plataforma": (plataforma, ""),
        "plataforma_conta": (plataforma, f"?conta={cena['victor'].conta_id}"),
    }


AGENTES = ["admin_a", "plataforma", "plataforma_conta"]


def retrato(api, ids: dict) -> dict:
    """Tudo o que a dona dos registros vê deles (para conferir que nada mudou)."""
    return {
        "objeto": api.get(f"/objetos/{ids['objeto']}").json(),
        "historico": api.get(f"/objetos/{ids['objeto']}/historico").json(),
        "foto": api.get(f"/objetos/{ids['objeto']}/foto").status_code,
        "contato": api.get(f"/contatos/{ids['contato']}").json(),
        "emprestimo": api.get(f"/emprestimos/{ids['emprestimo']}").json(),
        "datas": api.get("/configuracoes/datas-nao-uteis").json(),
    }


OBJETO = {"nome": "Trocado", "categoria": "CD", "estado_conservacao": "Bom"}
ROTAS_COM_ID = [
    ("get", "/objetos/{objeto}", {}),
    ("put", "/objetos/{objeto}", {"json": OBJETO}),
    ("delete", "/objetos/{objeto}", {}),
    ("get", "/objetos/{objeto}/historico", {}),
    ("put", "/objetos/{objeto}/foto", {"files": {"foto": ("foto.png", png(), "image/png")}}),
    ("get", "/objetos/{objeto}/foto", {}),  # a bia tem foto: 404 aqui só pela comunidade
    ("delete", "/objetos/{objeto}/foto", {}),
    ("get", "/contatos/{contato}", {}),
    ("put", "/contatos/{contato}", {"json": {"nome": "Trocado"}}),
    ("delete", "/contatos/{contato}", {}),
    ("post", "/contatos/{contato}/convite", {}),
    ("delete", "/contatos/{contato}/ligacao", {}),
    ("get", "/emprestimos/{emprestimo}", {}),
    ("patch", "/emprestimos/{emprestimo}", {"json": {"observacao": "Trocada"}}),
    ("post", "/emprestimos/{emprestimo}/renovacoes", {"json": {"dias_adicionais": 5}}),
    ("post", "/emprestimos/{emprestimo}/cancelamento", {}),
    ("post", "/emprestimos/{emprestimo}/devolucao", {"json": {"estado_conservacao_retorno": "Bom"}}),
    ("post", "/emprestimos/{emprestimo}/nao-devolucao", {"json": {"motivo": "Sumiu na mudança"}}),
    ("put", "/configuracoes/datas-nao-uteis/{data}", {"json": {"data": "2026-12-25", "nome": "Trocada"}}),
    ("delete", "/configuracoes/datas-nao-uteis/{data}", {}),
]


@pytest.mark.parametrize("agente", AGENTES)
@pytest.mark.parametrize(("metodo", "caminho", "extra"), ROTAS_COM_ID, ids=[f"{m} {c}" for m, c, _ in ROTAS_COM_ID])
def test_id_de_outra_comunidade_404(cena, agentes, agente, metodo, caminho, extra):
    api, sufixo = agentes[agente]
    bia, de_b = cena["bia"], cena["de_b"]
    antes = retrato(bia, de_b)
    resposta = getattr(api, metodo)(caminho.format(**de_b) + sufixo, **extra)
    assert resposta.status_code == 404, resposta.text
    assert retrato(bia, de_b) == antes


@pytest.mark.parametrize("agente", ["victor", *AGENTES])
def test_listas_so_da_comunidade(cena, agentes, agente):
    api, sufixo = (cena["victor"], "") if agente == "victor" else agentes[agente]
    assert [o["nome"] for o in api.get("/objetos" + sufixo).json()["itens"]] == ["Livro de A"]
    assert [c["nome"] for c in api.get("/contatos" + sufixo).json()["itens"]] == ["Contato Livro de A"]
    assert [e["objeto"]["nome"] for e in api.get("/emprestimos" + sufixo).json()["itens"]] == ["Livro de A"]
    painel = api.get("/painel" + sufixo).json()
    assert [i["objeto"] for i in painel["atrasados"]["itens"]] == ["Livro de A"]
    opcoes = api.get("/emprestimos/opcoes" + sufixo).json()
    assert [c["nome"] for c in opcoes["contatos"]] == ["Contato Livro de A"]
    # a lista de datas é sempre de uma conta (a própria ou a do ?conta=)
    datas = api.get(f"/configuracoes/datas-nao-uteis?conta={cena['victor'].conta_id}").json()["itens"]
    assert [d["nome"] for d in datas] == ["Folga Livro de A"]


def test_controle_mesmo_admin_em_b_ve_os_registros(cena, agentes, banco):
    """Controle dos dois testes acima: o MESMO administrador, também Administrador em B e trabalhando
    em B, alcança os registros da bia. Só a comunidade mudou, então o 404 trabalhando em A vem das
    camadas de comunidade, não da camada de conta."""
    api_a, _ = agentes["admin_a"]
    with banco, banco.cursor() as cur:
        cur.execute("SELECT id FROM conta WHERE username = 'adm_a'")
        adm_id = cur.fetchone()["id"]
    aprovar(banco, adm_id, cena["b"]["id"], papel="Administrador")
    api_b = entrar_api("adm_a", SENHA, cena["b"]["id"])
    de_b = cena["de_b"]
    for caminho in (f"/objetos/{de_b['objeto']}", f"/objetos/{de_b['objeto']}/foto", f"/contatos/{de_b['contato']}",
                    f"/emprestimos/{de_b['emprestimo']}"):
        assert api_b.get(caminho).status_code == 200, caminho
        assert api_a.get(caminho).status_code == 404, caminho
    assert "Livro de B" in [o["nome"] for o in api_b.get("/objetos").json()["itens"]]


def test_membro_em_duas_comunidades_ve_uma_de_cada_vez(cena, banco):
    aprovar(banco, cena["victor"].conta_id, cena["b"]["id"])
    victor_b = entrar_api("victor", SENHA, cena["b"]["id"])
    assert victor_b.get("/objetos").json()["itens"] == []
    novo_objeto(victor_b, "Livro do victor em B")
    assert [o["nome"] for o in victor_b.get("/objetos").json()["itens"]] == ["Livro do victor em B"]
    assert victor_b.get("/contatos").json()["itens"] == []
    assert victor_b.get("/emprestimos").json()["itens"] == []
    assert victor_b.get("/configuracoes/datas-nao-uteis").json()["itens"] == []
    assert victor_b.get(f"/objetos/{cena['de_a']['objeto']}").status_code == 404  # o de A, trabalhando em B
    assert [o["nome"] for o in cena["victor"].get("/objetos").json()["itens"]] == ["Livro de A"]


def test_calendario_por_comunidade(dono, banco, comunidade_b):
    aprovar(banco, dono.conta_id, comunidade_b["id"])
    victor_b = entrar_api("victor", SENHA, comunidade_b["id"])
    pontos = {"carnaval": False, "cinzas": True, "corpus_christi": False}
    assert dono.put("/configuracoes/pontos-facultativos", json=pontos).status_code == 200
    marcas_a = {p["chave"]: p["nao_util"] for p in dono.get("/configuracoes/pontos-facultativos").json()["pontos"]}
    marcas_b = {p["chave"]: p["nao_util"] for p in victor_b.get("/configuracoes/pontos-facultativos").json()["pontos"]}
    assert marcas_a == pontos
    assert marcas_b == {"carnaval": True, "cinzas": False, "corpus_christi": True}  # padrões (RN58)
    # edição do ponto em A também não vaza para B
    editado = {"nome": "Carnaval do victor", "datas": ["2026-02-16"]}
    assert dono.put("/configuracoes/pontos-facultativos/carnaval", json=editado).status_code == 200
    carnaval_b = victor_b.get("/configuracoes/pontos-facultativos").json()["pontos"][0]
    assert (carnaval_b["nome"], carnaval_b["datas_editadas"]) == ("Carnaval (segunda e terça)", False)
    # data não útil em A (terça 17/11) não muda o vencimento de um empréstimo em B que vence nesse dia
    e_a = emprestar(dono, novo_objeto(dono, "Livro A"), novo_contato(dono, "Ana"), "2026-11-02", 15)
    e_b = emprestar(victor_b, novo_objeto(victor_b, "Livro B"), novo_contato(victor_b, "Ana"), "2026-11-02", 15)
    assert dono.post("/configuracoes/datas-nao-uteis", json={"data": "2026-11-17", "nome": "Folga"}).status_code == 201
    assert dono.get(f"/emprestimos/{e_a}").json()["vencimento_efetivo"] == "2026-11-18"
    em_b = victor_b.get(f"/emprestimos/{e_b}").json()
    assert (em_b["data_limite"], em_b["vencimento_efetivo"]) == ("2026-11-17", "2026-11-17")
    assert victor_b.get("/emprestimos/previa?prazo_dias=15").json()["texto"] == "Data limite: 17/11/2026 — faltam 15 dias"


def test_convite_de_outra_comunidade_invalido(cena, criar_conta, banco):
    bia, b = cena["bia"], cena["b"]
    ana = criar_conta("ana@exemplo.com", "ana", SENHA)  # Aprovada em A
    aprovar(banco, ana["id"], b["id"])  # e em B
    codigo = bia.post(f"/contatos/{novo_contato(bia, 'Ana Souza')}/convite").json()["codigo"]
    ana_em_a = entrar_api("ana", SENHA, cena["victor"].comunidade_id)
    resposta = ana_em_a.post("/peguei-emprestado/ligacoes", json={"codigo": codigo})
    assert erro(resposta) == "Código de convite inválido ou expirado"
    ana_em_b = entrar_api("ana", SENHA, b["id"])
    resposta = ana_em_b.post("/peguei-emprestado/ligacoes", json={"codigo": codigo})
    assert resposta.status_code == 200, resposta.json()
    assert resposta.json() == {"dono": {"username": "bia"}}
    assert ana_em_b.get("/peguei-emprestado").json()["ligacoes"] == 1
    assert ana_em_a.get("/peguei-emprestado").json()["ligacoes"] == 0  # a ligação é de B


def test_tentativa_errada_fica_na_comunidade_do_pedido(cena, criar_conta, banco):
    """A tentativa errada é gravada numa conexão à parte, que também define a comunidade (RLS)."""
    criar_conta("ana@exemplo.com", "ana", SENHA)
    ana = entrar_api("ana", SENHA, cena["victor"].comunidade_id)
    assert erro(ana.post("/peguei-emprestado/ligacoes", json={"codigo": "ZZZZ-ZZZZ"})) == "Código de convite inválido ou expirado"
    with banco, banco.cursor() as cur:
        cur.execute("SELECT set_config('app.comunidade_id', %s, true)", (str(cena["victor"].comunidade_id),))
        cur.execute("SELECT count(*) AS n FROM tentativa_convite")
        assert cur.fetchone()["n"] == 1


def test_bloqueio_por_atraso_nao_cruza(dono, banco, comunidade_b):
    aprovar(banco, dono.conta_id, comunidade_b["id"])
    victor_b = entrar_api("victor", SENHA, comunidade_b["id"])
    ana_a = novo_contato(dono, "Ana Souza")
    emprestar(dono, novo_objeto(dono, "Livro A"), ana_a, "2026-10-01", 5)  # atrasada em A
    ana_b = novo_contato(victor_b, "Ana Souza")
    contatos_b = victor_b.get("/emprestimos/opcoes").json()["contatos"]
    assert [(c["nome"], c["bloqueado"]) for c in contatos_b] == [("Ana Souza", False)]
    assert victor_b.get("/contatos").json()["itens"][0]["tem_atraso"] is False
    emprestar(victor_b, novo_objeto(victor_b, "Livro B"), ana_b, "2026-11-02", 10)  # RN20 só em A
    assert dono.get("/emprestimos/opcoes").json()["contatos"][0]["bloqueado"] is True


def test_painel_cadastros_pendentes(dono, criar_conta, banco, comunidade_b):
    admin = criar_conta("adm@exemplo.com", "adm", SENHA)
    with banco, banco.cursor() as cur:
        cur.execute("UPDATE participacao SET papel = 'Administrador' WHERE conta_id = %s", (admin["id"],))
    criar_conta("pend1@exemplo.com", "pend1", SENHA, situacao="Pendente")
    criar_conta("pend2@exemplo.com", "pend2", SENHA, situacao="Pendente")
    criar_conta("pend3@exemplo.com", "pend3", SENHA, comunidade=comunidade_b, situacao="Pendente")  # de B
    criar_conta("susp1@exemplo.com", "susp1", SENHA, situacao="Suspensa")
    adm = entrar_api("adm", SENHA, dono.comunidade_id)
    assert adm.get("/painel").json()["cadastros_pendentes"] == 2
    assert dono.get("/painel").json()["cadastros_pendentes"] == 0


def test_codigo_repetido_de_outra_comunidade_sorteia_outro(cena, monkeypatch):
    """O código é único entre todas as comunidades, mas o RLS esconde os das outras: se o sorteio
    repetir um código de B, o convite de A é gravado com outro código."""
    from app.rotas import contatos

    codigo_b = cena["bia"].post(f"/contatos/{cena['de_b']['contato']}/convite").json()["codigo"].replace("-", "")
    sorteios = iter([codigo_b, "K7PM29QX"])
    monkeypatch.setattr(contatos, "gerar_codigo", lambda: next(sorteios))
    resposta = cena["victor"].post(f"/contatos/{cena['de_a']['contato']}/convite")
    assert resposta.status_code == 200, resposta.text
    assert resposta.json()["codigo"] == "K7PM-29QX"
    assert cena["bia"].get(f"/contatos/{cena['de_b']['contato']}").json()["convite"]["codigo"] == codigo_b[:4] + "-" + codigo_b[4:]
