"""HU41 — Dados pessoais da conta (RN141 nome completo e apelido, RN143 CPF) e RN142 (nome do
contato ligado nas telas do dono). O dono nunca recebe e-mail, telefone nem CPF da conta ligada."""

import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.nucleo.validacoes import normalizar_cpf, validar_apelido, validar_cpf, validar_nome_completo
from conftest import entrar_api, na_comunidade
from test_acervo import emprestar, novo_contato, novo_objeto

cliente = TestClient(app)
SENHA = "senha-forte-10"
CPF_VALIDO = "529.982.247-25"
CPF_DIGITOS = "52998224725"
OUTRO_CPF = "111.444.777-35"
TEL_CONTA_ANA = "5511912345678"
MSG_NOME = "Informe o nome completo"
MSG_NOME_TAMANHO = "O nome completo deve ter entre 3 e 100 caracteres"
MSG_APELIDO = "O apelido deve ter até 30 caracteres"
MSG_CPF = "CPF inválido"
MSG_CPF_USADO = "Este CPF já está em uso por outra conta"


def patch(api, **corpo):
    return api.cliente.patch("/auth/eu", json=corpo, headers={"Authorization": api.headers["Authorization"]})


# --- validação do CPF (sem banco) ------------------------------------------------------------------


@pytest.mark.parametrize("cpf", ["529.982.247-25", "52998224725", " 529.982.247-25 ", "111.444.777-35", "123.456.789-09"])
def test_cpf_valido(cpf):
    assert validar_cpf(cpf) == []
    assert normalizar_cpf(cpf) == "".join(c for c in cpf if c.isdigit())


@pytest.mark.parametrize(
    "cpf",
    ["529.982.247-24", "52998224715", "111.111.111-11", "00000000000", "1234567890", "123456789012", "abc.def.ghi-jk",
     "529-982-247.25", "529 982 247 25"],
)
def test_cpf_invalido(cpf):
    assert validar_cpf(cpf) == [MSG_CPF]
    assert normalizar_cpf(cpf) is None


@pytest.mark.parametrize("vazio", [None, "", "   "])
def test_cpf_vazio_passa(vazio):
    assert validar_cpf(vazio) == []
    assert normalizar_cpf(vazio) is None


def test_nome_completo_e_apelido():
    assert validar_nome_completo(None) == validar_nome_completo("   ") == [MSG_NOME]
    assert validar_nome_completo(" ab ") == [MSG_NOME_TAMANHO]
    assert validar_nome_completo("a" * 101) == [MSG_NOME_TAMANHO]
    assert validar_nome_completo("  " + "a" * 100 + "  ") == validar_nome_completo("Ana") == []
    assert validar_apelido("a" * 31) == [MSG_APELIDO]
    assert validar_apelido("  " + "a" * 30 + "  ") == validar_apelido("") == validar_apelido(None) == []


# --- criar conta ---------------------------------------------------------------------------------


@pytest.fixture
def criar(comunidade):
    def _criar(**mudancas):
        corpo = {
            "email": "victor@exemplo.com", "username": "victor", "nome_completo": "Victor Dantas",
            "senha": SENHA, "confirmacao_senha": SENHA, "modo": "pessoal", **mudancas,
        }
        return cliente.post("/auth/criar-conta", json={k: v for k, v in corpo.items() if v is not ...})

    return _criar


def sessao(login="victor"):
    return cliente.post("/auth/entrar", json={"login": login, "senha": SENHA}).json()["conta"]


def test_criar_conta_grava_os_dados_pessoais(criar):
    resposta = criar(nome_completo="  Victor  Dantas  ", apelido=" Vito ", cpf=CPF_VALIDO)
    assert resposta.status_code == 201, resposta.json()
    conta = sessao()
    assert (conta["nome_completo"], conta["apelido"], conta["cpf"]) == ("Victor  Dantas", "Vito", CPF_DIGITOS)


def test_criar_conta_apelido_e_cpf_vazios_viram_null(criar):
    """A tela manda apelido e CPF sempre, como '' quando não preenchidos."""
    resposta = criar(apelido="", cpf="")
    assert resposta.status_code == 201, resposta.json()
    conta = sessao()
    assert (conta["nome_completo"], conta["apelido"], conta["cpf"]) == ("Victor Dantas", None, None)


