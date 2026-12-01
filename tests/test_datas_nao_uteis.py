"""Aceite da RN78 (HU16): outras datas não úteis cadastradas pelo dono."""

from conftest import entrar_api
from test_acervo import emprestar, erro, novo_contato, novo_objeto

URL = "/configuracoes/datas-nao-uteis"


def cadastrar(api, data, nome, justificativa=None, url=URL):
    resposta = api.post(url, json={"data": data, "nome": nome, "justificativa": justificativa})
    assert resposta.status_code == 201, resposta.json()
    return resposta.json()


def test_lista_vazia_tem_mensagem(dono):
    assert dono.get(URL).json() == {"itens": [], "mensagem": "Nenhuma data cadastrada"}


def test_cadastra_e_lista_em_ordem_de_data(dono):
    cadastrar(dono, "2026-12-08", "  Nossa Senhora da Conceição  ", "  Feriado municipal  ")
    cadastrar(dono, "2026-07-09", "Revolução Constitucionalista")
    itens = dono.get(URL).json()["itens"]
    assert [(i["data"], i["nome"], i["justificativa"]) for i in itens] == [
        ("2026-07-09", "Revolução Constitucionalista", None),  # justificativa opcional
        ("2026-12-08", "Nossa Senhora da Conceição", "Feriado municipal"),  # sem espaços nas pontas
    ]


def test_todos_os_erros_de_uma_vez_e_nada_e_salvo(dono):
    corpo = dono.post(URL, json={"data": "", "nome": "   ", "justificativa": "x" * 201}).json()
    assert corpo["erros"] == ["Informe a data", "Informe o nome do feriado", "A justificativa deve ter até 200 caracteres"]
    assert erro(dono.post(URL, json={"data": "2026-02-30", "nome": "x" * 61})) == "Informe a data"
    assert dono.post(URL, json={"data": "2026-05-04", "nome": "x" * 61}).json()["erros"] == [
        "O nome do feriado deve ter até 60 caracteres"
    ]
    assert dono.get(URL).json()["itens"] == []


def test_data_repetida_e_recusada(dono):
    cadastrar(dono, "2026-07-09", "Revolução Constitucionalista")
    outra = cadastrar(dono, "2026-12-08", "Conceição")
    assert erro(dono.post(URL, json={"data": "2026-07-09", "nome": "Outro"}), 409) == "Essa data já está cadastrada"
    resposta = dono.put(f"{URL}/{outra['id']}", json={"data": "2026-07-09", "nome": "Conceição"})
    assert erro(resposta, 409) == "Essa data já está cadastrada"
    assert [i["data"] for i in dono.get(URL).json()["itens"]] == ["2026-07-09", "2026-12-08"]


def test_editar_e_excluir(dono):
    criada = cadastrar(dono, "2026-07-09", "Revolução", "estadual")
    editada = dono.put(f"{URL}/{criada['id']}", json={"data": "2026-07-10", "nome": "Revolução de 32", "justificativa": ""})
    assert (editada.json()["data"], editada.json()["nome"], editada.json()["justificativa"]) == ("2026-07-10", "Revolução de 32", None)
    assert dono.delete(f"{URL}/{criada['id']}").status_code == 204
    assert dono.get(URL).json()["itens"] == []


def test_data_cadastrada_vale_na_hora_para_os_emprestimos_em_aberto(dono, hoje):
    hoje("2026-11-03")
    emp = emprestar(dono, novo_objeto(dono, "Dom Casmurro"), novo_contato(dono, "Ana Souza"), "2026-11-03", 7)
    hoje("2026-11-11")  # data limite terça 10/11/2026
    assert dono.get(f"/emprestimos/{emp}").json()["texto_prazo"] == "Atrasado há 1 dia"
    criada = cadastrar(dono, "2026-11-11", "Aniversário da cidade")
    detalhe = dono.get(f"/emprestimos/{emp}").json()
    assert (detalhe["situacao"], detalhe["texto_prazo"]) == (
        "Ativo", "Prazo venceu em 10/11/2026; devolução sem atraso até 12/11/2026"
    )
    dono.delete(f"{URL}/{criada['id']}")
    assert dono.get(f"/emprestimos/{emp}").json()["situacao"] == "Atrasado"


def test_cada_conta_tem_as_proprias_datas(dono, criar_conta):
    criada = cadastrar(dono, "2026-07-09", "Revolução")
    criar_conta("bia@exemplo.com", "bia", "senha-da-bia")
    bia = entrar_api("bia", "senha-da-bia")
    assert bia.get(URL).json()["itens"] == []
    assert erro(bia.delete(f"{URL}/{criada['id']}"), 404) == "Data não encontrada"
    assert erro(bia.put(f"{URL}/{criada['id']}", json={"data": "2026-07-09", "nome": "x"}), 404) == "Data não encontrada"
    cadastrar(bia, "2026-07-09", "Mesma data em outra conta")  # a repetição é só dentro da conta


