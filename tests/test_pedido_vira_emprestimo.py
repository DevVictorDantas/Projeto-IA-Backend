"""Pedido aprovado → "Registrar empréstimo" (POST /pedidos/{id}/emprestimo) — FORA DA ESPEC
(facilidade de uso, 22/12; desenho em ../frontend/docs/superpowers/specs/2026-12-22-facilidade-de-uso-design.md).

Desde a revisão de 22/12 a aprovação já cria o empréstimo (tests/test_aprovar_cria_emprestimo.py); esta
rota fica para pedido Aprovado sem empréstimo: aprovado antes da mudança (simulado aqui gravando a
aprovação direto no banco) ou com o empréstimo cancelado."""

import pytest

from conftest import entrar_api, na_comunidade
from test_acervo import emprestar, erro, mudar_permissao, novo_contato, novo_objeto
from test_isolamento_rotas import comunidade_b  # noqa: F401  (fixture)
from test_pedidos import suspender

SENHA = "senha-forte-10"
ZERO = "00000000-0000-0000-0000-000000000000"
SO_APROVADO = "Só um pedido aprovado pode virar empréstimo"
JA_VIROU = "Este pedido já virou empréstimo"
SAIU = "Quem pediu não participa mais da comunidade"
INDISPONIVEL = "Este objeto não está disponível para empréstimo"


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


def pedido_de(api, objeto, dias=7) -> str:
    resposta = api.post(f"/comunidade/objetos/{objeto}/pedidos", json={"dias": dias})
    assert resposta.status_code == 201, resposta.json()
    return resposta.json()["id"]


def aprovado(banco, dono, objeto, dias=7) -> str:
    """Pedido Aprovado sem empréstimo, como os aprovados antes de a aprovação criar o empréstimo:
    o victor (fixture dono) pede o objeto da ana, e a aprovação é gravada direto no banco."""
    pedido = pedido_de(dono, objeto, dias)
    with na_comunidade(banco, dono.comunidade_id) as cur:
        cur.execute("UPDATE pedido_emprestimo SET situacao = 'Aprovado', respondido_em = now() WHERE id = %s", (pedido,))
    return pedido


def registrar(api, pedido, sufixo="", **corpo):
    return api.post(f"/pedidos/{pedido}/emprestimo{sufixo}", json=corpo)


def contatos_ligados(banco, comunidade_id, conta_ligada):
    with na_comunidade(banco, comunidade_id) as cur:
        cur.execute("SELECT id, nome, telefone, email FROM contato WHERE conta_ligada_id = %s", (conta_ligada,))
        return cur.fetchall()


def emprestimo_do_pedido(banco, comunidade_id, pedido):
    with na_comunidade(banco, comunidade_id) as cur:
        cur.execute("SELECT emprestimo_id FROM pedido_emprestimo WHERE id = %s", (pedido,))
        return cur.fetchone()["emprestimo_id"]


def total_emprestimos(banco, comunidade_id):
    with na_comunidade(banco, comunidade_id) as cur:
        cur.execute("SELECT count(*) AS n FROM emprestimo")
        return cur.fetchone()["n"]


# --- caminho feliz -------------------------------------------------------------------------------


def test_registrar_cria_contato_ligado(dono, ana, livro, banco, comunidade):
    with banco, banco.cursor() as cur:
        cur.execute("UPDATE conta SET nome_completo = 'Victor Dantas Silva' WHERE id = %s", (dono.conta_id,))
    pedido = aprovado(banco, dono, livro, dias=10)
    resposta = registrar(ana, pedido)
    assert resposta.status_code == 201, resposta.json()
    corpo = resposta.json()
    assert corpo["contato_criado"] is True
    emp = corpo["emprestimo"]
    # mesmo JSON do POST /emprestimos: data padrão hoje (RN15), prazo = dias do pedido
    assert emp["data_emprestimo"] == "2026-11-02" and emp["prazo_dias"] == 10 and emp["data_limite"] == "2026-11-12"
    assert emp["objeto"]["id"] == livro and emp["contato"]["nome"] == "Victor"
    detalhe = ana.get(f"/emprestimos/{emp['id']}").json()
    assert emp == {k: v for k, v in detalhe.items() if k != "renovacoes"}
    ligados = contatos_ligados(banco, comunidade["id"], dono.conta_id)
    assert len(ligados) == 1
    assert ligados[0]["nome"] == "Victor" and ligados[0]["telefone"] is None and ligados[0]["email"] is None  # D82
    assert str(emprestimo_do_pedido(banco, comunidade["id"], pedido)) == emp["id"]
    # quem pediu passa a ver em "Peguei emprestado"
    abertos = dono.get("/peguei-emprestado").json()["em_aberto"]["itens"]
    assert [i["id"] for i in abertos] == [emp["id"]]


