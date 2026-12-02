"""Aceite: HU08–HU13, HU15 e HU17 (empréstimos, renovação, devolução, painel e cancelamento)."""

import pytest

from conftest import na_comunidade
from test_acervo import emprestar, erro, novo_contato, novo_objeto


@pytest.fixture
def base(dono):
    """Dom Casmurro, Abbey Road e FIFA 23; contatos Ana Souza e Bruno Lima. Hoje = 02/11/2026."""
    return {
        "dom": novo_objeto(dono, "Dom Casmurro"),
        "abbey": novo_objeto(dono, "Abbey Road", categoria="CD", estado="Ótimo"),
        "fifa": novo_objeto(dono, "FIFA 23", categoria="Video game"),
        "ana": novo_contato(dono, "Ana Souza"),
        "bruno": novo_contato(dono, "Bruno Lima"),
    }


def novo(dono, objeto, contato, data=None, prazo=15, **extra):
    corpo = {"objeto_id": objeto, "contato_id": contato, "prazo_dias": prazo, **extra}
    if data:
        corpo["data_emprestimo"] = data
    return dono.post("/emprestimos", json=corpo)


# --- HU08 — Registrar empréstimo ---------------------------------------------------------------


def test_registrar_emprestimo(dono, base):
    previa = dono.get("/emprestimos/previa?prazo_dias=15").json()
    assert previa["texto"] == "Data limite: 17/11/2026 — faltam 15 dias"  # RN23
    resposta = novo(dono, base["dom"], base["ana"])  # data vazia = hoje (RN15)
    assert resposta.status_code == 201
    corpo = resposta.json()
    assert (corpo["data_emprestimo"], corpo["data_limite"], corpo["estado_saida"]) == ("2026-11-02", "2026-11-17", "Ótimo")
    assert dono.get(f"/objetos/{base['dom']}").json()["status"] == "Emprestado"


@pytest.mark.parametrize("prazo", [0, -3, 1.5, "abc", None])
def test_prazo_invalido(dono, base, prazo):
    assert erro(novo(dono, base["dom"], base["ana"], prazo=prazo)) == "O prazo deve ser de pelo menos 1 dia"


def test_prazo_longo_aceito(dono, base):
    assert novo(dono, base["dom"], base["ana"], prazo=400).status_code == 201  # seção 9


def test_objeto_indisponivel_fora_da_lista_e_recusado(dono, base):
    novo(dono, base["dom"], base["ana"])
    e = novo(dono, base["fifa"], base["bruno"], prazo=5).json()["id"]
    dono.post(f"/emprestimos/{e}/nao-devolucao", json={"motivo": "Bruno perdeu o jogo na mudança"})
    opcoes = dono.get("/emprestimos/opcoes").json()
    assert [o["nome"] for o in opcoes["objetos"]] == ["Abbey Road"]
    assert erro(novo(dono, base["dom"], base["bruno"])) == "Este objeto não está disponível para empréstimo"
    assert erro(novo(dono, base["fifa"], base["ana"])) == "Este objeto não está disponível para empréstimo"


def test_contato_com_atraso_bloqueado(dono, base, hoje):
    novo(dono, base["fifa"], base["bruno"], prazo=5)  # data limite 07/11
    hoje("2026-11-12")
    contato = next(c for c in dono.get("/emprestimos/opcoes").json()["contatos"] if c["nome"] == "Bruno Lima")
    mensagem = "Bruno Lima tem empréstimo atrasado e não pode receber novos empréstimos"
    assert contato["mensagem"] == mensagem
    assert erro(novo(dono, base["dom"], base["bruno"])) == mensagem  # RN20


def test_contato_em_tolerancia_pode_receber(dono, base, hoje):
    hoje("2026-10-30")
    novo(dono, base["fifa"], base["bruno"], prazo=7)  # data limite sexta 06/11; sem atraso até 09/11
    hoje("2026-11-07")
    assert novo(dono, base["dom"], base["bruno"]).status_code == 201  # seção 9


def test_observacao(dono, base):
    corpo = novo(dono, base["dom"], base["ana"], observacao="Vou precisar de volta no dia 10 para uma viagem").json()
    assert corpo["observacao"] == "Vou precisar de volta no dia 10 para uma viagem"
    alterado = dono.patch(f"/emprestimos/{corpo['id']}", json={"observacao": "Outra anotação"}).json()
    assert alterado["observacao"] == "Outra anotação"  # RN21


