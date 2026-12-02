"""Aceite: HU02–HU07 (objetos e contatos), HU14 (histórico) e HU16 (pontos facultativos)."""

import pytest
from psycopg2 import sql

from conftest import entrar_api, na_comunidade


def novo_objeto(api, nome, categoria="Livro", estado="Ótimo"):
    resposta = api.post("/objetos", json={"nome": nome, "categoria": categoria, "estado_conservacao": estado})
    assert resposta.status_code == 201, resposta.json()
    return resposta.json()["id"]


def novo_contato(api, nome, **extra):
    resposta = api.post("/contatos", json={"nome": nome, **extra})
    assert resposta.status_code == 201, resposta.json()
    return resposta.json()["id"]


def emprestar(api, objeto, contato, data, prazo):
    resposta = api.post(
        "/emprestimos", json={"objeto_id": objeto, "contato_id": contato, "data_emprestimo": data, "prazo_dias": prazo}
    )
    assert resposta.status_code == 201, resposta.json()
    return resposta.json()["id"]


def mudar_permissao(banco, comunidade_id, modulo, papel="Membro", **marcas):
    """Muda marcas de um papel num módulo da comunidade, direto no banco (permissao_papel)."""
    with na_comunidade(banco, comunidade_id) as cur:
        for operacao, valor in marcas.items():
            cur.execute(
                sql.SQL("UPDATE permissao_papel SET {} = %s WHERE comunidade_id = %s AND papel = %s AND modulo = %s").format(
                    sql.Identifier(operacao)
                ),
                (valor, comunidade_id, papel, modulo),
            )


def erro(resposta, codigo=422):
    assert resposta.status_code == codigo, resposta.json()
    return resposta.json()["detail"]


# --- HU02 — Cadastrar objeto -------------------------------------------------------------------


def test_cadastrar_objeto(dono):
    resposta = dono.post("/objetos", json={"nome": "The Last of Us Part II", "categoria": "Video game", "estado_conservacao": "Ótimo"})
    assert resposta.status_code == 201
    assert resposta.json()["status"] == "Disponível"
    assert [o["nome"] for o in dono.get("/objetos").json()["itens"]] == ["The Last of Us Part II"]


@pytest.mark.parametrize(
    ("dados", "mensagem"),
    [
        ({"nome": "", "categoria": "Livro", "estado_conservacao": "Bom"}, "Informe o nome do objeto"),
        ({"nome": "   ", "categoria": "Livro", "estado_conservacao": "Bom"}, "Informe o nome do objeto"),  # seção 9
        ({"nome": "Abbey Road", "categoria": "CD"}, "Informe o estado de conservação"),
        ({"nome": "Abbey Road", "estado_conservacao": "Bom"}, "Informe a categoria"),
    ],
)
def test_objeto_invalido_nada_e_salvo(dono, dados, mensagem):
    assert erro(dono.post("/objetos", json=dados)) == mensagem
    assert dono.get("/objetos").json()["itens"] == []


def test_varios_erros_de_uma_vez(dono):
    corpo = dono.post("/objetos", json={"nome": ""}).json()
    assert corpo["erros"] == ["Informe o nome do objeto", "Informe a categoria", "Informe o estado de conservação"]


# --- HU03 — Consultar objetos ------------------------------------------------------------------


def test_status_e_texto_dos_objetos(dono, hoje):
    ana = novo_contato(dono, "Ana Souza")
    bruno = novo_contato(dono, "Bruno Lima")
    dom = novo_objeto(dono, "Dom Casmurro")
    novo_objeto(dono, "Abbey Road", categoria="CD")
    fifa = novo_objeto(dono, "FIFA 23", categoria="Video game")
    emprestar(dono, dom, ana, "2026-11-02", 15)  # data limite 17/11/2026
    e_fifa = emprestar(dono, fifa, bruno, "2026-11-02", 5)
    dono.post(f"/emprestimos/{e_fifa}/nao-devolucao", json={"motivo": "Bruno perdeu o jogo na mudança"})

    itens = {o["nome"]: o for o in dono.get("/objetos").json()["itens"]}
    assert itens["Dom Casmurro"]["status"] == "Emprestado"
    assert itens["Dom Casmurro"]["status_texto"] == "Emprestado — com Ana Souza até 17/11/2026"
    assert itens["Abbey Road"]["status"] == "Disponível"
    assert itens["FIFA 23"]["status"] == "Extraviado"

    hoje("2026-11-19")  # RN10: atrasado
    item = dono.get(f"/objetos/{dom}").json()
    assert item["status_texto"] == "Emprestado — com Ana Souza até 17/11/2026 (atrasado)"