def test_criar_conta_apelido_e_cpf_so_espacos_viram_null(criar):
    assert criar(apelido="   ", cpf="  ").status_code == 201
    conta = sessao()
    assert (conta["apelido"], conta["cpf"]) == (None, None)


@pytest.mark.parametrize("modo", ["pessoal", "comunidade", "convite"])
@pytest.mark.parametrize("nome", [..., None, "", "   "])
def test_nome_completo_obrigatorio_nos_tres_modos(criar, comunidade, modo, nome):
    extras = {"comunidade_id": str(comunidade["id"])} if modo == "comunidade" else {}
    if modo == "convite":
        extras = {"codigo_convite": "AAAA-AAAA"}
    resposta = criar(modo=modo, nome_completo=nome, **extras)
    assert resposta.status_code == 422
    esperado = [MSG_NOME] + (["Código de convite inválido ou expirado"] if modo == "convite" else [])
    assert resposta.json()["erros"] == esperado


def test_erros_na_ordem_do_formulario(criar):
    resposta = criar(
        email="sem-arroba", username="v", nome_completo="ab", apelido="a" * 31, cpf="123.456.789-00",
        senha="curta", confirmacao_senha="outra", modo="comunidade", comunidade_id="",
    )
    assert resposta.status_code == 422
    assert resposta.json()["erros"] == [
        "E-mail inválido",
        "O nome de usuário deve ter de 3 a 30 caracteres: letras sem acento, números, ponto, hífen ou sublinhado",
        MSG_NOME_TAMANHO,
        MSG_APELIDO,
        MSG_CPF,
        "A senha deve ter pelo menos 8 caracteres",
        "As senhas não conferem",
        "Escolha a comunidade",
    ]


def test_nome_completo_longo(criar):
    assert criar(nome_completo="a" * 101).json()["erros"] == [MSG_NOME_TAMANHO]
    assert criar(nome_completo="a" * 100).status_code == 201


def test_cpf_repetido_409_junto_com_email(criar):
    assert criar(cpf=CPF_VALIDO).status_code == 201
    resposta = criar(username="outro", cpf=CPF_DIGITOS)  # mesmo CPF sem pontuação
    assert resposta.status_code == 409
    assert resposta.json()["erros"] == ["Já existe uma conta com este e-mail", MSG_CPF_USADO]
    so_cpf = criar(email="outro@exemplo.com", username="outro", cpf=CPF_VALIDO)
    assert (so_cpf.status_code, so_cpf.json()["erros"]) == (409, [MSG_CPF_USADO])
    # CPF vazio não conta como repetido
    assert criar(email="b@exemplo.com", username="bia", cpf="").status_code == 201
    assert criar(email="c@exemplo.com", username="caio", cpf="").status_code == 201


def test_cpf_invalido_nao_vira_409(criar):
    assert criar(cpf=CPF_VALIDO).status_code == 201
    resposta = criar(cpf="111.111.111-11")
    assert (resposta.status_code, resposta.json()["erros"]) == (422, [MSG_CPF])


def test_plataforma_post_contas_nao_ganha_campos(criar_conta, comunidade):
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    ti = entrar_api("admin", "admin123")
    corpo = {"email": "n@exemplo.com", "username": "nova", "senha": SENHA, "comunidade_id": str(comunidade["id"]),
             "papel": "Membro"}
    assert ti.post("/contas", json={**corpo, "nome_completo": "Nova Conta"}).status_code == 422  # Dados inválidos
    resposta = ti.post("/contas", json=corpo)
    assert resposta.status_code == 201, resposta.json()
    assert "nome_completo" not in resposta.json() and "cpf" not in resposta.json()
    assert (sessao("nova")["nome_completo"], sessao("nova")["cpf"]) == (None, None)


# --- PATCH /auth/eu ------------------------------------------------------------------------------


def test_sessao_traz_os_campos_vazios_em_conta_antiga(dono):
    eu = dono.get("/auth/eu").json()
    assert (eu["nome_completo"], eu["apelido"], eu["cpf"]) == (None, None, None)


