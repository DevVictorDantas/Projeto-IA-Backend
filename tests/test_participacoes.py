"""Busca de comunidades (RN96), pedido de participação (RN103) e gestão das participações pelo
administrador da comunidade: aprovar, recusar, suspender, reativar e mudar o papel (RN100, RN101)."""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import app

cliente = TestClient(app)
SENHA = "senha-forte-10"
MSG_SEM_PERMISSAO = "Você não tem permissão para esta ação"
MSG_ESCOLHA = "Escolha a comunidade"
MSG_SUSPENSA = "Sua participação nesta comunidade está suspensa. Fale com o administrador da comunidade"
MSG_ULTIMO_ADMIN = "É preciso manter pelo menos um administrador na comunidade"
MSG_SO_PENDENTES = "Só é possível recusar cadastros pendentes"
CAMPOS_ITEM = {"id", "conta_id", "username", "email", "papel", "situacao", "pedido_em"}


# --- ajudantes ---------------------------------------------------------------------------------


def nova_comunidade(banco, nome, ativa=True):
    with banco, banco.cursor() as cur:
        cur.execute("INSERT INTO comunidade (nome, ativa) VALUES (%s, %s) RETURNING id, nome", (nome, ativa))
        linha = cur.fetchone()
        cur.execute("SELECT criar_permissoes_padrao(%s)", (linha["id"],))
    return linha


def nova_conta(banco, username, plataforma=False):
    from app.seguranca import gerar_hash_senha

    with banco, banco.cursor() as cur:
        cur.execute(
            "INSERT INTO conta (email, username, senha_hash, administrador_plataforma) VALUES (%s, %s, %s, %s)"
            " RETURNING id, email, username",
            (f"{username}@exemplo.com", username, gerar_hash_senha(SENHA), plataforma),
        )
        return cur.fetchone()


def participar(banco, conta, comunidade, papel="Membro", situacao="Aprovada"):
    with banco, banco.cursor() as cur:
        cur.execute(
            "INSERT INTO participacao (conta_id, comunidade_id, papel, situacao) VALUES (%s, %s, %s, %s)"
            " RETURNING id",
            (conta["id"], comunidade["id"], papel, situacao),
        )
        return cur.fetchone()["id"]


def situacao_no_banco(banco, participacao_id):
    with banco.cursor() as cur:
        cur.execute("SELECT papel::text AS papel, situacao::text AS situacao FROM participacao WHERE id = %s", (participacao_id,))
        linha = cur.fetchone()
    banco.rollback()
    return linha


def sessao(login, comunidade=None) -> dict:
    """Cabeçalhos de uma conta conectada, com o X-Comunidade quando pedido."""
    resposta = cliente.post("/auth/entrar", json={"login": login, "senha": SENHA})
    assert resposta.status_code == 200, resposta.json()
    headers = {"Authorization": f"Bearer {resposta.json()['access_token']}"}
    if comunidade is not None:
        headers["X-Comunidade"] = str(comunidade["id"])
    return headers


# --- busca pública (RN96) ----------------------------------------------------------------------


def busca(q=None):
    return cliente.get("/comunidades/busca", params={} if q is None else {"q": q})


def test_busca_publica(banco):
    aurora = nova_comunidade(banco, "Residencial Aurora")
    tech = nova_comunidade(banco, "AURORA Tech")
    nova_comunidade(banco, "Aurora Antiga", ativa=False)
    nova_comunidade(banco, "Escola Central")
    resposta = busca("aur")  # sem token
    assert resposta.status_code == 200
    assert resposta.json() == [{"id": str(tech["id"]), "nome": "AURORA Tech"}, {"id": str(aurora["id"]), "nome": "Residencial Aurora"}]
    assert [c["nome"] for c in busca("  RORA  ").json()] == ["AURORA Tech", "Residencial Aurora"]
    assert busca("au").json() == []  # menos de 3 letras
    assert busca("  au  ").json() == []  # conta depois do trim
    assert busca("").json() == [] and busca().json() == []
    assert busca("%").json() == []
    assert busca("%%%").json() == [] and busca("___").json() == []  # não são curingas
    assert busca("antiga").json() == []  # desativada não aparece