def test_filtro_por_categoria_e_busca(dono):
    novo_objeto(dono, "Dom Casmurro", categoria="Livro")
    novo_objeto(dono, "Abbey Road", categoria="CD")
    assert [o["nome"] for o in dono.get("/objetos?categoria=Livro").json()["itens"]] == ["Dom Casmurro"]
    # FORA DA ESPEC: busca por nome, sem maiúsculas nem acentos
    assert [o["nome"] for o in dono.get("/objetos?busca=CASMÚRRO").json()["itens"]] == ["Dom Casmurro"]
    vazia = dono.get("/objetos?busca=zzz").json()
    assert vazia["mensagem"] == "Nenhum objeto encontrado para a busca e o filtro escolhidos"


# --- HU04 — Editar objeto ----------------------------------------------------------------------


def test_editar_objeto_nao_muda_estado_de_saida(dono):
    ana = novo_contato(dono, "Ana Souza")
    dom = novo_objeto(dono, "Dom Casmurro", estado="Ótimo")
    emp = emprestar(dono, dom, ana, "2026-11-02", 15)
    resposta = dono.put(f"/objetos/{dom}", json={"nome": "Dom Casmurro", "categoria": "Livro", "estado_conservacao": "Danificado"})
    assert resposta.json()["estado_conservacao"] == "Danificado"
    assert dono.get(f"/emprestimos/{emp}").json()["estado_saida"] == "Ótimo"  # RN19


# --- HU05 — Excluir objeto ---------------------------------------------------------------------


def test_excluir_objeto(dono):
    abbey = novo_objeto(dono, "Abbey Road", categoria="CD")
    assert dono.delete(f"/objetos/{abbey}").status_code == 204
    assert dono.get("/objetos").json()["itens"] == []


def test_excluir_objeto_emprestado_bloqueado(dono):
    dom = novo_objeto(dono, "Dom Casmurro")
    emprestar(dono, dom, novo_contato(dono, "Ana Souza"), "2026-11-02", 15)
    assert erro(dono.delete(f"/objetos/{dom}"), 409) == "Este objeto está emprestado e não pode ser excluído"
    assert len(dono.get("/objetos").json()["itens"]) == 1


def test_excluir_objeto_extraviado_leva_o_historico(dono, banco):
    fifa = novo_objeto(dono, "FIFA 23", categoria="Video game")
    emp = emprestar(dono, fifa, novo_contato(dono, "Bruno Lima"), "2026-11-02", 5)
    dono.post(f"/emprestimos/{emp}/nao-devolucao", json={"motivo": "Bruno perdeu o jogo na mudança"})
    assert dono.delete(f"/objetos/{fifa}").status_code == 204
    with na_comunidade(banco, dono.comunidade_id) as cur:
        cur.execute("SELECT count(*) AS n FROM emprestimo")
        assert cur.fetchone()["n"] == 0  # RN56


# --- HU06 — Cadastrar contato ------------------------------------------------------------------


def test_cadastrar_contato(dono):
    resposta = dono.post("/contatos", json={"nome": "Ana Souza", "telefone": "(11) 98888-7777"})
    assert resposta.status_code == 201
    assert resposta.json()["emprestimos_em_aberto_texto"] == "Nenhum empréstimo em aberto"


@pytest.mark.parametrize(
    ("dados", "mensagem"),
    [
        ({"nome": ""}, "Informe o nome do contato"),
        ({"nome": "Ana Souza", "email": "ana@"}, "E-mail inválido"),
        ({"nome": "Ana Souza", "telefone": "123"}, "Telefone inválido"),
    ],
)
def test_contato_invalido(dono, dados, mensagem):
    assert erro(dono.post("/contatos", json=dados)) == mensagem
    assert dono.get("/contatos").json()["mensagem"] == "Nenhum contato cadastrado"


