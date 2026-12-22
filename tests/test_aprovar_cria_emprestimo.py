"""Aprovar o pedido já registra o empréstimo (POST /pedidos/{id}/aprovacao) — FORA DA ESPEC
(revisão de 22/12, pedido do dono; desenho em
../frontend/docs/superpowers/specs/2026-12-22-facilidade-de-uso-design.md, seção "Revisão")."""

import pytest

from conftest import entrar_api, na_comunidade
from test_acervo import emprestar, erro, mudar_permissao, novo_contato, novo_objeto
from test_isolamento_rotas import comunidade_b  # noqa: F401  (fixture)
from test_pedido_vira_emprestimo import contatos_ligados, pedido_de, total_emprestimos
from test_pedidos import suspender

SENHA = "senha-forte-10"
ZERO = "00000000-0000-0000-0000-000000000000"
RESPONDIDO = "Este pedido já foi respondido"
SAIU = "Quem pediu não participa mais da comunidade"
INDISPONIVEL = "Este objeto não está disponível para empréstimo"
SEM_PERMISSAO = "Você não tem permissão para esta ação"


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


def aprovar(api, pedido, sufixo="", **corpo):
    if corpo:
        return api.post(f"/pedidos/{pedido}/aprovacao{sufixo}", json=corpo)
    return api.post(f"/pedidos/{pedido}/aprovacao{sufixo}")


def estado_do_pedido(banco, comunidade_id, pedido):
    with na_comunidade(banco, comunidade_id) as cur:
        cur.execute(
            "SELECT situacao::text AS situacao, respondido_em, emprestimo_id FROM pedido_emprestimo WHERE id = %s",
            (pedido,),
        )
        return cur.fetchone()


def continua_pendente(banco, comunidade_id, pedido):
    return estado_do_pedido(banco, comunidade_id, pedido) == {
        "situacao": "Pendente", "respondido_em": None, "emprestimo_id": None,
    }


# --- caminho feliz -------------------------------------------------------------------------------


def test_aprovar_cria_o_emprestimo_com_o_prazo_do_pedido(dono, ana, livro, banco, comunidade):
    with banco, banco.cursor() as cur:
        cur.execute("UPDATE conta SET nome_completo = 'Victor Dantas Silva' WHERE id = %s", (dono.conta_id,))
    pedido = pedido_de(dono, livro, dias=10)
    resposta = aprovar(ana, pedido)
    assert resposta.status_code == 200, resposta.json()
    corpo = resposta.json()
    assert corpo["id"] == pedido and corpo["situacao"] == "Aprovado" and corpo["respondido_em"]
    assert corpo["dias"] == 10 and corpo["objeto"] == {"id": livro, "nome": "Dom Casmurro"}
    assert corpo["contato_criado"] is True
    emprestimo_id = corpo["emprestimo"]["id"]
    emp = ana.get(f"/emprestimos/{emprestimo_id}").json()
    # data padrão hoje (RN15), prazo = dias do pedido
    assert emp["data_emprestimo"] == "2026-11-02" and emp["prazo_dias"] == 10 and emp["data_limite"] == "2026-11-12"
    assert emp["objeto"]["id"] == livro and emp["contato"]["nome"] == "Victor"
    ligados = contatos_ligados(banco, comunidade["id"], dono.conta_id)
    assert len(ligados) == 1 and ligados[0]["telefone"] is None and ligados[0]["email"] is None  # D82
    assert str(estado_do_pedido(banco, comunidade["id"], pedido)["emprestimo_id"]) == emprestimo_id
    assert ana.get(f"/objetos/{livro}").json()["status"] == "Emprestado"
    # quem pediu passa a ver em "Peguei emprestado"
    assert [i["id"] for i in dono.get("/peguei-emprestado").json()["em_aberto"]["itens"]] == [emprestimo_id]