def test_data_futura(dono, base):
    assert erro(novo(dono, base["dom"], base["ana"], data="2026-11-03")) == "A data do empréstimo não pode ser futura"


def test_hoje_e_de_brasilia(dono, base, hoje):
    hoje("2026-11-02", "23:30")  # 02:30 de 03/11 em UTC: em Brasília ainda é 02/11 (RN22)
    assert erro(novo(dono, base["dom"], base["ana"], data="2026-11-03")) == "A data do empréstimo não pode ser futura"


def test_retroativo_ja_atrasado(dono, base, hoje):
    hoje("2026-11-23")
    corpo = novo(dono, base["dom"], base["ana"], data="2026-10-26", prazo=15).json()  # limite 10/11 (terça)
    assert (corpo["situacao"], corpo["texto_prazo"]) == ("Atrasado", "Atrasado há 13 dias")


def test_retroativo_antes_da_ultima_devolucao(dono, base, hoje):
    hoje("2026-09-10")
    e = novo(dono, base["dom"], base["bruno"], data="2026-09-01", prazo=7).json()["id"]
    dono.post(f"/emprestimos/{e}/devolucao", json={"data_devolucao": "2026-09-10", "estado_conservacao_retorno": "Bom"})
    hoje("2026-11-02")
    resposta = novo(dono, base["dom"], base["ana"], data="2026-09-05")
    assert erro(resposta) == "Este objeto só voltou em 10/09/2026. A data do empréstimo não pode ser anterior"  # RN16
    assert novo(dono, base["dom"], base["ana"], data="2026-09-10").status_code == 201  # mesmo dia: permitido


# --- HU09 — Renovar ----------------------------------------------------------------------------


def test_renovar(dono, base):
    e = novo(dono, base["dom"], base["ana"]).json()["id"]
    corpo = dono.post(f"/emprestimos/{e}/renovacoes", json={"dias_adicionais": 10}).json()
    assert corpo["data_limite"] == "2026-11-27"
    renovacoes = dono.get(f"/emprestimos/{e}").json()["renovacoes"]
    assert renovacoes == [
        {"data_renovacao": "2026-11-02", "dias_adicionais": 10, "data_limite_anterior": "2026-11-17", "data_limite_nova": "2026-11-27"}
    ]  # RN31


def test_renovar_com_zero_dias(dono, base):
    e = novo(dono, base["dom"], base["ana"]).json()["id"]
    assert erro(dono.post(f"/emprestimos/{e}/renovacoes", json={"dias_adicionais": 0})) == "Informe pelo menos 1 dia"
    assert dono.get(f"/emprestimos/{e}").json()["data_limite"] == "2026-11-17"


def test_atrasado_nao_renova_mas_outro_do_contato_sim(dono, base, hoje):
    atrasado = novo(dono, base["fifa"], base["bruno"], prazo=5).json()["id"]  # limite 07/11
    hoje("2026-11-07")
    ativo = novo(dono, base["abbey"], base["bruno"], data="2026-11-07", prazo=10).json()["id"]  # limite 17/11
    hoje("2026-11-12")
    detalhe = dono.get(f"/emprestimos/{atrasado}").json()
    assert detalhe["acoes"]["renovar"] is False
    assert detalhe["aviso_renovacao"] == "Empréstimos atrasados não podem ser renovados"
    resposta = dono.post(f"/emprestimos/{atrasado}/renovacoes", json={"dias_adicionais": 5})
    assert erro(resposta) == "Empréstimos atrasados não podem ser renovados"  # RN29
    assert dono.post(f"/emprestimos/{ativo}/renovacoes", json={"dias_adicionais": 10}).json()["data_limite"] == "2026-11-27"


def test_encerrado_nao_renova(dono, base):
    e = novo(dono, base["abbey"], base["ana"]).json()["id"]
    dono.post(f"/emprestimos/{e}/devolucao", json={"estado_conservacao_retorno": "Bom"})
    assert dono.get(f"/emprestimos/{e}").json()["acoes"]["renovar"] is False
    assert erro(dono.post(f"/emprestimos/{e}/renovacoes", json={"dias_adicionais": 5})) == "Só um empréstimo ativo pode ser renovado"


# --- HU10 — Devolução --------------------------------------------------------------------------