def test_nome_do_contato_sem_nome_completo_e_o_username(dono, ana, livro, banco, comunidade):
    """Decisão fora do desenho: conta sem nome completo (apelido efetivo nulo) → username."""
    assert registrar(ana, aprovado(banco, dono, livro)).status_code == 201
    assert contatos_ligados(banco, comunidade["id"], dono.conta_id)[0]["nome"] == "victor"


def test_reaproveita_contato_ja_ligado(dono, ana, livro, banco, comunidade):
    primeiro = registrar(ana, aprovado(banco, dono, livro)).json()
    assert primeiro["contato_criado"] is True
    outro = novo_objeto(ana, "Memórias Póstumas")
    segundo = registrar(ana, aprovado(banco, dono, outro))
    assert segundo.status_code == 201, segundo.json()
    assert segundo.json()["contato_criado"] is False
    assert segundo.json()["emprestimo"]["contato"]["id"] == primeiro["emprestimo"]["contato"]["id"]
    assert len(contatos_ligados(banco, comunidade["id"], dono.conta_id)) == 1


def test_campos_do_corpo(dono, ana, livro, banco):
    pedido = aprovado(banco, dono, livro, dias=7)
    resposta = registrar(ana, pedido, prazo_dias="3", data_emprestimo="2026-11-01", observacao="  capa rasgada  ")
    assert resposta.status_code == 201, resposta.json()
    emp = resposta.json()["emprestimo"]
    assert emp["prazo_dias"] == 3 and emp["data_emprestimo"] == "2026-11-01" and emp["observacao"] == "capa rasgada"


def test_sem_corpo_e_prazo_nulo_assumem_os_dias_do_pedido(dono, ana, livro, banco):
    resposta = ana.post(f"/pedidos/{aprovado(banco, dono, livro, dias=15)}/emprestimo")
    assert resposta.status_code == 201, resposta.json()
    assert resposta.json()["emprestimo"]["prazo_dias"] == 15
    outro = novo_objeto(ana, "Iracema")
    resposta = registrar(ana, aprovado(banco, dono, outro, dias=4), prazo_dias=None)
    assert resposta.json()["emprestimo"]["prazo_dias"] == 4


def test_pedido_antigo_sem_dias_pede_o_prazo(dono, ana, livro, banco, comunidade):
    pedido = aprovado(banco, dono, livro)
    with na_comunidade(banco, comunidade["id"]) as cur:
        cur.execute("UPDATE pedido_emprestimo SET dias = NULL WHERE id = %s", (pedido,))
    assert erro(registrar(ana, pedido)) == "O prazo deve ser de pelo menos 1 dia"
    assert registrar(ana, pedido, prazo_dias=5).status_code == 201


def test_campo_desconhecido_e_dados_invalidos(dono, ana, livro, banco):
    pedido = aprovado(banco, dono, livro)
    assert erro(registrar(ana, pedido, objeto_id=livro)) == "Dados inválidos"


# --- 409 -----------------------------------------------------------------------------------------


def test_pedido_pendente_recusado_ou_cancelado_409(dono, ana, livro, criar_conta):
    pendente = pedido_de(dono, livro)
    assert erro(registrar(ana, pendente), 409) == SO_APROVADO
    assert ana.post(f"/pedidos/{pendente}/recusa").status_code == 200
    assert erro(registrar(ana, pendente), 409) == SO_APROVADO
    cancelado = pedido_de(dono, livro)
    assert dono.post(f"/pedidos/{cancelado}/cancelamento").status_code == 200
    assert erro(registrar(ana, cancelado), 409) == SO_APROVADO


def test_ja_virou_emprestimo_409(dono, ana, livro, banco, comunidade):
    pedido = aprovado(banco, dono, livro)
    assert registrar(ana, pedido).status_code == 201
    assert erro(registrar(ana, pedido), 409) == JA_VIROU
    assert total_emprestimos(banco, comunidade["id"]) == 1