def test_busca_traz_no_maximo_10_por_nome(banco):
    for n in range(12, 0, -1):
        nova_comunidade(banco, f"Bloco {n:02d}")
    nomes = [c["nome"] for c in busca("bloco").json()]
    assert nomes == [f"Bloco {n:02d}" for n in range(1, 11)]


def test_busca_com_curinga_literal(banco):
    nova_comunidade(banco, "Clube 100% Leitura")
    nova_comunidade(banco, "Clube 1000 Leitura")
    assert [c["nome"] for c in busca("0% L").json()] == ["Clube 100% Leitura"]


# --- pedir participação (RN103) ----------------------------------------------------------------


@pytest.fixture
def cenario(banco):
    """A e B ativas; ana Aprovada em A; adm_a administrador de A; adm_b administrador de B."""
    a, b = nova_comunidade(banco, "Comunidade A"), nova_comunidade(banco, "Comunidade B")
    contas = {nome: nova_conta(banco, nome) for nome in ("ana", "adm_a", "adm_b")}
    participar(banco, contas["ana"], a)
    participar(banco, contas["adm_a"], a, papel="Administrador")
    participar(banco, contas["adm_b"], b, papel="Administrador")
    return {"a": a, "b": b, **contas}


def test_pedir_participacao(cenario, banco):
    ana = sessao("ana")  # sem X-Comunidade
    b = cenario["b"]
    resposta = cliente.post("/participacoes", json={"comunidade_id": str(b["id"])}, headers=ana)
    assert resposta.status_code == 201
    assert resposta.json() == {"comunidade": {"id": str(b["id"]), "nome": "Comunidade B"}, "situacao": "Pendente"}
    de_novo = cliente.post("/participacoes", json={"comunidade_id": str(b["id"])}, headers=ana)
    assert (de_novo.status_code, de_novo.json()["situacao"]) == (200, "Pendente")
    with banco.cursor() as cur:
        cur.execute(
            "SELECT papel::text AS papel, count(*) AS n FROM participacao WHERE conta_id = %s AND comunidade_id = %s GROUP BY papel",
            (cenario["ana"]["id"], b["id"]),
        )
        assert cur.fetchall() == [{"papel": "Membro", "n": 1}]
    banco.rollback()
    aprovada = cliente.post("/participacoes", json={"comunidade_id": str(cenario["a"]["id"])}, headers=ana)
    assert aprovada.status_code == 200
    assert aprovada.json() == {"comunidade": {"id": str(cenario["a"]["id"]), "nome": "Comunidade A"}, "situacao": "Aprovada"}
    c = nova_comunidade(banco, "Comunidade C")
    participar(banco, cenario["ana"], c, situacao="Suspensa")
    suspensa = cliente.post("/participacoes", json={"comunidade_id": str(c["id"])}, headers=ana)
    assert (suspensa.status_code, suspensa.json()["detail"]) == (409, MSG_SUSPENSA)


@pytest.mark.parametrize("escolha", ["sem-campo", None, "", "lixo", "inexistente", "inativa"])
def test_pedir_participacao_comunidade_invalida(cenario, banco, escolha):
    inativa = nova_comunidade(banco, "Fechada", ativa=False)
    valores = {"inexistente": str(uuid.uuid4()), "inativa": str(inativa["id"])}
    corpo = {} if escolha == "sem-campo" else {"comunidade_id": valores.get(escolha, escolha)}
    resposta = cliente.post("/participacoes", json=corpo, headers=sessao("ana"))
    assert resposta.status_code == 422
    assert resposta.json()["erros"] == [MSG_ESCOLHA]