def test_devolucao_no_prazo(dono, base, hoje):
    e = novo(dono, base["dom"], base["ana"]).json()["id"]  # limite 17/11, saída "Ótimo"
    hoje("2026-11-15")
    corpo = dono.post(f"/emprestimos/{e}/devolucao", json={"data_devolucao": "2026-11-15", "estado_conservacao_retorno": "Bom"}).json()
    assert (corpo["situacao"], corpo["dias_atraso_devolucao"]) == ("Devolvido", 0)
    objeto = dono.get(f"/objetos/{base['dom']}").json()
    assert (objeto["status"], objeto["estado_conservacao"]) == ("Disponível", "Bom")  # RN35


def test_devolucao_com_atraso(dono, base, hoje):
    e = novo(dono, base["dom"], base["ana"]).json()["id"]  # limite terça 17/11
    hoje("2026-11-20")
    corpo = dono.post(f"/emprestimos/{e}/devolucao", json={"data_devolucao": "2026-11-20", "estado_conservacao_retorno": "Bom"}).json()
    assert corpo["dias_atraso_devolucao"] == 3
    assert corpo["texto_lista"] == "17/11/2026 — devolvido em 20/11/2026, com atraso de 3 dias"


def test_devolucao_na_tolerancia_sem_atraso(dono, base, hoje):
    hoje("2026-10-30")
    e = novo(dono, base["dom"], base["ana"], prazo=7).json()["id"]  # limite sexta 06/11
    hoje("2026-11-09")
    corpo = dono.post(f"/emprestimos/{e}/devolucao", json={"estado_conservacao_retorno": "Bom"}).json()
    assert corpo["dias_atraso_devolucao"] == 0


def test_devolucao_solicitada_pelo_dono(dono, base):
    e = novo(dono, base["dom"], base["ana"]).json()["id"]
    sem = dono.post(f"/emprestimos/{e}/devolucao", json={"estado_conservacao_retorno": "Bom", "solicitada_pelo_dono": True})
    assert erro(sem) == "Informe a justificativa"
    corpo = dono.post(
        f"/emprestimos/{e}/devolucao",
        json={"estado_conservacao_retorno": "Bom", "solicitada_pelo_dono": True, "justificativa": "Precisei do livro para um trabalho"},
    ).json()
    assert corpo["justificativa_devolucao"] == "Precisei do livro para um trabalho"


@pytest.mark.parametrize(
    ("dados", "mensagem"),
    [
        ({"data_devolucao": "2026-11-02"}, "Informe o estado de conservação no retorno"),
        ({"data_devolucao": "2026-10-30", "estado_conservacao_retorno": "Bom"}, "A devolução não pode ser anterior ao empréstimo"),
        ({"data_devolucao": "2026-11-03", "estado_conservacao_retorno": "Bom"}, "A data de devolução não pode ser futura"),
    ],
)
def test_devolucao_invalida(dono, base, dados, mensagem):
    e = novo(dono, base["dom"], base["ana"]).json()["id"]
    assert erro(dono.post(f"/emprestimos/{e}/devolucao", json=dados)) == mensagem
    assert dono.get(f"/emprestimos/{e}").json()["situacao"] == "Ativo"


def test_devolver_duas_vezes(dono, base):
    e = novo(dono, base["dom"], base["ana"]).json()["id"]
    dono.post(f"/emprestimos/{e}/devolucao", json={"estado_conservacao_retorno": "Bom"})
    resposta = dono.post(f"/emprestimos/{e}/devolucao", json={"estado_conservacao_retorno": "Bom"})
    assert erro(resposta, 409) == "Só um empréstimo em aberto pode ter devolução registrada"


# --- HU11 — Não devolução ----------------------------------------------------------------------


def test_nao_devolucao(dono, base):
    e = novo(dono, base["fifa"], base["bruno"], prazo=8).json()["id"]  # limite 10/11
    corpo = dono.post(f"/emprestimos/{e}/nao-devolucao", json={"motivo": "Bruno perdeu o jogo na mudança"}).json()
    assert (corpo["situacao"], corpo["data_prevista_devolucao"]) == ("Não devolvido", "2026-11-10")  # RN39
    assert dono.get(f"/objetos/{base['fifa']}").json()["status"] == "Extraviado"  # RN41


@pytest.mark.parametrize(
    ("dados", "mensagem"),
    [
        ({}, "Informe o motivo"),
        ({"motivo": "Sumiu"[:4]}, "Informe o motivo (mínimo de 5 caracteres)"),
        ({"motivo": "Bruno perdeu", "data_prevista_devolucao": "2026-10-01"}, "A data não pode ser anterior ao empréstimo"),
    ],
)
def test_nao_devolucao_invalida(dono, base, dados, mensagem):
    e = novo(dono, base["fifa"], base["bruno"]).json()["id"]
    assert erro(dono.post(f"/emprestimos/{e}/nao-devolucao", json=dados)) == mensagem