def test_salvar_dados_pessoais(dono):
    resposta = patch(dono, nome_completo="  Victor Dantas ", apelido=" Vito ", cpf=CPF_VALIDO)
    assert resposta.status_code == 200, resposta.json()
    corpo = resposta.json()
    assert (corpo["nome_completo"], corpo["apelido"], corpo["cpf"]) == ("Victor Dantas", "Vito", CPF_DIGITOS)
    assert corpo["username"] == "victor" and corpo["comunidades"]
    eu = dono.get("/auth/eu").json()
    assert (eu["nome_completo"], eu["apelido"], eu["cpf"]) == ("Victor Dantas", "Vito", CPF_DIGITOS)


def test_so_os_campos_enviados_mudam(dono):
    patch(dono, nome_completo="Victor Dantas", apelido="Vito", cpf=CPF_VALIDO, telefone="11987654321")
    corpo = patch(dono, apelido="Vic").json()
    assert (corpo["nome_completo"], corpo["apelido"], corpo["cpf"], corpo["telefone"]) == (
        "Victor Dantas", "Vic", CPF_DIGITOS, "5511987654321")
    corpo = patch(dono, telefone="11912345678").json()
    assert (corpo["nome_completo"], corpo["apelido"], corpo["cpf"]) == ("Victor Dantas", "Vic", CPF_DIGITOS)


def test_reenviar_os_mesmos_dados_nao_da_409(dono):
    """A tela manda os 3 campos juntos, mesmo sem mudança: o próprio CPF não conta como repetido."""
    assert patch(dono, nome_completo="Victor Dantas", apelido="", cpf=CPF_VALIDO).status_code == 200
    assert patch(dono, nome_completo="Victor Dantas", apelido="", cpf=CPF_DIGITOS).status_code == 200


def test_apelido_e_cpf_vazios_apagam(dono):
    patch(dono, nome_completo="Victor Dantas", apelido="Vito", cpf=CPF_VALIDO)
    corpo = patch(dono, apelido="  ", cpf="").json()
    assert (corpo["nome_completo"], corpo["apelido"], corpo["cpf"]) == ("Victor Dantas", None, None)
    corpo = patch(dono, apelido=None, cpf=None).json()
    assert (corpo["apelido"], corpo["cpf"]) == (None, None)


@pytest.mark.parametrize("nome", ["", "   ", None])
def test_nome_completo_nao_pode_ser_apagado(dono, nome):
    patch(dono, nome_completo="Victor Dantas")
    resposta = patch(dono, nome_completo=nome)
    assert (resposta.status_code, resposta.json()["erros"]) == (422, [MSG_NOME])
    assert dono.get("/auth/eu").json()["nome_completo"] == "Victor Dantas"


def test_erros_juntos_com_os_do_telefone(dono):
    resposta = patch(dono, nome_completo="ab", apelido="a" * 31, cpf="123", telefone="123", avisos_whatsapp=True)
    assert resposta.status_code == 422
    assert resposta.json()["erros"] == [MSG_NOME_TAMANHO, MSG_APELIDO, MSG_CPF, "Telefone inválido"]
    eu = dono.get("/auth/eu").json()
    assert (eu["nome_completo"], eu["apelido"], eu["cpf"], eu["telefone"]) == (None, None, None, None)


def test_cpf_de_outra_conta_409(dono, criar_conta):
    criar_conta("ana@exemplo.com", "ana", SENHA)
    ana = entrar_api("ana", SENHA)
    assert patch(ana, cpf=OUTRO_CPF).status_code == 200
    resposta = patch(dono, cpf="11144477735")
    assert (resposta.status_code, resposta.json()) == (409, {"detail": MSG_CPF_USADO, "erros": [MSG_CPF_USADO]})
    assert dono.get("/auth/eu").json()["cpf"] is None


def test_cpf_e_telefone_de_outra_conta_409_juntos(dono, criar_conta):
    criar_conta("ana@exemplo.com", "ana", SENHA)
    ana = entrar_api("ana", SENHA)
    patch(ana, cpf=OUTRO_CPF, telefone="11912345678")
    resposta = patch(dono, cpf=OUTRO_CPF, telefone="11912345678")
    assert resposta.status_code == 409
    assert resposta.json()["erros"] == [MSG_CPF_USADO, "Este telefone já está em uso por outra conta"]


def test_campo_desconhecido_422(dono):
    assert patch(dono, username="outro").json()["detail"] == "Dados inválidos"


# --- RN142: nome do contato ligado nas telas do dono ------------------------------------------------