def test_sem_participacao_pede_para_participar(banco):
    a = nova_comunidade(banco, "Comunidade A")
    nova_conta(banco, "solo")
    solo = sessao("solo")
    assert cliente.post("/participacoes", json={"comunidade_id": str(a["id"])}, headers=solo).status_code == 201
    # agora só tem pendente: não entra até a aprovação
    negado = cliente.post("/auth/entrar", json={"login": "solo", "senha": SENHA})
    assert (negado.status_code, negado.json()["detail"]) == (401, "Seu cadastro ainda está aguardando aprovação")


# --- gestão pelo administrador (RN100, RN101) --------------------------------------------------


def test_admin_aprova_recusa_suspende(cenario, banco):
    a, b = cenario["a"], cenario["b"]
    caio, duda, eva = nova_conta(banco, "caio"), nova_conta(banco, "duda"), nova_conta(banco, "eva")
    p_caio = participar(banco, caio, a, situacao="Pendente")
    p_duda = participar(banco, duda, a, situacao="Pendente")
    participar(banco, eva, b, situacao="Pendente")
    adm = sessao("adm_a", a)

    lista = cliente.get("/participacoes", headers=adm)
    assert lista.status_code == 200
    corpo = lista.json()
    assert [i["username"] for i in corpo["pendentes"]] == ["caio", "duda"]
    assert [i["username"] for i in corpo["membros"]] == ["adm_a", "ana"]
    assert all(set(i) == CAMPOS_ITEM for i in corpo["pendentes"] + corpo["membros"])
    assert corpo["pendentes"][0] == {
        "id": str(p_caio), "conta_id": str(caio["id"]), "username": "caio", "email": "caio@exemplo.com",
        "papel": "Membro", "situacao": "Pendente", "pedido_em": corpo["pendentes"][0]["pedido_em"],
    }

    # aprovar: caio entra em A
    aprovado = cliente.patch(f"/participacoes/{p_caio}", json={"situacao": "Aprovada"}, headers=adm)
    assert aprovado.status_code == 200
    assert (aprovado.json()["situacao"], aprovado.json()["papel"], aprovado.json()["username"]) == ("Aprovada", "Membro", "caio")
    assert [c["id"] for c in cliente.post("/auth/entrar", json={"login": "caio", "senha": SENHA}).json()["conta"]["comunidades"]] == [str(a["id"])]
    assert cliente.get("/objetos", headers=sessao("caio", a)).status_code == 200

    # recusar: a participação some e a pessoa pode pedir de novo
    assert cliente.delete(f"/participacoes/{p_duda}", headers=adm).status_code == 204
    assert situacao_no_banco(banco, p_duda) is None
    duda_sessao = sessao("duda")
    assert cliente.post("/participacoes", json={"comunidade_id": str(a["id"])}, headers=duda_sessao).status_code == 201

    # recusar Aprovada: 409
    recusa = cliente.delete(f"/participacoes/{p_caio}", headers=adm)
    assert (recusa.status_code, recusa.json()["detail"]) == (409, MSG_SO_PENDENTES)
    assert situacao_no_banco(banco, p_caio)["situacao"] == "Aprovada"

    # suspender: caio perde A na hora; reativar: volta
    caio_a = sessao("caio", a)
    suspenso = cliente.patch(f"/participacoes/{p_caio}", json={"situacao": "Suspensa"}, headers=adm)
    assert (suspenso.status_code, suspenso.json()["situacao"]) == (200, "Suspensa")
    negado = cliente.get("/objetos", headers=caio_a)
    assert (negado.status_code, negado.json()["detail"]) == (403, MSG_SEM_PERMISSAO)
    assert [i["situacao"] for i in cliente.get("/participacoes", headers=adm).json()["membros"] if i["username"] == "caio"] == ["Suspensa"]
    assert cliente.patch(f"/participacoes/{p_caio}", json={"situacao": "Aprovada"}, headers=adm).status_code == 200
    assert cliente.get("/objetos", headers=caio_a).status_code == 200