def test_admin_cadastra_na_conta_escolhida(dono, criar_conta):
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    admin = entrar_api("admin", "admin123")
    cadastrar(admin, "2026-07-09", "Revolução", url=f"{URL}?conta={dono.conta_id}")
    assert [i["nome"] for i in dono.get(URL).json()["itens"]] == ["Revolução"]
    assert admin.get(URL).json()["itens"] == []  # a própria conta do admin continua vazia


def test_respeita_as_permissoes_do_perfil(dono, criar_conta):
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    admin = entrar_api("admin", "admin123")
    marcas = admin.get("/permissoes/Dono").json()
    marcas["pontos_facultativos"]["cadastrar"] = False
    admin.put("/permissoes/Dono", json=marcas)
    assert erro(dono.post(URL, json={"data": "2026-07-09", "nome": "x"}), 403) == "Você não tem permissão para esta ação"


# --- RN57 — o dono edita os pontos facultativos da própria conta --------------------------------

PONTOS = "/configuracoes/pontos-facultativos"


def ponto(api, chave):
    return next(p for p in api.get(PONTOS).json()["pontos"] if p["chave"] == chave)


def test_editar_ponto_muda_nome_justificativa_e_datas_do_ano(dono, hoje):
    hoje("2026-02-06")
    emp = emprestar(dono, novo_objeto(dono, "Dom Casmurro"), novo_contato(dono, "Ana Souza"), "2026-02-06", 7)  # limite 13/02
    hoje("2026-02-16")
    assert dono.get(f"/emprestimos/{emp}").json()["texto_prazo"].endswith("devolução sem atraso até 18/02/2026")
    resposta = dono.put(f"{PONTOS}/carnaval", json={"nome": " Carnaval (só terça) ", "justificativa": "Na minha cidade", "datas": ["2026-02-17"]})
    assert resposta.status_code == 200, resposta.json()
    c = ponto(dono, "carnaval")
    assert (c["nome"], c["justificativa"], c["datas"], c["datas_editadas"]) == ("Carnaval (só terça)", "Na minha cidade", ["17/02/2026"], True)
    assert c["datas_calculadas"] == ["16/02/2026", "17/02/2026"]
    # a segunda 16/02 voltou a ser útil: a tolerância termina nela (RN59)
    assert dono.get(f"/emprestimos/{emp}").json()["texto_prazo"] == "Prazo venceu em 13/02/2026; devolução sem atraso até 16/02/2026"


def test_data_editada_vale_so_no_ano(dono, hoje):
    hoje("2026-01-10")
    dono.put(f"{PONTOS}/carnaval", json={"nome": "Carnaval (só terça)", "datas": ["2026-02-17"]})
    hoje("2027-01-10")
    c = ponto(dono, "carnaval")
    assert (c["nome"], c["datas"], c["datas_editadas"]) == ("Carnaval (só terça)", ["08/02/2027", "09/02/2027"], False)


def test_voltar_as_datas_calculadas_desfaz_a_edicao(dono, hoje):
    hoje("2026-01-10")
    dono.put(f"{PONTOS}/corpus_christi", json={"nome": "Corpus Christi", "datas": ["2026-06-05"]})
    assert ponto(dono, "corpus_christi")["datas_editadas"] is True
    dono.put(f"{PONTOS}/corpus_christi", json={"nome": "Corpus Christi", "datas": ["2026-06-04"]})
    c = ponto(dono, "corpus_christi")
    assert (c["datas"], c["datas_editadas"], c["justificativa"]) == (["04/06/2026"], False, None)


def test_editar_ponto_valida_tudo_de_uma_vez(dono, hoje):
    hoje("2026-01-10")
    corpo = dono.put(f"{PONTOS}/corpus_christi", json={"nome": "", "justificativa": "x" * 201, "datas": []}).json()
    assert corpo["erros"] == ["Informe o nome do feriado", "A justificativa deve ter até 200 caracteres", "Informe a data"]
    corpo = dono.put(f"{PONTOS}/corpus_christi", json={"nome": "Corpus", "datas": ["2027-06-04", "2026-06-05"]}).json()
    assert corpo["erros"] == ["A data deve ser de 2026", "Informe no máximo 1 data"]
    assert erro(dono.put(f"{PONTOS}/carnaval", json={"nome": "C", "datas": ["2026-02-31"]})) == "Informe a data"
    assert erro(dono.put(f"{PONTOS}/natal", json={"nome": "Natal", "datas": ["2026-12-25"]}), 404) == "Ponto facultativo não encontrado"
    assert ponto(dono, "corpus_christi")["nome"] == "Corpus Christi"  # nada foi salvo