@pytest.fixture
def ana(criar_conta, dono):
    conta = criar_conta("ana@exemplo.com", "ana", SENHA)
    api = entrar_api("ana", SENHA)
    api.conta_id = str(conta["id"])
    return api


@pytest.fixture
def cena(dono, ana):
    """Victor cadastrou "Ana" (com o e-mail e o telefone que ele sabe), emprestou um livro e ela ligou a
    conta pelo código. A conta da Ana tem e-mail, telefone e CPF próprios."""
    contato = novo_contato(dono, "Ana", telefone="(21) 99999-0000", email="ana.do.victor@exemplo.com")
    livro = novo_objeto(dono, "Dom Casmurro")
    emprestimo = emprestar(dono, livro, contato, "2026-10-01", 5)  # atrasado em 02/11/2026
    assert patch(ana, telefone="11912345678", cpf=CPF_VALIDO).status_code == 200
    codigo = dono.post(f"/contatos/{contato}/convite").json()["codigo"]
    assert ana.post("/peguei-emprestado/ligacoes", json={"codigo": codigo}).status_code == 200
    return {"contato": contato, "livro": livro, "emprestimo": emprestimo}


def nome_na_lista(dono, contato_id):
    return next(c for c in dono.get("/contatos").json()["itens"] if c["id"] == contato_id)


def test_conta_ligada_sem_nome_completo_mantem_o_nome_do_dono(dono, ana, cena):
    item = dono.get(f"/contatos/{cena['contato']}").json()
    assert (item["nome"], item["nome_cadastrado"], item["nome_completo"]) == ("Ana", "Ana", None)
    patch(ana, apelido="Aninha")  # apelido sem nome completo não vale
    assert dono.get(f"/contatos/{cena['contato']}").json()["nome"] == "Ana"
    emp = dono.get(f"/emprestimos/{cena['emprestimo']}").json()
    assert emp["contato"] == {"id": cena["contato"], "nome": "Ana", "nome_cadastrado": "Ana", "nome_completo": None}


def test_contato_mostra_o_apelido_da_conta(dono, ana, cena):
    patch(ana, nome_completo="Ana Fulana de Tal", apelido="Aninha")
    item = dono.get(f"/contatos/{cena['contato']}").json()
    assert (item["nome"], item["nome_cadastrado"], item["nome_completo"]) == ("Aninha", "Ana", "Ana Fulana de Tal")
    # e-mail, telefone e observação continuam os do dono
    assert (item["email"], item["telefone"]) == ("ana.do.victor@exemplo.com", "(21) 99999-0000")
    assert nome_na_lista(dono, cena["contato"])["nome"] == "Aninha"
    assert 'Excluir o contato "Aninha"' in item["aviso_exclusao"]


def test_sem_apelido_usa_a_primeira_palavra(dono, ana, cena):
    patch(ana, nome_completo="  Ana   Fulana de Tal ")
    item = dono.get(f"/contatos/{cena['contato']}").json()
    assert (item["nome"], item["nome_completo"]) == ("Ana", "Ana   Fulana de Tal")
    patch(ana, nome_completo="Mariana Souza")
    assert dono.get(f"/contatos/{cena['contato']}").json()["nome"] == "Mariana"


def test_editar_contato_grava_o_nome_do_dono(dono, ana, cena):
    patch(ana, nome_completo="Ana Fulana de Tal", apelido="Aninha")
    resposta = dono.put(f"/contatos/{cena['contato']}", json={"nome": "Ana do prédio", "telefone": "(21) 99999-0000"})
    assert resposta.status_code == 200, resposta.json()
    corpo = resposta.json()
    assert (corpo["nome"], corpo["nome_cadastrado"], corpo["nome_completo"]) == ("Aninha", "Ana do prédio", "Ana Fulana de Tal")


def test_desfazer_ligacao_volta_o_nome_do_dono(dono, ana, cena):
    patch(ana, nome_completo="Ana Fulana de Tal", apelido="Aninha")
    assert dono.delete(f"/contatos/{cena['contato']}/ligacao").status_code == 204
    item = dono.get(f"/contatos/{cena['contato']}").json()
    assert (item["nome"], item["nome_cadastrado"], item["nome_completo"]) == ("Ana", "Ana", None)
    assert dono.get(f"/emprestimos/{cena['emprestimo']}").json()["contato"]["nome"] == "Ana"