def test_corpo_sobrescreve_prazo_data_e_observacao(dono, ana, livro):
    pedido = pedido_de(dono, livro, dias=7)
    resposta = aprovar(ana, pedido, prazo_dias="3", data_emprestimo="2026-11-01", observacao="  capa rasgada  ")
    assert resposta.status_code == 200, resposta.json()
    emp = ana.get(f"/emprestimos/{resposta.json()['emprestimo']['id']}").json()
    assert emp["prazo_dias"] == 3 and emp["data_emprestimo"] == "2026-11-01" and emp["observacao"] == "capa rasgada"
    assert emp["data_limite"] == "2026-11-04"


def test_prazo_nulo_assume_os_dias_do_pedido(dono, ana, livro):
    resposta = aprovar(ana, pedido_de(dono, livro, dias=4), prazo_dias=None)
    assert resposta.status_code == 200, resposta.json()
    assert ana.get(f"/emprestimos/{resposta.json()['emprestimo']['id']}").json()["prazo_dias"] == 4


def test_reaproveita_o_contato_ja_ligado(dono, ana, livro, banco, comunidade):
    primeiro = aprovar(ana, pedido_de(dono, livro)).json()
    assert primeiro["contato_criado"] is True
    segundo = aprovar(ana, pedido_de(dono, novo_objeto(ana, "Iracema")))
    assert segundo.status_code == 200, segundo.json()
    assert segundo.json()["contato_criado"] is False
    ids = {ana.get(f"/emprestimos/{r['emprestimo']['id']}").json()["contato"]["id"] for r in (primeiro, segundo.json())}
    assert len(ids) == 1 and len(contatos_ligados(banco, comunidade["id"], dono.conta_id)) == 1


def test_reaproveita_contato_ligado_por_convite(dono, ana, livro, banco, comunidade):
    contato = novo_contato(ana, "Victor do 302")
    codigo = ana.post(f"/contatos/{contato}/convite").json()["codigo"]
    assert dono.post("/peguei-emprestado/ligacoes", json={"codigo": codigo}).status_code == 200
    resposta = aprovar(ana, pedido_de(dono, livro))
    assert resposta.status_code == 200, resposta.json()
    assert resposta.json()["contato_criado"] is False
    assert ana.get(f"/emprestimos/{resposta.json()['emprestimo']['id']}").json()["contato"]["id"] == contato


def test_outros_pendentes_do_objeto_continuam_e_nao_podem_ser_aprovados(dono, ana, livro, criar_conta, banco, comunidade):
    criar_conta("caio@exemplo.com", "caio", SENHA)
    caio = entrar_api("caio", SENHA)
    pedido = pedido_de(dono, livro)
    outro = pedido_de(caio, livro)
    assert aprovar(ana, pedido).status_code == 200
    assert [i["id"] for i in ana.get("/pedidos/recebidos?situacao=Pendente").json()["itens"]] == [outro]
    resposta = aprovar(ana, outro)
    assert resposta.status_code == 422 and resposta.json()["erros"] == [INDISPONIVEL]
    assert continua_pendente(banco, comunidade["id"], outro)
    assert contatos_ligados(banco, comunidade["id"], caio.get("/auth/eu").json()["id"]) == []


# --- 422: o pedido continua Pendente e nada é gravado ------------------------------------------


def test_objeto_emprestado_422_pedido_pendente(dono, ana, livro, banco, comunidade):
    pedido = pedido_de(dono, livro)
    emprestar(ana, livro, novo_contato(ana, "Beto"), "2026-11-01", 10)
    resposta = aprovar(ana, pedido)
    assert resposta.status_code == 422 and resposta.json()["erros"] == [INDISPONIVEL]
    assert continua_pendente(banco, comunidade["id"], pedido)
    assert contatos_ligados(banco, comunidade["id"], dono.conta_id) == []  # contato não ficou
    assert total_emprestimos(banco, comunidade["id"]) == 1  # só o do Beto