def test_configuracao_de_um_dono_nao_interfere_na_de_outro(dono, criar_conta, hoje):
    """RN03 — pontos, edições e datas cadastradas são de cada conta."""
    criar_conta("bia@exemplo.com", "bia", "senha-da-bia")
    bia = entrar_api("bia", "senha-da-bia")
    hoje("2026-02-06")
    emp_bia = emprestar(bia, novo_objeto(bia, "Catan"), novo_contato(bia, "Rui"), "2026-02-06", 7)  # limite 13/02
    dono.put(PONTOS, json={"carnaval": False, "cinzas": True, "corpus_christi": False})
    dono.put(f"{PONTOS}/carnaval", json={"nome": "Carnaval do dono", "justificativa": "só meu", "datas": ["2026-02-17"]})
    cadastrar(dono, "2026-02-19", "Folga do dono")
    hoje("2026-02-16")
    assert bia.get(PONTOS).json() == {
        "ano": 2026,
        "pontos": [
            {"chave": "carnaval", "rotulo": "Carnaval (segunda e terça)", "nome": "Carnaval (segunda e terça)", "justificativa": None,
             "nao_util": True, "datas": ["16/02/2026", "17/02/2026"], "datas_calculadas": ["16/02/2026", "17/02/2026"], "datas_editadas": False},
            {"chave": "cinzas", "rotulo": "Quarta-feira de Cinzas", "nome": "Quarta-feira de Cinzas", "justificativa": None,
             "nao_util": False, "datas": ["18/02/2026"], "datas_calculadas": ["18/02/2026"], "datas_editadas": False},
            {"chave": "corpus_christi", "rotulo": "Corpus Christi", "nome": "Corpus Christi", "justificativa": None,
             "nao_util": True, "datas": ["04/06/2026"], "datas_calculadas": ["04/06/2026"], "datas_editadas": False},
        ],
    }
    assert bia.get(URL).json()["itens"] == []
    # o empréstimo da Bia segue a configuração dela (sugestão inicial), não a do dono
    assert bia.get(f"/emprestimos/{emp_bia}").json()["texto_prazo"].endswith("devolução sem atraso até 18/02/2026")


def test_admin_edita_ponto_na_conta_escolhida(dono, criar_conta, hoje):
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    admin = entrar_api("admin", "admin123")
    hoje("2026-01-10")
    admin.put(f"{PONTOS}/cinzas?conta={dono.conta_id}", json={"nome": "Cinzas", "datas": ["2026-02-18"]})
    assert ponto(dono, "cinzas")["nome"] == "Cinzas"
    assert ponto(admin, "cinzas")["nome"] == "Quarta-feira de Cinzas"


# --- Período (data inicial e data final) ------------------------------------------------------


def test_cadastra_periodo_e_lista_uma_linha(dono):
    resposta = dono.post(URL, json={"data": "2026-12-28", "data_fim": "2026-12-31", "nome": "Recesso de fim de ano"})
    assert resposta.status_code == 201, resposta.json()
    assert (resposta.json()["data"], resposta.json()["data_fim"]) == ("2026-12-28", "2026-12-31")
    cadastrar(dono, "2026-07-09", "Revolução")
    itens = dono.get(URL).json()["itens"]
    assert [(i["data"], i["data_fim"]) for i in itens] == [("2026-07-09", None), ("2026-12-28", "2026-12-31")]


def test_data_final_igual_a_inicial_vira_um_dia(dono):
    resposta = dono.post(URL, json={"data": "2026-07-09", "data_fim": "2026-07-09", "nome": "Revolução"})
    assert resposta.json()["data_fim"] is None


def test_erros_do_periodo(dono):
    assert dono.post(URL, json={"data": "2026-12-10", "data_fim": "2026-12-08", "nome": "x"}).json()["erros"] == [
        "A data final não pode ser anterior à data inicial"
    ]
    assert dono.post(URL, json={"data": "2026-01-01", "data_fim": "2026-03-15", "nome": "x"}).json()["erros"] == [
        "O período deve ter no máximo 60 dias"
    ]
    assert dono.post(URL, json={"data": "2026-01-01", "data_fim": "31/02/2026", "nome": "x"}).json()["erros"] == [
        "Data final inválida"
    ]


def test_periodo_nao_pode_cobrir_data_ja_cadastrada(dono):
    cadastrar(dono, "2026-12-30", "Véspera")
    resposta = dono.post(URL, json={"data": "2026-12-28", "data_fim": "2026-12-31", "nome": "Recesso"})
    assert erro(resposta, 409) == "O período inclui uma data já cadastrada"
    periodo = dono.post(URL, json={"data": "2027-01-04", "data_fim": "2027-01-08", "nome": "Férias coletivas"}).json()
    assert erro(dono.post(URL, json={"data": "2027-01-06", "nome": "Outra"}), 409) == "Essa data já está cadastrada"
    # editar o próprio período não conflita com ele mesmo
    editado = dono.put(f"{URL}/{periodo['id']}", json={"data": "2027-01-04", "data_fim": "2027-01-09", "nome": "Férias"})
    assert editado.status_code == 200 and editado.json()["data_fim"] == "2027-01-09"


def test_todos_os_dias_do_periodo_deixam_de_ser_uteis(dono, hoje):
    hoje("2026-11-03")
    emp = emprestar(dono, novo_objeto(dono, "Dom Casmurro"), novo_contato(dono, "Ana Souza"), "2026-11-03", 7)
    dono.post(URL, json={"data": "2026-11-11", "data_fim": "2026-11-13", "nome": "Recesso"})  # qua a sex
    hoje("2026-11-14")  # sábado: limite terça 10/11, tolerância até a segunda 16/11
    assert dono.get(f"/emprestimos/{emp}").json()["situacao"] == "Ativo"