def test_depois_de_cancelar_o_emprestimo_pode_registrar_de_novo(dono, ana, livro, banco, comunidade):
    pedido = aprovado(banco, dono, livro)
    primeiro = registrar(ana, pedido).json()["emprestimo"]["id"]
    assert ana.post(f"/emprestimos/{primeiro}/cancelamento").status_code == 200
    assert ana.get("/pedidos/recebidos").json()["itens"][0]["emprestimo"] is None
    assert dono.get("/pedidos/meus").json()["itens"][0]["emprestimo"] is None
    resposta = registrar(ana, pedido)
    assert resposta.status_code == 201, resposta.json()
    assert resposta.json()["contato_criado"] is False
    segundo = resposta.json()["emprestimo"]["id"]
    assert segundo != primeiro and str(emprestimo_do_pedido(banco, comunidade["id"], pedido)) == segundo


def test_quem_pediu_suspenso_409(dono, ana, livro, banco, comunidade):
    pedido = aprovado(banco, dono, livro)
    suspender(banco, "victor")
    assert erro(registrar(ana, pedido), 409) == SAIU
    assert contatos_ligados(banco, comunidade["id"], dono.conta_id) == []


def test_ordem_nao_aprovado_antes_de_quem_saiu(dono, ana, livro, banco):
    pendente = pedido_de(dono, livro)
    suspender(banco, "victor")
    assert erro(registrar(ana, pendente), 409) == SO_APROVADO


# --- 422 e nada gravado --------------------------------------------------------------------------


def test_objeto_emprestado_422_e_nada_gravado(dono, ana, livro, banco, comunidade):
    pedido = aprovado(banco, dono, livro)
    emprestar(ana, livro, novo_contato(ana, "Beto"), "2026-11-01", 10)
    resposta = registrar(ana, pedido)
    assert resposta.status_code == 422 and resposta.json()["erros"] == [INDISPONIVEL]
    assert contatos_ligados(banco, comunidade["id"], dono.conta_id) == []  # contato não ficou
    assert emprestimo_do_pedido(banco, comunidade["id"], pedido) is None
    assert total_emprestimos(banco, comunidade["id"]) == 1  # só o do Beto


@pytest.mark.parametrize(
    ("corpo", "mensagem"),
    [
        ({"prazo_dias": "0"}, "O prazo deve ser de pelo menos 1 dia"),
        ({"data_emprestimo": "2026-11-03"}, "A data do empréstimo não pode ser futura"),
        ({"observacao": "x" * 501}, "A observação deve ter até 500 caracteres"),
    ],
)
def test_validacao_do_emprestimo_422_e_nada_gravado(dono, ana, livro, banco, comunidade, corpo, mensagem):
    pedido = aprovado(banco, dono, livro)
    resposta = registrar(ana, pedido, **corpo)
    assert resposta.status_code == 422 and resposta.json()["erros"] == [mensagem]
    assert contatos_ligados(banco, comunidade["id"], dono.conta_id) == []
    assert emprestimo_do_pedido(banco, comunidade["id"], pedido) is None
    assert total_emprestimos(banco, comunidade["id"]) == 0


def test_contato_com_atraso_422(dono, ana, livro, hoje, banco):
    registrar(ana, aprovado(banco, dono, livro), data_emprestimo="2026-10-01", prazo_dias=5)  # atrasado em 02/11
    outro = novo_objeto(ana, "Iracema")
    resposta = registrar(ana, aprovado(banco, dono, outro))
    assert resposta.status_code == 422
    assert resposta.json()["erros"] == ["victor tem empréstimo atrasado e não pode receber novos empréstimos"]  # RN20


# --- 404 e permissões ----------------------------------------------------------------------------


def test_inexistente_ou_de_outra_conta_404(dono, ana, livro, criar_conta, banco):
    pedido = aprovado(banco, dono, livro)
    assert erro(registrar(ana, ZERO), 404) == "Pedido não encontrado"
    assert erro(registrar(dono, pedido), 404) == "Pedido não encontrado"  # quem pediu não registra
    criar_conta("caio@exemplo.com", "caio", SENHA)
    assert erro(registrar(entrar_api("caio", SENHA), pedido), 404) == "Pedido não encontrado"