def test_objeto_extraviado_422(dono, ana, livro, banco, comunidade):
    pedido = pedido_de(dono, livro)
    emp = emprestar(ana, livro, novo_contato(ana, "Beto"), "2026-10-01", 5)
    assert ana.post(f"/emprestimos/{emp}/nao-devolucao", json={"motivo": "Sumiu"}).status_code == 200
    resposta = aprovar(ana, pedido)
    assert resposta.status_code == 422 and resposta.json()["erros"] == [INDISPONIVEL]
    assert continua_pendente(banco, comunidade["id"], pedido)


@pytest.mark.parametrize(
    ("corpo", "mensagem"),
    [
        ({"prazo_dias": "0"}, "O prazo deve ser de pelo menos 1 dia"),
        ({"data_emprestimo": "2026-11-03"}, "A data do empréstimo não pode ser futura"),
        ({"observacao": "x" * 501}, "A observação deve ter até 500 caracteres"),
    ],
)
def test_validacao_do_emprestimo_422(dono, ana, livro, banco, comunidade, corpo, mensagem):
    pedido = pedido_de(dono, livro)
    resposta = aprovar(ana, pedido, **corpo)
    assert resposta.status_code == 422 and resposta.json()["erros"] == [mensagem]
    assert continua_pendente(banco, comunidade["id"], pedido)
    assert contatos_ligados(banco, comunidade["id"], dono.conta_id) == []
    assert total_emprestimos(banco, comunidade["id"]) == 0


def test_contato_com_atraso_422_rn20(dono, ana, livro, banco, comunidade):
    atrasado = aprovar(ana, pedido_de(dono, livro), data_emprestimo="2026-10-01", prazo_dias=5)  # atrasado em 02/11
    assert atrasado.status_code == 200, atrasado.json()
    pedido = pedido_de(dono, novo_objeto(ana, "Iracema"))
    resposta = aprovar(ana, pedido)
    assert resposta.status_code == 422
    assert resposta.json()["erros"] == ["victor tem empréstimo atrasado e não pode receber novos empréstimos"]
    assert continua_pendente(banco, comunidade["id"], pedido)
    assert total_emprestimos(banco, comunidade["id"]) == 1


def test_pedido_antigo_sem_dias_pede_o_prazo(dono, ana, livro, banco, comunidade):
    pedido = pedido_de(dono, livro)
    with na_comunidade(banco, comunidade["id"]) as cur:
        cur.execute("UPDATE pedido_emprestimo SET dias = NULL WHERE id = %s", (pedido,))
    assert erro(aprovar(ana, pedido)) == "O prazo deve ser de pelo menos 1 dia"
    assert continua_pendente(banco, comunidade["id"], pedido)
    resposta = aprovar(ana, pedido, prazo_dias=5)
    assert resposta.status_code == 200, resposta.json()
    assert ana.get(f"/emprestimos/{resposta.json()['emprestimo']['id']}").json()["prazo_dias"] == 5


def test_campo_desconhecido_e_dados_invalidos(dono, ana, livro, banco, comunidade):
    pedido = pedido_de(dono, livro)
    assert erro(aprovar(ana, pedido, objeto_id=livro)) == "Dados inválidos"
    assert continua_pendente(banco, comunidade["id"], pedido)


# --- 409 e a ordem das recusas -------------------------------------------------------------------


def test_ja_respondido_409(dono, ana, livro, banco, comunidade):
    pedido = pedido_de(dono, livro)
    assert aprovar(ana, pedido).status_code == 200
    assert erro(aprovar(ana, pedido), 409) == RESPONDIDO
    assert erro(ana.post(f"/pedidos/{pedido}/recusa"), 409) == RESPONDIDO
    assert total_emprestimos(banco, comunidade["id"]) == 1
    recusado = pedido_de(dono, novo_objeto(ana, "Iracema"))
    assert ana.post(f"/pedidos/{recusado}/recusa").status_code == 200
    assert erro(aprovar(ana, recusado), 409) == RESPONDIDO