def test_papel_muda_so_em_participacao_aprovada(cenario, banco):
    a = cenario["a"]
    fabi = nova_conta(banco, "fabi")
    p_fabi = participar(banco, fabi, a, situacao="Pendente")
    adm = sessao("adm_a", a)
    sem_aprovar = cliente.patch(f"/participacoes/{p_fabi}", json={"papel": "Administrador"}, headers=adm)
    assert sem_aprovar.status_code == 409
    assert situacao_no_banco(banco, p_fabi) == {"papel": "Membro", "situacao": "Pendente"}
    junto = cliente.patch(f"/participacoes/{p_fabi}", json={"situacao": "Aprovada", "papel": "Administrador"}, headers=adm)
    assert junto.status_code == 200
    assert (junto.json()["situacao"], junto.json()["papel"]) == ("Aprovada", "Administrador")
    rebaixada = cliente.patch(f"/participacoes/{p_fabi}", json={"papel": "Membro"}, headers=adm)
    assert (rebaixada.status_code, rebaixada.json()["papel"]) == (200, "Membro")


@pytest.mark.parametrize("corpo", [{"situacao": "Pendente"}, {"papel": "Dono"}, {"situacao": "Aprovada", "ativa": False}])
def test_patch_fora_do_formato(cenario, banco, corpo):
    p = participar(banco, nova_conta(banco, "gil"), cenario["a"], situacao="Pendente")
    resposta = cliente.patch(f"/participacoes/{p}", json=corpo, headers=sessao("adm_a", cenario["a"]))
    assert (resposta.status_code, resposta.json()["detail"]) == (422, "Dados inválidos")


def test_ultimo_admin_da_comunidade(cenario, banco):
    a = cenario["a"]
    with banco.cursor() as cur:
        cur.execute("SELECT id FROM participacao WHERE conta_id = %s", (cenario["adm_a"]["id"],))
        p_adm = cur.fetchone()["id"]
        cur.execute("SELECT id FROM participacao WHERE conta_id = %s", (cenario["ana"]["id"],))
        p_ana = cur.fetchone()["id"]
    banco.rollback()
    adm = sessao("adm_a", a)
    for corpo in ({"situacao": "Suspensa"}, {"papel": "Membro"}, {"situacao": "Suspensa", "papel": "Membro"}):
        resposta = cliente.patch(f"/participacoes/{p_adm}", json=corpo, headers=adm)
        assert (resposta.status_code, resposta.json()["detail"]) == (409, MSG_ULTIMO_ADMIN)
    assert situacao_no_banco(banco, p_adm) == {"papel": "Administrador", "situacao": "Aprovada"}
    # a plataforma também não pode
    nova_conta(banco, "equipe_ti", plataforma=True)
    ti = sessao("equipe_ti", a)
    resposta = cliente.patch(f"/participacoes/{p_adm}", json={"situacao": "Suspensa"}, headers=ti)
    assert (resposta.status_code, resposta.json()["detail"]) == (409, MSG_ULTIMO_ADMIN)
    # com outro administrador aprovado, pode
    assert cliente.patch(f"/participacoes/{p_ana}", json={"papel": "Administrador"}, headers=adm).status_code == 200
    rebaixado = cliente.patch(f"/participacoes/{p_adm}", json={"papel": "Membro"}, headers=adm)
    assert (rebaixado.status_code, rebaixado.json()["papel"]) == (200, "Membro")
    # o administrador de outra comunidade não conta
    assert cliente.patch(f"/participacoes/{p_ana}", json={"situacao": "Suspensa"}, headers=sessao("ana", a)).status_code == 409


def test_admin_nao_ve_outras_comunidades_do_membro(cenario, banco):
    a, b = cenario["a"], cenario["b"]
    c = nova_comunidade(banco, "Comunidade C")
    participar(banco, cenario["ana"], b)
    participar(banco, cenario["ana"], c, situacao="Pendente")
    resposta = cliente.get("/participacoes", headers=sessao("adm_a", a))
    texto = resposta.text
    for proibido in (str(b["id"]), str(c["id"]), "Comunidade B", "Comunidade C", "adm_b"):
        assert proibido not in texto
    with banco.cursor() as cur:
        cur.execute("SELECT id FROM participacao WHERE comunidade_id = %s", (a["id"],))
        de_a = {str(l["id"]) for l in cur.fetchall()}
    banco.rollback()
    corpo = resposta.json()
    assert set(corpo) == {"pendentes", "membros"}
    assert {i["id"] for i in corpo["pendentes"] + corpo["membros"]} == de_a


