"""Aceite: HU17 — cancelar empréstimo. Hoje = 02/11/2026 (fixture `dono`)."""

import pytest

from test_acervo import emprestar, erro, mudar_permissao, novo_contato, novo_objeto
from test_peguei_emprestado import ligar, URL as URL_PEGUEI


@pytest.fixture
def base(dono):
    return {
        "dom": novo_objeto(dono, "Dom Casmurro"),
        "abbey": novo_objeto(dono, "Abbey Road", categoria="CD"),
        "ana": novo_contato(dono, "Ana Souza"),
        "bruno": novo_contato(dono, "Bruno Lima"),
    }


def cancelar(dono, emprestimo):
    return dono.post(f"/emprestimos/{emprestimo}/cancelamento")


def test_resposta_do_cancelamento(dono, base):
    e = emprestar(dono, base["dom"], base["ana"], "2026-11-02", 15)
    antes = dono.get(f"/emprestimos/{e}").json()
    assert antes["cancelado_em"] is None and antes["acoes"]["cancelar"] is True
    resposta = cancelar(dono, e)
    assert resposta.status_code == 200
    item = resposta.json()
    assert (item["situacao"], item["situacao_filtro"], item["texto_prazo"]) == ("Cancelado", "Cancelado", None)
    assert item["cancelado_em"] is not None
    assert item["texto_lista"].startswith("17/11/2026 — cancelado em ")
    assert item["acoes"] == {
        "renovar": False, "registrar_devolucao": False, "registrar_nao_devolucao": False,
        "editar_observacao": False, "confirmar_devolucao": False, "recusar_aviso": False, "cancelar": False,
    }
    assert item["aviso_devolucao"] is None and "confirmacao_exclusao" not in item
    assert item["confirmacao_cancelamento"].startswith("Cancelar o empréstimo de Dom Casmurro para Ana Souza?")
    assert dono.get(f"/emprestimos/{e}").json()["situacao"] == "Cancelado"


def test_cancelar_aberto_deixa_disponivel_e_libera_novo_emprestimo(dono, base):
    e = emprestar(dono, base["dom"], base["ana"], "2026-11-02", 15)
    assert dono.get(f"/objetos/{base['dom']}").json()["status"] == "Emprestado"
    cancelar(dono, e)
    objeto = dono.get(f"/objetos/{base['dom']}").json()
    assert (objeto["status"], objeto["emprestimo_aberto_id"]) == ("Disponível", None)
    assert [o["nome"] for o in dono.get("/emprestimos/opcoes").json()["objetos"]] == ["Abbey Road", "Dom Casmurro"]
    assert dono.post("/emprestimos", json={"objeto_id": base["dom"], "contato_id": base["bruno"], "prazo_dias": 5}).status_code == 201
    assert erro(dono.delete(f"/objetos/{base['dom']}"), 409)  # o novo empréstimo está em aberto


def test_cancelar_o_nao_devolvido_tira_o_extraviado(dono, base):
    e = emprestar(dono, base["dom"], base["ana"], "2026-11-02", 15)
    dono.post(f"/emprestimos/{e}/nao-devolucao", json={"motivo": "Ana perdeu o livro"})
    assert dono.get(f"/objetos/{base['dom']}").json()["status"] == "Extraviado"
    assert cancelar(dono, e).status_code == 200
    assert dono.get(f"/objetos/{base['dom']}").json()["status"] == "Disponível"


def test_cancelado_nao_impede_excluir_objeto_nem_contato(dono, base):
    e = emprestar(dono, base["dom"], base["ana"], "2026-11-02", 15)
    cancelar(dono, e)
    assert dono.delete(f"/contatos/{base['ana']}").status_code == 204
    assert dono.delete(f"/objetos/{base['dom']}").status_code == 204