# --- HU12 — Lista e filtros --------------------------------------------------------------------


def test_lista_abre_com_vigente_e_atrasado(dono, base, hoje):
    hoje("2026-10-20")
    atrasado = novo(dono, base["fifa"], base["bruno"], prazo=5).json()["id"]  # limite 25/10
    devolvido = novo(dono, base["abbey"], base["ana"], prazo=5).json()["id"]
    dono.post(f"/emprestimos/{devolvido}/devolucao", json={"estado_conservacao_retorno": "Bom"})
    hoje("2026-11-02")
    vigente = novo(dono, base["dom"], base["ana"]).json()["id"]
    lista = dono.get("/emprestimos?situacao=Vigente&situacao=Atrasado").json()  # filtro marcado pelo usuário
    assert lista["filtros"] == ["Vigente", "Atrasado"]
    assert [i["id"] for i in lista["itens"]] == [atrasado, vigente]  # data limite mais próxima primeiro
    textos = {i["id"]: i["texto_lista"] for i in lista["itens"]}
    assert textos[vigente] == "17/11/2026 — faltam 15 dias"
    assert textos[atrasado].startswith("25/10/2026 — Atrasado há ")
    encerrados = dono.get("/emprestimos?situacao=Encerrado").json()["itens"]
    assert [(i["id"], i["situacao"]) for i in encerrados] == [(devolvido, "Devolvido")]


def test_tolerancia_aparece_como_vigente(dono, base, hoje):
    hoje("2026-10-30")
    novo(dono, base["dom"], base["ana"], prazo=7)  # limite sexta 06/11
    hoje("2026-11-07")
    item = dono.get("/emprestimos?situacao=Vigente").json()["itens"][0]
    assert item["texto_prazo"] == "Prazo venceu em 06/11/2026; devolução sem atraso até 09/11/2026"


def test_lista_vazia_e_filtro_invalido(dono):
    assert dono.get("/emprestimos").json()["mensagem"] == "Nenhum empréstimo encontrado para os filtros selecionados"
    assert dono.get("/emprestimos?situacao=Perdido").status_code == 422


# --- HU13 e HU15 — Painel ----------------------------------------------------------------------


def test_painel_vence_em_breve(dono, base, hoje):
    novo(dono, base["dom"], base["ana"])  # limite 17/11
    hoje("2026-11-15")
    breve = dono.get("/painel").json()["vencem_em_breve"]["itens"]
    assert [i["texto"] for i in breve] == ["Dom Casmurro com Ana Souza vence em 2 dias (17/11/2026)"]
    hoje("2026-11-14")
    assert dono.get("/painel").json()["vencem_em_breve"]["mensagem"] == "Nenhum empréstimo vence nos próximos dias"


def test_painel_tolerancia_e_renovacao(dono, base, hoje):
    hoje("2026-10-30")
    e = novo(dono, base["dom"], base["ana"], prazo=7).json()["id"]  # limite sexta 06/11
    hoje("2026-11-07")
    texto = dono.get("/painel").json()["vencem_em_breve"]["itens"][0]["texto"]
    assert texto == "Dom Casmurro com Ana Souza — Prazo venceu em 06/11/2026; devolução sem atraso até 09/11/2026"
    dono.post(f"/emprestimos/{e}/renovacoes", json={"dias_adicionais": 15})  # RN47
    assert dono.get("/painel").json()["vencem_em_breve"]["itens"] == []


def test_painel_atrasados(dono, base, hoje):
    novo(dono, base["dom"], base["ana"])  # limite terça 17/11
    e = novo(dono, base["fifa"], base["bruno"], prazo=5).json()["id"]  # limite 07/11 (sábado) → venc. 09/11
    hoje("2026-11-19")
    atrasados = dono.get("/painel").json()["atrasados"]["itens"]
    assert [i["texto"] for i in atrasados] == [
        "FIFA 23 com Bruno Lima está atrasado há 10 dias",
        "Dom Casmurro com Ana Souza está atrasado há 2 dias",
    ]  # do mais atrasado para o menos (RN48)
    dono.post(f"/emprestimos/{e}/devolucao", json={"estado_conservacao_retorno": "Bom"})  # RN49
    assert len(dono.get("/painel").json()["atrasados"]["itens"]) == 1