# --- HU07 — Editar e excluir contato -----------------------------------------------------------


def test_editar_contato(dono):
    ana = novo_contato(dono, "Ana Souza")
    resposta = dono.put(f"/contatos/{ana}", json={"nome": "Ana Souza Lima", "telefone": "(11) 3333-4444"})
    assert resposta.json()["nome"] == "Ana Souza Lima"


def test_excluir_contato_com_emprestimo_em_aberto(dono):
    ana = novo_contato(dono, "Ana Souza")
    emprestar(dono, novo_objeto(dono, "Dom Casmurro"), ana, "2026-11-02", 15)
    assert erro(dono.delete(f"/contatos/{ana}"), 409) == "Este contato tem empréstimo em aberto e não pode ser excluído"


def test_excluir_contato_mantem_historico_sem_dados_dele(dono):
    bruno = novo_contato(dono, "Bruno Lima")
    fifa = novo_objeto(dono, "FIFA 23", categoria="Video game")
    emp = emprestar(dono, fifa, bruno, "2026-11-02", 5)
    dono.post(f"/emprestimos/{emp}/nao-devolucao", json={"motivo": "Bruno perdeu o jogo na mudança"})
    aviso = dono.get(f"/contatos/{bruno}").json()["aviso_exclusao"]
    assert "serão apagados" in aviso  # LGPD: informa o que será apagado

    assert dono.delete(f"/contatos/{bruno}").status_code == 204
    item = dono.get(f"/objetos/{fifa}/historico").json()["itens"][0]
    assert item["contato"] == "Contato removido"  # RN54
    assert item["situacao"] == "Não devolvido"
    assert item["motivo_nao_devolucao"] == "Texto removido junto com o contato"  # RN55
    assert item["observacao"] is None  # estava vazia: continua vazia


# --- HU14 — Histórico do objeto ----------------------------------------------------------------


def test_historico_do_objeto(dono, hoje):
    bruno, ana = novo_contato(dono, "Bruno Lima"), novo_contato(dono, "Ana Souza")
    dom = novo_objeto(dono, "Dom Casmurro")
    hoje("2026-09-10")
    e1 = emprestar(dono, dom, bruno, "2026-09-01", 7)  # data limite terça 08/09/2026
    dono.post(f"/emprestimos/{e1}/devolucao", json={"data_devolucao": "2026-09-10", "estado_conservacao_retorno": "Bom"})
    hoje("2026-11-05")
    emprestar(dono, dom, ana, "2026-11-02", 15)

    itens = dono.get(f"/objetos/{dom}/historico").json()["itens"]
    assert [i["contato"] for i in itens] == ["Ana Souza", "Bruno Lima"]  # RN50
    assert itens[0]["aberto"] is True
    assert (itens[1]["tempo_emprestado"], itens[1]["houve_atraso"]) == (9, "Sim, 2 dias")  # RN52, RN53


def test_historico_vazio(dono):
    abbey = novo_objeto(dono, "Abbey Road", categoria="CD")
    assert dono.get(f"/objetos/{abbey}/historico").json()["mensagem"] == "Este objeto ainda não foi emprestado"


# --- HU16 — Pontos facultativos ----------------------------------------------------------------


def test_sugestao_inicial(dono):
    pontos = {p["rotulo"]: p["nao_util"] for p in dono.get("/configuracoes/pontos-facultativos").json()["pontos"]}
    assert pontos == {"Carnaval (segunda e terça)": True, "Quarta-feira de Cinzas": False, "Corpus Christi": True}


def test_desmarcar_carnaval_recalcula_em_aberto(dono, hoje):
    hoje("2026-02-06")
    emp = emprestar(dono, novo_objeto(dono, "Dom Casmurro"), novo_contato(dono, "Ana Souza"), "2026-02-06", 7)
    hoje("2026-02-17")  # data limite sexta 13/02/2026
    assert dono.get(f"/emprestimos/{emp}").json()["situacao"] == "Ativo"  # tolerância até 18/02
    dono.put("/configuracoes/pontos-facultativos", json={"carnaval": False, "cinzas": False, "corpus_christi": True})
    detalhe = dono.get(f"/emprestimos/{emp}").json()
    assert (detalhe["situacao"], detalhe["texto_prazo"]) == ("Atrasado", "Atrasado há 1 dia")  # RN59