def test_de_outra_comunidade_404(dono, ana, livro, criar_conta, comunidade_b, banco):
    pedido = aprovado(banco, dono, livro)
    criar_conta("bia@exemplo.com", "bia", SENHA, comunidade=comunidade_b)
    bia = entrar_api("bia", SENHA, comunidade_b["id"])
    assert erro(registrar(bia, pedido), 404) == "Pedido não encontrado"
    # RLS: com a variável de B, nem o pedido nem empréstimo algum de A aparece
    with na_comunidade(banco, comunidade_b["id"]) as cur:
        cur.execute("SELECT count(*) AS n FROM pedido_emprestimo")
        assert cur.fetchone()["n"] == 0


def test_administrador_com_conta(dono, ana, livro, criar_conta, banco):
    pedido = aprovado(banco, dono, livro)
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    admin = entrar_api("admin", "admin123")
    resposta = registrar(admin, pedido, sufixo=f"?conta={ana.conta_id}")
    assert resposta.status_code == 201, resposta.json()
    assert resposta.json()["emprestimo"]["conta_id"] == ana.conta_id


def test_membro_sem_permissao_de_cadastrar_emprestimos_403(dono, ana, livro, banco, comunidade):
    pedido = aprovado(banco, dono, livro)
    mudar_permissao(banco, comunidade["id"], "emprestimos", cadastrar=False)
    assert erro(registrar(ana, pedido), 403) == "Você não tem permissão para esta ação"


# --- leituras de pedido --------------------------------------------------------------------------


def test_leituras_trazem_o_emprestimo(dono, ana, livro, banco):
    pedido = pedido_de(dono, livro)
    assert dono.get("/pedidos/meus").json()["itens"][0]["emprestimo"] is None
    assert ana.get("/pedidos/recebidos").json()["itens"][0]["emprestimo"] is None
    # a aprovação já traz o empréstimo criado
    aprovacao = ana.post(f"/pedidos/{pedido}/aprovacao").json()
    emp = aprovacao["emprestimo"]["id"]
    assert aprovacao["situacao"] == "Aprovado" and aprovacao["emprestimo"] == {"id": emp}
    assert dono.get("/pedidos/meus").json()["itens"][0]["emprestimo"] == {"id": emp}
    assert ana.get("/pedidos/recebidos").json()["itens"][0]["emprestimo"] == {"id": emp}
    # o registrado por esta rota (pedido antigo) também aparece
    outro_objeto = novo_objeto(ana, "Iracema")
    antigo = aprovado(banco, dono, outro_objeto)
    registrado = registrar(ana, antigo).json()["emprestimo"]["id"]
    assert ana.get(f"/pedidos/recebidos?objeto={outro_objeto}").json()["itens"][0]["emprestimo"] == {"id": registrado}
    # recusa e cancelamento também trazem o campo
    outro = pedido_de(dono, livro)
    assert ana.post(f"/pedidos/{outro}/recusa").json()["emprestimo"] is None
    terceiro = pedido_de(dono, livro)
    assert dono.post(f"/pedidos/{terceiro}/cancelamento").json()["emprestimo"] is None
    criado = dono.post(f"/comunidade/objetos/{novo_objeto(ana, 'Memórias')}/pedidos", json={"dias": 3}).json()
    assert criado["emprestimo"] is None  # criação: o campo também vem


def test_aprovado_pela_aprovacao_com_emprestimo_cancelado_pode_registrar(dono, ana, livro, banco, comunidade):
    pedido = pedido_de(dono, livro, dias=5)
    assert erro(registrar(ana, pedido), 409) == SO_APROVADO  # pendente
    primeiro = ana.post(f"/pedidos/{pedido}/aprovacao").json()["emprestimo"]["id"]
    assert erro(registrar(ana, pedido), 409) == JA_VIROU  # a aprovação já criou
    assert ana.post(f"/emprestimos/{primeiro}/cancelamento").status_code == 200
    resposta = registrar(ana, pedido)
    assert resposta.status_code == 201, resposta.json()
    assert resposta.json()["contato_criado"] is False and resposta.json()["emprestimo"]["prazo_dias"] == 5
    assert str(emprestimo_do_pedido(banco, comunidade["id"], pedido)) == resposta.json()["emprestimo"]["id"]