def test_painel_vazio(dono):
    assert dono.get("/painel").json()["atrasados"]["mensagem"] == "Nenhum empréstimo atrasado"


def test_vencimento_as_23_59(dono, base, hoje):
    novo(dono, base["dom"], base["ana"])  # limite terça 17/11
    hoje("2026-11-17", "23:59")
    assert dono.get("/painel").json()["atrasados"]["itens"] == []
    hoje("2026-11-18", "00:00")
    assert len(dono.get("/painel").json()["atrasados"]["itens"]) == 1  # RN24


# --- HU17 — Cancelar empréstimo (mais casos em test_cancelamento.py) ---------------------------


def test_cancelar_emprestimo_em_aberto(dono, base):
    e = novo(dono, base["dom"], base["bruno"]).json()
    assert e["confirmacao_cancelamento"] == (
        "Cancelar o empréstimo de Dom Casmurro para Bruno Lima? Ele continua no histórico do objeto, marcado como"
        " cancelado, e deixa de contar para o status do objeto, os prazos e o painel."
    )
    cancelado = dono.post(f"/emprestimos/{e['id']}/cancelamento")
    assert cancelado.status_code == 200 and cancelado.json()["situacao"] == "Cancelado"
    assert [i["situacao"] for i in dono.get(f"/objetos/{base['dom']}/historico").json()["itens"]] == ["Cancelado"]
    assert dono.get(f"/objetos/{base['dom']}").json()["status"] == "Disponível"
    assert novo(dono, base["dom"], base["ana"]).status_code == 201


def test_cancelar_devolucao_por_engano_e_registrar_de_novo(dono, base):
    e = novo(dono, base["dom"], base["ana"]).json()["id"]
    dono.post(f"/emprestimos/{e}/devolucao", json={"estado_conservacao_retorno": "Regular"})
    dono.post(f"/emprestimos/{e}/cancelamento")
    corpo = novo(dono, base["dom"], base["ana"], data="2026-11-02").json()
    assert (corpo["situacao"], corpo["data_limite"]) == ("Ativo", "2026-11-17")
    assert dono.get(f"/objetos/{base['dom']}").json()["estado_conservacao"] == "Regular"  # RN62


def test_cancelar_libera_o_contato(dono, base, hoje):
    e = novo(dono, base["fifa"], base["bruno"], prazo=5).json()["id"]
    hoje("2026-11-12")
    assert novo(dono, base["dom"], base["bruno"]).status_code == 422
    dono.post(f"/emprestimos/{e}/cancelamento")
    assert novo(dono, base["dom"], base["bruno"]).status_code == 201  # RN61


def test_cancelar_mantem_renovacoes(dono, base, banco):
    e = novo(dono, base["dom"], base["ana"]).json()["id"]
    dono.post(f"/emprestimos/{e}/renovacoes", json={"dias_adicionais": 5})
    dono.post(f"/emprestimos/{e}/cancelamento")
    with na_comunidade(banco, dono.comunidade_id) as cur:
        cur.execute("SELECT count(*) AS n FROM renovacao")
        assert cur.fetchone()["n"] == 1  # nada é apagado


def test_delete_de_emprestimo_nao_existe_mais(dono, base):
    e = novo(dono, base["dom"], base["ana"]).json()["id"]
    assert dono.delete(f"/emprestimos/{e}").status_code == 405


# --- Cenários apontados na verificação do MVP ---------------------------------------------------


def test_prazo_ate_2100(dono, base):
    longo = "O prazo é longo demais: a data limite passaria do ano 2100"
    assert erro(novo(dono, base["dom"], base["ana"], prazo=3_000_000)) == longo
    assert erro(novo(dono, base["dom"], base["ana"], prazo=27088)) == longo  # 02/11/2026 + 27088 dias = 01/01/2101
    corpo = novo(dono, base["dom"], base["ana"], prazo=27087).json()  # 02/11/2026 + 27087 dias = 31/12/2100: aceito
    assert corpo["data_limite"] == "2100-12-31"
    assert erro(dono.post(f"/emprestimos/{corpo['id']}/renovacoes", json={"dias_adicionais": 1})) == longo
    assert erro(dono.post(f"/emprestimos/{corpo['id']}/renovacoes", json={"dias_adicionais": 10**9})) == longo
    assert dono.get("/emprestimos/previa?prazo_dias=99999999").json() == {"data_limite": None, "texto": None}