def test_mudanca_nao_altera_devolucoes_registradas(dono, hoje):
    hoje("2026-02-06")
    emp = emprestar(dono, novo_objeto(dono, "Dom Casmurro"), novo_contato(dono, "Ana Souza"), "2026-02-06", 7)
    hoje("2026-02-18")
    dono.post(f"/emprestimos/{emp}/devolucao", json={"estado_conservacao_retorno": "Bom"})
    dono.put("/configuracoes/pontos-facultativos", json={"carnaval": False, "cinzas": False, "corpus_christi": True})
    assert dono.get(f"/emprestimos/{emp}").json()["dias_atraso_devolucao"] == 0  # RN36, RN59


# --- Alcance de contas (RN03, RN72, RN73) ------------------------------------------------------


def test_dono_nao_ve_dados_de_outra_conta(dono, criar_conta):
    criar_conta("bia@exemplo.com", "bia", "senha-da-bia")
    bia = entrar_api("bia", "senha-da-bia")
    abbey = novo_objeto(dono, "Abbey Road", categoria="CD")
    assert bia.get("/objetos").json()["itens"] == []
    assert bia.get(f"/objetos/{abbey}").status_code == 404  # tratado como inexistente
    assert bia.delete(f"/objetos/{abbey}").status_code == 404


def test_admin_trabalha_na_conta_do_dono(dono, criar_conta):
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    admin = entrar_api("admin", "admin123")
    criado = admin.post(f"/objetos?conta={dono.conta_id}", json={"nome": "Abbey Road", "categoria": "CD", "estado_conservacao": "Bom"})
    assert criado.json()["conta_id"] == dono.conta_id
    assert [o["nome"] for o in dono.get("/objetos").json()["itens"]] == ["Abbey Road"]  # HU20


def test_emprestimo_nao_mistura_contas(dono, criar_conta):
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    admin = entrar_api("admin", "admin123")
    do_dono = novo_objeto(dono, "Abbey Road", categoria="CD")
    do_admin = novo_contato(admin, "Carla")
    resposta = admin.post("/emprestimos", json={"objeto_id": do_dono, "contato_id": do_admin, "prazo_dias": 5})
    assert erro(resposta) == "O objeto e o contato precisam ser da mesma conta"  # RN73


# --- Cenários apontados na verificação do MVP ---------------------------------------------------


def test_editar_contato_mostra_novo_telefone(dono):
    ana = novo_contato(dono, "Ana Souza", telefone="(11) 98888-7777")
    resposta = dono.put(f"/contatos/{ana}", json={"nome": "Ana Souza", "telefone": "(11) 3333-4444"})
    assert resposta.json()["telefone"] == "(11) 3333-4444"  # HU07


def test_excluir_contato_que_ja_devolveu(dono):
    ana = novo_contato(dono, "Ana Souza")
    abbey = novo_objeto(dono, "Abbey Road", categoria="CD")
    e = emprestar(dono, abbey, ana, "2026-11-02", 15)
    dono.post(f"/emprestimos/{e}/devolucao", json={"estado_conservacao_retorno": "Bom"})
    assert dono.delete(f"/contatos/{ana}").status_code == 204
    assert dono.get("/contatos").json()["itens"] == []  # HU07: some da lista
    assert dono.get(f"/objetos/{abbey}/historico").json()["itens"][0]["contato"] == "Contato removido"