def test_cancelado_some_do_painel_e_do_bloqueio_do_contato(dono, base, hoje):
    e = emprestar(dono, base["dom"], base["bruno"], "2026-11-02", 5)  # limite sábado 07/11 → vence em 09/11
    hoje("2026-11-12")
    assert len(dono.get("/painel").json()["atrasados"]["itens"]) == 1
    assert erro(dono.post("/emprestimos", json={"objeto_id": base["abbey"], "contato_id": base["bruno"], "prazo_dias": 5}))
    cancelar(dono, e)
    painel = dono.get("/painel").json()
    assert painel["atrasados"]["itens"] == [] and painel["vencem_em_breve"]["itens"] == []
    contatos = {c["nome"]: c for c in dono.get("/emprestimos/opcoes").json()["contatos"]}
    assert contatos["Bruno Lima"]["bloqueado"] is False  # RN20
    assert dono.post("/emprestimos", json={"objeto_id": base["abbey"], "contato_id": base["bruno"], "prazo_dias": 5}).status_code == 201
    resumo = {c["nome"]: c for c in dono.get("/contatos").json()["itens"]}["Bruno Lima"]
    assert (resumo["emprestimos_em_aberto"], resumo["emprestimos_encerrados"]) == (1, 0)


def test_cancelado_some_do_peguei_emprestado(dono, base, criar_conta):
    from conftest import entrar_api

    e = emprestar(dono, base["dom"], base["ana"], "2026-11-02", 15)
    criar_conta("ana@exemplo.com", "ana", "senha-forte-10")
    ana = entrar_api("ana", "senha-forte-10")
    ligar(dono, base["ana"], ana)  # a Ana usa o sistema: contato ligado à conta dela
    assert len(ana.get(URL_PEGUEI).json()["em_aberto"]["itens"]) == 1
    cancelar(dono, e)
    corpo = ana.get(URL_PEGUEI).json()
    assert corpo["em_aberto"]["itens"] == [] and corpo["historico"]["itens"] == []
    assert ana.get(f"{URL_PEGUEI}/{e}").status_code == 404
    assert ana.get(f"{URL_PEGUEI}/{e}/foto").status_code == 404
    assert ana.post(f"{URL_PEGUEI}/{e}/devolucao", files={"foto": ("f.png", b"x", "image/png")}).status_code == 404


def test_historico_do_objeto_traz_o_cancelado(dono, base):
    e1 = emprestar(dono, base["dom"], base["ana"], "2026-10-01", 5)
    dono.post(f"/emprestimos/{e1}/devolucao", json={"data_devolucao": "2026-10-04", "estado_conservacao_retorno": "Bom"})
    e2 = emprestar(dono, base["dom"], base["bruno"], "2026-11-02", 5)
    cancelar(dono, e2)
    itens = dono.get(f"/objetos/{base['dom']}/historico").json()["itens"]
    assert [i["situacao"] for i in itens] == ["Cancelado", "Devolvido"]
    cancelado, devolvido = itens
    assert cancelado["cancelado_em"] is not None and devolvido["cancelado_em"] is None
    assert (cancelado["aberto"], cancelado["houve_atraso"], cancelado["tempo_emprestado"]) == (False, "Não", 0)


def test_filtro_da_lista(dono, base):
    cancelado = emprestar(dono, base["dom"], base["ana"], "2026-11-02", 15)
    vigente = emprestar(dono, base["abbey"], base["ana"], "2026-11-02", 15)
    cancelar(dono, cancelado)
    padrao = dono.get("/emprestimos").json()
    assert padrao["filtros"] == ["Vigente", "Atrasado", "Encerrado"]
    assert [i["id"] for i in padrao["itens"]] == [vigente]
    so_cancelado = dono.get("/emprestimos?situacao=Cancelado").json()
    assert [i["id"] for i in so_cancelado["itens"]] == [cancelado]
    todos = dono.get("/emprestimos?situacao=Vigente&situacao=Cancelado").json()
    assert {i["id"] for i in todos["itens"]} == {cancelado, vigente}
    assert erro(dono.get("/emprestimos?situacao=Perdido")) == (
        "Situação inválida: use Vigente, Atrasado, Encerrado ou Cancelado")