def test_sem_filtro_ou_vazio_traz_todos(dono, base):
    aberto = novo(dono, base["dom"], base["ana"]).json()["id"]
    devolvido = novo(dono, base["abbey"], base["ana"]).json()["id"]
    dono.post(f"/emprestimos/{devolvido}/devolucao", json={"estado_conservacao_retorno": "Bom"})
    for url in ("/emprestimos", "/emprestimos?situacao="):
        corpo = dono.get(url).json()
        assert corpo["filtros"] == ["Vigente", "Atrasado", "Encerrado"]
        assert {i["id"] for i in corpo["itens"]} == {aberto, devolvido}


def test_filtros_so_atrasado_e_encerrado_com_nao_devolvido(dono, base, hoje):
    atrasado = novo(dono, base["fifa"], base["bruno"], prazo=5).json()["id"]
    perdido = novo(dono, base["abbey"], base["ana"], prazo=5).json()["id"]
    dono.post(f"/emprestimos/{perdido}/nao-devolucao", json={"motivo": "Ana perdeu o CD"})
    novo(dono, base["dom"], base["ana"])
    hoje("2026-11-12")
    assert [i["id"] for i in dono.get("/emprestimos?situacao=Atrasado").json()["itens"]] == [atrasado]
    encerrados = dono.get("/emprestimos?situacao=Encerrado").json()["itens"]
    assert [(i["id"], i["situacao"]) for i in encerrados] == [(perdido, "Não devolvido")]


def test_vence_amanha_e_vence_hoje(dono, base, hoje):
    novo(dono, base["dom"], base["ana"])  # limite 17/11
    hoje("2026-11-16")
    assert dono.get("/painel").json()["vencem_em_breve"]["itens"][0]["texto"] == "Dom Casmurro com Ana Souza vence amanhã (17/11/2026)"
    hoje("2026-11-17")
    assert dono.get("/painel").json()["vencem_em_breve"]["itens"][0]["texto"] == "Dom Casmurro com Ana Souza vence hoje (17/11/2026)"


def test_renovar_na_tolerancia(dono, base, hoje):
    hoje("2026-10-30")
    e = novo(dono, base["dom"], base["ana"], prazo=7).json()["id"]  # limite sexta 06/11
    hoje("2026-11-07")
    corpo = dono.post(f"/emprestimos/{e}/renovacoes", json={"dias_adicionais": 7}).json()
    assert corpo["data_limite"] == "2026-11-13"  # parte da data limite atual (HU09)


def test_nao_devolucao_sai_dos_atrasados(dono, base, hoje):
    e = novo(dono, base["fifa"], base["bruno"], prazo=5).json()["id"]
    hoje("2026-11-12")
    assert len(dono.get("/painel").json()["atrasados"]["itens"]) == 1
    dono.post(f"/emprestimos/{e}/nao-devolucao", json={"motivo": "Bruno perdeu o jogo na mudança"})
    assert dono.get("/painel").json()["atrasados"]["itens"] == []  # RN49


def test_retroativo_com_datas_da_espec(dono, base):
    corpo = novo(dono, base["dom"], base["ana"], data="2026-10-10", prazo=10).json()  # hoje 02/11
    assert (corpo["situacao"], corpo["texto_prazo"]) == ("Atrasado", "Atrasado há 13 dias")  # HU08


def test_cancelar_a_devolucao_mais_recente_volta_a_anterior(dono, base, hoje):
    hoje("2026-09-20")
    e1 = novo(dono, base["dom"], base["bruno"], data="2026-09-01", prazo=7).json()["id"]
    dono.post(f"/emprestimos/{e1}/devolucao", json={"data_devolucao": "2026-09-10", "estado_conservacao_retorno": "Bom"})
    e2 = novo(dono, base["dom"], base["ana"], data="2026-09-15", prazo=3).json()["id"]
    dono.post(f"/emprestimos/{e2}/devolucao", json={"data_devolucao": "2026-09-20", "estado_conservacao_retorno": "Bom"})
    assert erro(novo(dono, base["dom"], base["ana"], data="2026-09-12")) == (
        "Este objeto só voltou em 20/09/2026. A data do empréstimo não pode ser anterior")
    dono.post(f"/emprestimos/{e2}/cancelamento")
    assert erro(novo(dono, base["dom"], base["ana"], data="2026-09-05")) == (
        "Este objeto só voltou em 10/09/2026. A data do empréstimo não pode ser anterior")  # RN61: usa a anterior
    assert novo(dono, base["dom"], base["ana"], data="2026-09-12").status_code == 201