def test_historico_com_nao_devolucao_renovacao_e_estados(dono, hoje):
    bruno = novo_contato(dono, "Bruno Lima")
    fifa = novo_objeto(dono, "FIFA 23", categoria="Video game", estado="Ótimo")
    abbey = novo_objeto(dono, "Abbey Road", categoria="CD", estado="Ótimo")
    e1 = emprestar(dono, fifa, bruno, "2026-11-02", 8)
    dono.post(f"/emprestimos/{e1}/nao-devolucao", json={"motivo": "Bruno perdeu o jogo na mudança"})
    item = dono.get(f"/objetos/{fifa}/historico").json()["itens"][0]
    assert (item["situacao"], item["motivo_nao_devolucao"], item["houve_atraso"]) == (
        "Não devolvido", "Bruno perdeu o jogo na mudança", "Não devolvido")  # HU14, RN53
    assert item["data_encerramento"] == "2026-11-10"

    e2 = emprestar(dono, abbey, bruno, "2026-11-02", 15)
    dono.post(f"/emprestimos/{e2}/renovacoes", json={"dias_adicionais": 5})
    hoje("2026-11-20")
    dono.post(f"/emprestimos/{e2}/devolucao", json={"estado_conservacao_retorno": "Regular"})
    item = dono.get(f"/objetos/{abbey}/historico").json()["itens"][0]
    assert (item["estado_saida"], item["estado_retorno"]) == ("Ótimo", "Regular")  # seção 9: os dois estados
    assert item["data_limite"] == "2026-11-22"  # data limite final, com a renovação
    assert item["renovacoes"][0]["texto"] == "02/11/2026: +5 (17/11/2026 → 22/11/2026)"
    assert (item["tempo_emprestado"], item["houve_atraso"]) == (18, "Não")


def test_pontos_facultativos_pela_api(dono, hoje):
    pontos = dono.get("/configuracoes/pontos-facultativos").json()["pontos"]
    assert [p["rotulo"] for p in pontos] == ["Carnaval (segunda e terça)", "Quarta-feira de Cinzas", "Corpus Christi"]  # só os 3 (RN57)
    hoje("2026-02-06")
    emp = emprestar(dono, novo_objeto(dono, "Dom Casmurro"), novo_contato(dono, "Ana Souza"), "2026-02-06", 7)  # limite 13/02
    hoje("2026-02-14")
    dono.put("/configuracoes/pontos-facultativos", json={"carnaval": False, "cinzas": False, "corpus_christi": True})
    assert dono.get(f"/emprestimos/{emp}").json()["texto_prazo"] == "Prazo venceu em 13/02/2026; devolução sem atraso até 16/02/2026"
    dono.put("/configuracoes/pontos-facultativos", json={"carnaval": True, "cinzas": True, "corpus_christi": True})
    assert dono.get(f"/emprestimos/{emp}").json()["texto_prazo"] == "Prazo venceu em 13/02/2026; devolução sem atraso até 19/02/2026"


def test_admin_respeita_rn20_na_conta_do_dono(dono, criar_conta, hoje):
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    admin = entrar_api("admin", "admin123")
    bruno = novo_contato(dono, "Bruno Lima")
    emprestar(dono, novo_objeto(dono, "FIFA 23", categoria="Video game"), bruno, "2026-11-02", 5)
    dom = novo_objeto(dono, "Dom Casmurro")
    hoje("2026-11-12")
    resposta = admin.post(f"/emprestimos?conta={dono.conta_id}", json={"objeto_id": dom, "contato_id": bruno, "prazo_dias": 7})
    assert erro(resposta) == "Bruno Lima tem empréstimo atrasado e não pode receber novos empréstimos"  # HU20


def test_excluir_desmarcado_para_o_dono_mas_nao_para_o_admin(dono, criar_conta, banco):
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    admin = entrar_api("admin", "admin123")
    mudar_permissao(banco, dono.comunidade_id, "objetos", excluir=False)  # papel Membro
    abbey = novo_objeto(dono, "Abbey Road", categoria="CD")
    assert erro(dono.delete(f"/objetos/{abbey}"), 403) == "Você não tem permissão para esta ação"
    assert len(dono.get("/objetos").json()["itens"]) == 1  # continua cadastrado
    assert admin.delete(f"/objetos/{abbey}?conta={dono.conta_id}").status_code == 204


def test_categoria_ferramentas(dono):
    """RN07 — Ferramentas entra na lista, antes de Outros."""
    novo_objeto(dono, "Furadeira", categoria="Ferramentas")
    lista = dono.get("/objetos?categoria=Ferramentas").json()
    assert [o["nome"] for o in lista["itens"]] == ["Furadeira"]
    assert lista["categorias"] == ["CD", "DVD/Blu-ray", "Video game", "Livro", "Jogo de tabuleiro", "Ferramentas", "Outros"]