def test_contato_nao_ligado_nao_muda(dono, ana, cena):
    """Empréstimo avulso: outro contato do dono, com o mesmo nome, não é a conta da Ana."""
    patch(ana, nome_completo="Ana Fulana de Tal", apelido="Aninha")
    outro = novo_contato(dono, "Ana")
    item = dono.get(f"/contatos/{outro}").json()
    assert (item["nome"], item["nome_cadastrado"], item["nome_completo"]) == ("Ana", "Ana", None)


def test_lista_ordenada_pelo_nome_exibido(dono, ana, cena):
    novo_contato(dono, "Bruno")
    novo_contato(dono, "Zeca")
    patch(ana, nome_completo="Ana Fulana de Tal", apelido="Xuxa")
    assert [c["nome"] for c in dono.get("/contatos").json()["itens"]] == ["Bruno", "Xuxa", "Zeca"]
    assert [c["nome"] for c in dono.get("/emprestimos/opcoes").json()["contatos"]] == ["Bruno", "Xuxa", "Zeca"]


def test_emprestimos_painel_historico_e_status(dono, ana, cena):
    patch(ana, nome_completo="Ana Fulana de Tal", apelido="Aninha")
    emp = dono.get(f"/emprestimos/{cena['emprestimo']}").json()
    assert emp["contato"] == {
        "id": cena["contato"], "nome": "Aninha", "nome_cadastrado": "Ana", "nome_completo": "Ana Fulana de Tal"}
    assert "Dom Casmurro para Aninha?" in emp["confirmacao_cancelamento"]
    item = dono.get("/emprestimos").json()["itens"][0]
    assert item["contato"]["nome"] == "Aninha"
    painel = dono.get("/painel").json()
    assert painel["atrasados"]["itens"][0]["texto"].startswith("Dom Casmurro com Aninha está atrasado")
    assert painel["atrasados"]["itens"][0]["contato"] == "Aninha"
    historico = dono.get(f"/objetos/{cena['livro']}/historico").json()
    assert historico["itens"][0]["contato"] == "Aninha"
    objeto = dono.get(f"/objetos/{cena['livro']}").json()
    assert objeto["status_texto"].startswith("Emprestado — com Aninha até")
    lista = dono.get("/objetos").json()["itens"][0]
    assert lista["status_texto"].startswith("Emprestado — com Aninha até")


def test_contato_bloqueado_usa_o_nome_exibido(dono, ana, cena):
    patch(ana, nome_completo="Ana Fulana de Tal", apelido="Aninha")
    opcao = dono.get("/emprestimos/opcoes").json()["contatos"][0]
    assert (opcao["nome"], opcao["bloqueado"]) == ("Aninha", True)
    assert opcao["mensagem"] == "Aninha tem empréstimo atrasado e não pode receber novos empréstimos"
    outro_livro = novo_objeto(dono, "Memórias Póstumas")
    resposta = dono.post("/emprestimos", json={"objeto_id": outro_livro, "contato_id": cena["contato"], "prazo_dias": 5})
    assert resposta.json()["erros"] == ["Aninha tem empréstimo atrasado e não pode receber novos empréstimos"]


def test_contato_removido_no_emprestimo(dono, ana, cena):
    dono.post(f"/emprestimos/{cena['emprestimo']}/devolucao", json={"estado_conservacao_retorno": "Bom"})
    assert dono.delete(f"/contatos/{cena['contato']}").status_code == 204
    emp = dono.get(f"/emprestimos/{cena['emprestimo']}").json()
    assert emp["contato"] == {"id": None, "nome": "Contato removido", "nome_cadastrado": None, "nome_completo": None}