def test_cancelar_duas_vezes_409(dono, base):
    e = emprestar(dono, base["dom"], base["ana"], "2026-11-02", 15)
    cancelar(dono, e)
    assert erro(cancelar(dono, e), 409) == "Este empréstimo já foi cancelado"


def test_cancelar_encerrado_vale(dono, base):
    e = emprestar(dono, base["dom"], base["ana"], "2026-11-02", 15)
    dono.post(f"/emprestimos/{e}/devolucao", json={"estado_conservacao_retorno": "Bom"})
    assert cancelar(dono, e).json()["situacao"] == "Cancelado"


def test_emprestimo_inexistente_404(dono):
    assert erro(cancelar(dono, "00000000-0000-0000-0000-000000000000"), 404) == "Empréstimo não encontrado"


def test_outra_conta_404(dono, base, criar_conta):
    from conftest import entrar_api

    e = emprestar(dono, base["dom"], base["ana"], "2026-11-02", 15)
    criar_conta("outra@exemplo.com", "outra", "senha-forte-10")
    outra = entrar_api("outra", "senha-forte-10")
    assert erro(cancelar(outra, e), 404) == "Empréstimo não encontrado"
    assert dono.get(f"/emprestimos/{e}").json()["situacao"] == "Ativo"


def test_acoes_em_cancelado_sao_recusadas(dono, base):
    e = emprestar(dono, base["dom"], base["ana"], "2026-11-02", 15)
    cancelar(dono, e)
    assert erro(dono.post(f"/emprestimos/{e}/renovacoes", json={"dias_adicionais": 5})) == "Só um empréstimo ativo pode ser renovado"
    assert erro(dono.post(f"/emprestimos/{e}/devolucao", json={"estado_conservacao_retorno": "Bom"}), 409) == (
        "Só um empréstimo em aberto pode ter devolução registrada")
    assert erro(dono.post(f"/emprestimos/{e}/nao-devolucao", json={"motivo": "Sumiu na mudança"}), 409) == (
        "Só um empréstimo em aberto pode ser registrado como não devolvido")
    assert erro(dono.patch(f"/emprestimos/{e}", json={"observacao": "Nova"}), 409) == (
        "Só é possível editar a observação de um empréstimo em aberto")
    assert erro(dono.delete(f"/emprestimos/{e}/aviso-devolucao"), 409) == (
        "Só um empréstimo em aberto pode ter devolução registrada")
    assert dono.delete(f"/emprestimos/{e}").status_code == 405


def test_sem_permissao_excluir_403(dono, base, banco):
    e = emprestar(dono, base["dom"], base["ana"], "2026-11-02", 15)
    mudar_permissao(banco, dono.comunidade_id, "emprestimos", excluir=False)  # papel Membro
    assert erro(cancelar(dono, e), 403) == "Você não tem permissão para esta ação"
    assert dono.get(f"/emprestimos/{e}").json()["situacao"] == "Ativo"


def test_rn16_ignora_devolucao_de_cancelado(dono, base, hoje):
    hoje("2026-09-20")
    e1 = emprestar(dono, base["dom"], base["bruno"], "2026-09-01", 7)
    dono.post(f"/emprestimos/{e1}/devolucao", json={"data_devolucao": "2026-09-10", "estado_conservacao_retorno": "Bom"})
    e2 = emprestar(dono, base["dom"], base["ana"], "2026-09-15", 3)
    dono.post(f"/emprestimos/{e2}/devolucao", json={"data_devolucao": "2026-09-20", "estado_conservacao_retorno": "Bom"})
    cancelar(dono, e2)
    corpo = {"objeto_id": base["dom"], "contato_id": base["ana"], "prazo_dias": 5}
    assert erro(dono.post("/emprestimos", json={**corpo, "data_emprestimo": "2026-09-05"})) == (
        "Este objeto só voltou em 10/09/2026. A data do empréstimo não pode ser anterior")
    assert dono.post("/emprestimos", json={**corpo, "data_emprestimo": "2026-09-12"}).status_code == 201