def test_membro_nao_gerencia(cenario, banco):
    a, b = cenario["a"], cenario["b"]
    p_eva = participar(banco, nova_conta(banco, "eva"), b, situacao="Pendente")
    with banco.cursor() as cur:
        cur.execute("SELECT id FROM participacao WHERE conta_id = %s", (cenario["ana"]["id"],))
        p_ana = cur.fetchone()["id"]
    banco.rollback()
    ana = sessao("ana", a)
    for metodo, caminho, kw in (
        ("get", "/participacoes", {}),
        ("patch", f"/participacoes/{p_ana}", {"json": {"situacao": "Suspensa"}}),
        ("delete", f"/participacoes/{p_ana}", {}),
    ):
        resposta = getattr(cliente, metodo)(caminho, headers=ana, **kw)
        assert (resposta.status_code, resposta.json()["detail"]) == (403, MSG_SEM_PERMISSAO)
    # sem X-Comunidade, nem o administrador
    assert cliente.get("/participacoes", headers=sessao("adm_a")).status_code == 403
    # administrador de A com participação de B: 404, e nada muda em B
    adm = sessao("adm_a", a)
    assert cliente.patch(f"/participacoes/{p_eva}", json={"situacao": "Aprovada"}, headers=adm).status_code == 404
    assert cliente.delete(f"/participacoes/{p_eva}", headers=adm).status_code == 404
    assert cliente.patch(f"/participacoes/{uuid.uuid4()}", json={"situacao": "Aprovada"}, headers=adm).status_code == 404
    assert situacao_no_banco(banco, p_eva) == {"papel": "Membro", "situacao": "Pendente"}


def test_plataforma_gerencia_qualquer_comunidade(cenario, banco):
    b = cenario["b"]
    p_eva = participar(banco, nova_conta(banco, "eva"), b, situacao="Pendente")
    nova_conta(banco, "equipe_ti", plataforma=True)  # não participa de B
    ti = sessao("equipe_ti", b)
    assert [i["username"] for i in cliente.get("/participacoes", headers=ti).json()["pendentes"]] == ["eva"]
    assert cliente.patch(f"/participacoes/{p_eva}", json={"situacao": "Aprovada"}, headers=ti).status_code == 200


def test_pendente_nao_e_suspensa(cenario, banco):
    p = participar(banco, nova_conta(banco, "hugo"), cenario["a"], situacao="Pendente")
    resposta = cliente.patch(f"/participacoes/{p}", json={"situacao": "Suspensa"}, headers=sessao("adm_a", cenario["a"]))
    assert (resposta.status_code, resposta.json()["detail"]) == (409, "Só é possível suspender participações aprovadas")
    assert situacao_no_banco(banco, p) == {"papel": "Membro", "situacao": "Pendente"}


def test_pedidos_simultaneos_nao_dao_erro(cenario, banco):
    """Dois POST /participacoes ao mesmo tempo: o segundo espera o primeiro (índice único) e
    responde 200 com a situação, sem 500 nem participação repetida."""
    from concurrent.futures import ThreadPoolExecutor

    ana = sessao("ana")
    corpo = {"comunidade_id": str(cenario["b"]["id"])}
    with ThreadPoolExecutor(4) as grupo:
        respostas = list(grupo.map(lambda _: cliente.post("/participacoes", json=corpo, headers=ana), range(4)))
    assert sorted(r.status_code for r in respostas) == [200, 200, 200, 201]
    assert {r.json()["situacao"] for r in respostas} == {"Pendente"}
    with banco.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM participacao WHERE conta_id = %s AND comunidade_id = %s",
                    (cenario["ana"]["id"], cenario["b"]["id"]))
        assert cur.fetchone()["n"] == 1
    banco.rollback()