def test_ordem_respondido_antes_do_422(dono, ana, livro):
    """Pedido recusado de objeto emprestado: o 409 vem antes do 422 do empréstimo."""
    pedido = pedido_de(dono, livro)
    assert ana.post(f"/pedidos/{pedido}/recusa").status_code == 200
    emprestar(ana, livro, novo_contato(ana, "Beto"), "2026-11-01", 10)
    assert erro(aprovar(ana, pedido, prazo_dias="0"), 409) == RESPONDIDO


def test_quem_pediu_suspenso_409_antes_do_422(dono, ana, livro, banco, comunidade):
    pedido = pedido_de(dono, livro)
    emprestar(ana, livro, novo_contato(ana, "Beto"), "2026-11-01", 10)
    suspender(banco, "victor")
    assert erro(aprovar(ana, pedido), 409) == SAIU
    assert continua_pendente(banco, comunidade["id"], pedido)
    assert contatos_ligados(banco, comunidade["id"], dono.conta_id) == []


def test_404_antes_do_409(dono, ana, livro, criar_conta):
    pedido = pedido_de(dono, livro)
    assert ana.post(f"/pedidos/{pedido}/recusa").status_code == 200
    criar_conta("caio@exemplo.com", "caio", SENHA)
    caio = entrar_api("caio", SENHA)
    assert erro(aprovar(caio, pedido), 404) == "Pedido não encontrado"
    assert erro(aprovar(ana, ZERO), 404) == "Pedido não encontrado"
    assert erro(aprovar(dono, pedido), 404) == "Pedido não encontrado"  # quem pediu não aprova


# --- permissões, administrador e isolamento ------------------------------------------------------


def test_sem_permissao_de_cadastrar_emprestimos_403(dono, ana, livro, banco, comunidade):
    pedido = pedido_de(dono, livro)
    mudar_permissao(banco, comunidade["id"], "emprestimos", cadastrar=False)
    assert erro(aprovar(ana, pedido), 403) == SEM_PERMISSAO
    assert continua_pendente(banco, comunidade["id"], pedido)
    assert ana.post(f"/pedidos/{pedido}/recusa").status_code == 200  # recusar não depende de empréstimos


def test_sem_permissao_de_editar_objetos_403(dono, ana, livro, banco, comunidade):
    pedido = pedido_de(dono, livro)
    mudar_permissao(banco, comunidade["id"], "objetos", editar=False)
    assert erro(aprovar(ana, pedido), 403) == SEM_PERMISSAO
    assert continua_pendente(banco, comunidade["id"], pedido)


def test_administrador_com_conta(dono, ana, livro, criar_conta, banco, comunidade):
    pedido = pedido_de(dono, livro)
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    admin = entrar_api("admin", "admin123")
    assert erro(aprovar(admin, pedido, sufixo=f"?conta={dono.conta_id}"), 404) == "Pedido não encontrado"  # conta errada
    resposta = aprovar(admin, pedido, sufixo=f"?conta={ana.conta_id}")
    assert resposta.status_code == 200, resposta.json()
    emp = ana.get(f"/emprestimos/{resposta.json()['emprestimo']['id']}").json()
    assert emp["conta_id"] == ana.conta_id and emp["objeto"]["id"] == livro


def test_isolamento_entre_comunidades(dono, ana, livro, criar_conta, comunidade_b, banco, comunidade):  # noqa: F811
    pedido = pedido_de(dono, livro)
    criar_conta("bia@exemplo.com", "bia", SENHA, comunidade=comunidade_b)
    bia = entrar_api("bia", SENHA, comunidade_b["id"])
    assert erro(aprovar(bia, pedido), 404) == "Pedido não encontrado"
    assert erro(aprovar(bia, pedido, prazo_dias="0"), 404) == "Pedido não encontrado"  # 404 antes do 422
    assert continua_pendente(banco, comunidade["id"], pedido)
    # RLS: com a variável de B, nem o pedido nem empréstimo algum de A aparece
    assert total_emprestimos(banco, comunidade_b["id"]) == 0
    with na_comunidade(banco, comunidade_b["id"]) as cur:
        cur.execute("SELECT count(*) AS n FROM pedido_emprestimo")
        assert cur.fetchone()["n"] == 0