def test_dono_nunca_recebe_email_telefone_nem_cpf_da_conta_ligada(dono, ana, cena, criar_conta):
    patch(ana, nome_completo="Ana Fulana de Tal", apelido="Aninha")
    respostas = [
        dono.get("/contatos"), dono.get(f"/contatos/{cena['contato']}"), dono.get("/emprestimos"),
        dono.get(f"/emprestimos/{cena['emprestimo']}"), dono.get("/emprestimos/opcoes"), dono.get("/painel"),
        dono.get("/objetos"), dono.get(f"/objetos/{cena['livro']}"), dono.get(f"/objetos/{cena['livro']}/historico"),
        dono.put(f"/contatos/{cena['contato']}", json={"nome": "Ana", "telefone": "(21) 99999-0000"}),
        dono.post(f"/emprestimos/{cena['emprestimo']}/renovacoes", json={"dias_adicionais": 1}),
    ]
    # e também o administrador da comunidade, trabalhando na conta do dono
    criar_conta("adm@exemplo.com", "adm", SENHA, perfil="Administrador")
    adm = entrar_api("adm", SENHA, dono.comunidade_id)
    respostas += [adm.get("/contatos"), adm.get(f"/contatos/{cena['contato']}"), adm.get("/emprestimos")]
    for resposta in respostas:
        texto = json.dumps(resposta.json(), ensure_ascii=False)
        assert "Aninha" in texto or resposta.json().get("erros")  # o nome da conta aparece
        for privado in ("ana@exemplo.com", TEL_CONTA_ANA, "912345678", CPF_DIGITOS, "529.982"):
            assert privado not in texto, (resposta.url, privado)


def test_contato_de_outra_comunidade_nao_muda(dono, ana, cena, banco):
    """A ligação vale só para o contato ligado: o contato "Ana" de Victor em outra comunidade, sem
    ligação, continua com o nome dele."""
    patch(ana, nome_completo="Ana Fulana de Tal", apelido="Aninha")
    with banco, banco.cursor() as cur:
        cur.execute("INSERT INTO comunidade (nome) VALUES ('Outra comunidade') RETURNING id")
        outra = cur.fetchone()["id"]
        cur.execute("SELECT criar_permissoes_padrao(%s)", (outra,))
        cur.execute(
            "INSERT INTO participacao (conta_id, comunidade_id, papel, situacao) VALUES (%s, %s, 'Membro', 'Aprovada')",
            (dono.conta_id, outra),
        )
    na_outra = entrar_api("victor", SENHA, outra)
    contato = novo_contato(na_outra, "Ana")
    assert na_outra.get(f"/contatos/{contato}").json()["nome"] == "Ana"
    assert [c["nome"] for c in na_outra.get("/contatos").json()["itens"]] == ["Ana"]
    assert dono.get(f"/contatos/{cena['contato']}").json()["nome"] == "Aninha"


def test_peguei_emprestado_nao_muda(dono, ana, cena):
    """RN88: quem pegou não vê o nome que o dono deu ao contato, nem o próprio nome por lá."""
    patch(ana, nome_completo="Ana Fulana de Tal", apelido="Aninha")
    area = ana.get("/peguei-emprestado").json()
    texto = json.dumps(area, ensure_ascii=False)
    assert "Aninha" not in texto and '"Ana"' not in texto
    assert area["em_aberto"]["itens"][0]["dono"]["username"] == "victor"


# --- WhatsApp: avisos ao dono usam o nome exibido; os de quem pegou não mudam ------------------------


def mensagens_para(banco, telefone):
    with banco, banco.cursor() as cur:
        cur.execute("SELECT texto FROM mensagem_whatsapp WHERE telefone = %s ORDER BY criada_em, id", (telefone,))
        return [m["texto"] for m in cur.fetchall()]


def test_aviso_ao_dono_usa_o_nome_exibido(dono, ana, cena, banco, monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "simulador")
    assert patch(dono, telefone="11987654321", avisos_whatsapp=True).status_code == 200
    assert patch(ana, nome_completo="Ana Fulana de Tal", apelido="Aninha", avisos_whatsapp=True).status_code == 200
    dono.post(f"/emprestimos/{cena['emprestimo']}/devolucao", json={"estado_conservacao_retorno": "Bom"})
    livro = novo_objeto(dono, "Memórias Póstumas")
    emprestar(dono, livro, cena["contato"], "2026-11-02", 10)
    ao_dono = mensagens_para(banco, "5511987654321")
    assert ao_dono and ao_dono[-1].startswith("Empréstimo registrado: Memórias Póstumas com Aninha, até 12/11/2026.")
    a_ana = mensagens_para(banco, TEL_CONTA_ANA)
    assert a_ana[-1].startswith("victor registrou no Empresta Aí que te emprestou Memórias Póstumas.")
    assert all("Aninha" not in m and "Ana Fulana" not in m for m in a_ana)
