"""Uso pessoal: o dono controla os próprios empréstimos sem entrar em nenhuma comunidade. Por baixo é
uma comunidade `pessoal` de uma conta só (administradora), que na tela se chama "Uso pessoal"."""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from conftest import entrar_api
from test_acervo import emprestar, erro, novo_contato, novo_objeto

cliente = TestClient(app)
SENHA = "senha-forte-10"
BASE = {"email": "victor@exemplo.com", "username": "victor", "nome_completo": "Victor Dantas", "senha": SENHA, "confirmacao_senha": SENHA}
INVALIDO = "Código de convite inválido ou expirado"


def criar(**campos):
    return cliente.post("/auth/criar-conta", json={**BASE, **campos})


def entrar(login="victor"):
    return cliente.post("/auth/entrar", json={"login": login, "senha": SENHA})


def logado(login="victor"):
    """Cliente com o token (sem X-Comunidade)."""
    token = entrar(login).json()["access_token"]
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def nova_comunidade(banco, nome):
    with banco, banco.cursor() as cur:
        cur.execute("INSERT INTO comunidade (nome) VALUES (%s) RETURNING id, nome", (nome,))
        linha = cur.fetchone()
        cur.execute("SELECT criar_permissoes_padrao(%s)", (linha["id"],))
    return linha


def aprovar(banco, conta_id, comunidade_id, papel="Membro"):
    with banco, banco.cursor() as cur:
        cur.execute(
            "INSERT INTO participacao (conta_id, comunidade_id, papel, situacao) VALUES (%s, %s, %s, 'Aprovada')",
            (conta_id, comunidade_id, papel),
        )


# --- criar conta: modo pessoal ------------------------------------------------------------------


def test_criar_conta_pessoal(banco):
    resposta = criar(modo="pessoal")
    assert resposta.status_code == 201, resposta.json()
    corpo = resposta.json()
    assert corpo == {
        "id": corpo["id"], "email": "victor@exemplo.com", "username": "victor", "modo": "pessoal",
        "comunidade": {"id": corpo["comunidade"]["id"], "nome": "Uso pessoal"},
    }
    with banco, banco.cursor() as cur:
        cur.execute("SELECT nome, pessoal, dono_pessoal_id, ativa FROM comunidade WHERE id = %s", (corpo["comunidade"]["id"],))
        c = cur.fetchone()
        assert (c["nome"], c["pessoal"], str(c["dono_pessoal_id"]), c["ativa"]) == ("Uso pessoal de victor", True, corpo["id"], True)
        cur.execute("SELECT papel::text AS papel, situacao::text AS situacao FROM participacao WHERE conta_id = %s", (corpo["id"],))
        assert cur.fetchall() == [{"papel": "Administrador", "situacao": "Aprovada"}]
        cur.execute("SELECT set_config('app.comunidade_id', %s, true)", (corpo["comunidade"]["id"],))
        cur.execute("SELECT count(*) AS n FROM permissao_papel")
        assert cur.fetchone()["n"] == 10  # 2 papéis x 5 módulos


def test_pessoal_entra_e_ve_so_o_uso_pessoal(banco):
    criar(modo="pessoal")
    sessao = entrar().json()["conta"]
    assert len(sessao["comunidades"]) == 1
    c = sessao["comunidades"][0]
    assert (c["nome"], c["papel"], c["pessoal"], c["convidado"]) == ("Uso pessoal", "Administrador", True, False)
    assert c["modulos"] == ["objetos", "contatos", "emprestimos", "pontos_facultativos", "peguei_emprestado"]
    assert sessao["pendentes"] == []


def test_pessoal_ignora_comunidade_id_e_codigo(banco, comunidade):
    resposta = criar(modo="pessoal", comunidade_id="lixo", codigo_convite="ZZZZ-ZZZZ")
    assert resposta.status_code == 201, resposta.json()


def test_pessoal_erros_juntos_e_duplicados(banco):
    resposta = criar(modo="pessoal", email="x", senha="curta", confirmacao_senha="outra")
    assert resposta.status_code == 422
    assert len(resposta.json()["erros"]) >= 3
    assert criar(modo="pessoal").status_code == 201
    assert erro(criar(modo="pessoal", email="outro@exemplo.com"), 409) == "Já existe uma conta com este nome de usuário"


def test_modo_invalido_e_campos_antigos(banco):
    for mudanca in ({"modo": "outro"}, {"modo": None}, {"modo": 3}, {"tipo": "Dono"}, {"perfil": "Dono"}):
        resposta = criar(**mudanca)
        assert (resposta.status_code, resposta.json()["detail"]) == (422, "Dados inválidos"), mudanca


def test_modo_comunidade_continua_o_padrao(banco, comunidade):
    resposta = criar(comunidade_id=str(comunidade["id"]))
    assert resposta.status_code == 201
    assert "modo" not in resposta.json() and "dono" not in resposta.json()
    assert erro(entrar(), 401) == "Seu cadastro ainda está aguardando aprovação"
    assert erro(criar(modo="comunidade", email="b@exemplo.com", username="bia"), 422) == "Escolha a comunidade"


# --- criar conta: modo convite --------------------------------------------------------------------


def dono_com_convite(criar_conta, hoje, nome="Ana Souza"):
    criar_conta("dono@exemplo.com", "dono", SENHA)
    dono = entrar_api("dono", SENHA)
    contato = novo_contato(dono, nome)
    return dono, contato, dono.post(f"/contatos/{contato}/convite").json()["codigo"]


def test_criar_conta_com_convite_liga_e_entra_como_convidado(criar_conta, hoje, comunidade):
    dono, contato, codigo = dono_com_convite(criar_conta, hoje)
    resposta = criar(modo="convite", codigo_convite=codigo.lower().replace("-", " "))
    assert resposta.status_code == 201, resposta.json()
    corpo = resposta.json()
    assert corpo == {
        "id": corpo["id"], "email": "victor@exemplo.com", "username": "victor", "modo": "convite",
        "comunidade": {"id": str(comunidade["id"]), "nome": "Comunidade teste"}, "dono": {"username": "dono"},
    }
    sessao = entrar().json()["conta"]
    assert [(c["nome"], c["papel"], c["convidado"], c["modulos"]) for c in sessao["comunidades"]] == [
        ("Comunidade teste", "Convidado", True, ["peguei_emprestado"])
    ]
    assert dono.get(f"/contatos/{contato}").json()["usa_o_sistema"] is True


def test_convite_invalido_junto_com_os_outros_erros(criar_conta, hoje):
    dono_com_convite(criar_conta, hoje)
    resposta = criar(modo="convite", codigo_convite="ZZZZ-ZZZZ", email="x", confirmacao_senha="outra")
    assert resposta.status_code == 422
    assert INVALIDO in resposta.json()["erros"] and "As senhas não conferem" in resposta.json()["erros"]
    assert len(resposta.json()["erros"]) == 3
    assert erro(criar(modo="convite"), 422) == "Informe o código do convite"
    assert criar(modo="convite", codigo_convite="  ").status_code == 422


def test_convite_nao_e_gasto_se_a_conta_nao_for_criada(criar_conta, hoje):
    dono, contato, codigo = dono_com_convite(criar_conta, hoje)
    assert criar(modo="convite", codigo_convite=codigo, confirmacao_senha="outra").status_code == 422
    assert criar(modo="convite", codigo_convite=codigo, email="dono@exemplo.com", username="outro").status_code == 409
    assert dono.get(f"/contatos/{contato}").json()["convite"]["codigo"] == codigo
    assert criar(modo="convite", codigo_convite=codigo).status_code == 201
    assert erro(criar(modo="convite", codigo_convite=codigo, email="b@exemplo.com", username="bia")) == INVALIDO  # uso único


def test_convite_vencido(criar_conta, hoje):
    dono, contato, codigo = dono_com_convite(criar_conta, hoje)
    hoje("2026-11-10")
    assert erro(criar(modo="convite", codigo_convite=codigo)) == INVALIDO


def test_convite_limite_de_tentativas_por_ip(criar_conta, hoje):
    dono, contato, codigo = dono_com_convite(criar_conta, hoje)
    for _ in range(10):
        assert erro(criar(modo="convite", codigo_convite="AAAA-AAAA")) == INVALIDO
    assert erro(criar(modo="convite", codigo_convite=codigo), 429) == "Muitas tentativas. Tente novamente mais tarde"
    hoje("2026-11-02", "13:01")
    assert criar(modo="convite", codigo_convite=codigo).status_code == 201


def test_convite_no_uso_pessoal_do_dono(banco, hoje):
    dono_id = criar(modo="pessoal", email="d@exemplo.com", username="dona").json()["id"]
    dono = entrar_api("dona", SENHA)
    codigo = dono.post(f"/contatos/{novo_contato(dono, 'Ana')}/convite").json()["codigo"]
    corpo = criar(modo="convite", codigo_convite=codigo).json()
    assert corpo["comunidade"]["nome"] == "Empréstimos de dona"  # nome como na sessão do convidado
    assert corpo["dono"] == {"username": "dona"}
    assert dono_id != corpo["id"]
    assert entrar().json()["conta"]["comunidades"][0]["nome"] == "Empréstimos de dona"


# --- POST /uso-pessoal -------------------------------------------------------------------------------


def test_uso_pessoal_e_idempotente(criar_conta, comunidade):
    criar_conta("victor@exemplo.com", "victor", SENHA)
    c, cab = logado()
    primeira = c.post("/uso-pessoal", headers=cab)
    assert primeira.status_code == 201, primeira.json()
    comunidade_pessoal = primeira.json()["comunidade"]
    assert comunidade_pessoal["nome"] == "Uso pessoal"
    segunda = c.post("/uso-pessoal", headers=cab)
    assert (segunda.status_code, segunda.json()) == (200, primeira.json())
    sessao = entrar().json()["conta"]["comunidades"]
    assert [(x["nome"], x["pessoal"]) for x in sessao] == [("Uso pessoal", True), ("Comunidade teste", False)]


def test_uso_pessoal_exige_login_e_serve_a_conta_sem_comunidade(banco):
    assert cliente.post("/uso-pessoal").status_code == 401
    with banco, banco.cursor() as cur:
        cur.execute("INSERT INTO conta (email, username, senha_hash) VALUES ('s@exemplo.com', 'semnada', 'x')")
    from app import seguranca

    with banco, banco.cursor() as cur:
        cur.execute("UPDATE conta SET senha_hash = %s WHERE username = 'semnada'", (seguranca.gerar_hash_senha(SENHA),))
    c, cab = logado("semnada")
    assert c.post("/uso-pessoal", headers=cab).status_code == 201


def test_conta_da_plataforma_tambem_cria_o_uso_pessoal(criar_conta):
    criar_conta("administrador@admin.com", "admin", SENHA, perfil="Administrador")
    c, cab = logado("admin")
    assert c.post("/uso-pessoal", headers=cab).status_code == 201
    nomes = [x["nome"] for x in entrar("admin").json()["conta"]["comunidades"]]
    assert nomes[0] == "Uso pessoal"


# --- o uso pessoal não é uma comunidade ----------------------------------------------------------------


def test_busca_publica_nao_traz_o_uso_pessoal(banco, comunidade):
    criar(modo="pessoal", username="pessoal-teste", email="p@exemplo.com")
    assert cliente.get("/comunidades/busca?q=Uso pessoal").json() == []
    assert cliente.get("/comunidades/busca?q=Comunidade").json() == [{"id": str(comunidade["id"]), "nome": "Comunidade teste"}]


def test_participacao_em_uso_pessoal_recusada(banco, criar_conta, comunidade):
    pessoal = criar(modo="pessoal").json()["comunidade"]["id"]
    criar_conta("bia@exemplo.com", "bia", SENHA)
    c, cab = logado("bia")
    resposta = c.post("/participacoes", headers=cab, json={"comunidade_id": pessoal})
    assert erro(resposta) == "Escolha a comunidade"
    assert erro(criar(modo="comunidade", comunidade_id=pessoal, email="z@exemplo.com", username="zeca")) == "Escolha a comunidade"


def test_plataforma_lista_marca_e_nao_renomeia_nem_indica_admin(banco, criar_conta):
    pessoal = criar(modo="pessoal").json()["comunidade"]["id"]
    criar_conta("administrador@admin.com", "admin", SENHA, perfil="Administrador")
    c, cab = logado("admin")
    lista = c.get("/comunidades", headers=cab).json()
    linha = next(x for x in lista if x["id"] == pessoal)
    assert (linha["pessoal"], linha["nome"], linha["ativa"]) == (True, "Uso pessoal de victor", True)
    assert next(x for x in lista if x["id"] != pessoal)["pessoal"] is False
    assert erro(c.patch(f"/comunidades/{pessoal}", headers=cab, json={"nome": "Outro"})) == "O uso pessoal não pode ser renomeado"
    assert c.patch(f"/comunidades/{pessoal}", headers=cab, json={"ativa": False}).json()["ativa"] is False
    assert c.patch(f"/comunidades/{pessoal}", headers=cab, json={"ativa": True}).status_code == 200
    resposta = c.post(f"/comunidades/{pessoal}/administradores", headers=cab, json={"login": "admin"})
    assert resposta.status_code == 422
    nova = c.post("/comunidades", headers=cab, json={"nome": "Condomínio"}).json()
    assert nova["pessoal"] is False


def test_plataforma_criando_conta_nao_escolhe_uso_pessoal(banco, criar_conta):
    pessoal = criar(modo="pessoal").json()["comunidade"]["id"]
    criar_conta("administrador@admin.com", "admin", SENHA, perfil="Administrador")
    c, cab = logado("admin")
    corpo = {"email": "n@exemplo.com", "username": "novo", "senha": SENHA, "comunidade_id": pessoal, "papel": "Membro"}
    assert erro(c.post("/contas", headers=cab, json=corpo)) == "Escolha a comunidade"


def test_uso_pessoal_desativado_some_da_sessao(banco, criar_conta):
    pessoal = criar(modo="pessoal").json()["comunidade"]["id"]
    with banco, banco.cursor() as cur:
        cur.execute("UPDATE comunidade SET ativa = false WHERE id = %s", (pessoal,))
    assert entrar().json()["conta"]["comunidades"] == []


# --- sessão: ordem e nomes -------------------------------------------------------------------------------


def test_sessao_ordem_e_nomes(banco, criar_conta, comunidade, hoje):
    """Uso pessoal primeiro, depois as comunidades por nome, depois as de convidado."""
    conta = criar_conta("victor@exemplo.com", "victor", SENHA, comunidade=comunidade)  # "Comunidade teste"
    aprovar(banco, conta["id"], nova_comunidade(banco, "Alfa")["id"], "Administrador")
    aprovar(banco, conta["id"], nova_comunidade(banco, "Zeta")["id"])
    c, cab = logado()
    c.post("/uso-pessoal", headers=cab)
    # convidado numa comunidade comum ("Beta") e no uso pessoal de outra conta
    beta = nova_comunidade(banco, "Beta")
    criar_conta("dono@exemplo.com", "dono", SENHA, comunidade=beta)
    dono_beta = entrar_api("dono", SENHA, beta["id"])
    codigo = dono_beta.post(f"/contatos/{novo_contato(dono_beta, 'V')}/convite").json()["codigo"]
    assert c.post("/convites/usar", headers=cab, json={"codigo": codigo}).status_code == 200
    criar(modo="pessoal", email="o@exemplo.com", username="outra")
    outra = entrar_api("outra", SENHA)
    codigo = outra.post(f"/contatos/{novo_contato(outra, 'V')}/convite").json()["codigo"]
    assert c.post("/convites/usar", headers=cab, json={"codigo": codigo}).status_code == 200

    itens = entrar().json()["conta"]["comunidades"]
    assert [(i["nome"], i["papel"], i["pessoal"], i["convidado"]) for i in itens] == [
        ("Uso pessoal", "Administrador", True, False),
        ("Alfa", "Administrador", False, False),
        ("Comunidade teste", "Membro", False, False),
        ("Zeta", "Membro", False, False),
        ("Beta", "Convidado", False, True),
        ("Empréstimos de outra", "Convidado", True, True),
    ]
    assert itens[-1]["modulos"] == ["peguei_emprestado"]
    eu = c.get("/auth/eu", headers=cab).json()["comunidades"]
    assert [i["nome"] for i in eu] == [i["nome"] for i in itens]


def test_plataforma_nao_ve_uso_pessoal_alheio_na_sessao(banco, criar_conta, comunidade):
    pessoal = criar(modo="pessoal").json()["comunidade"]["id"]
    criar_conta("administrador@admin.com", "admin", SENHA, perfil="Administrador")
    nomes = [c["nome"] for c in entrar("admin").json()["conta"]["comunidades"]]
    assert nomes == ["Comunidade teste"]
    # e, sem participar nem ser convidada, também não trabalha nos dados dele
    token = entrar("admin").json()["access_token"]
    cab = {"Authorization": f"Bearer {token}", "X-Comunidade": pessoal}
    assert cliente.get("/objetos", headers=cab).status_code == 403
    assert cliente.get("/participacoes", headers=cab).status_code == 403
    c, cab_sem = logado("admin")
    c.post("/uso-pessoal", headers=cab_sem)
    assert [x["nome"] for x in entrar("admin").json()["conta"]["comunidades"]] == ["Uso pessoal", "Comunidade teste"]


# --- entrar -----------------------------------------------------------------------------------------------


def test_entrar_so_como_convidado_nao_aguarda_aprovacao(banco, criar_conta, comunidade, hoje):
    dono = criar_conta("dono@exemplo.com", "dono", SENHA)
    api = entrar_api("dono", SENHA)
    codigo = api.post(f"/contatos/{novo_contato(api, 'Ana')}/convite").json()["codigo"]
    criar_conta("ana@exemplo.com", "ana", SENHA, situacao=None)
    c, cab = logado("ana")
    assert c.post("/convites/usar", headers=cab, json={"codigo": codigo}).status_code == 200
    assert entrar("ana").status_code == 200
    assert dono["id"]


def test_entrar_aguardando_so_sem_nenhuma_entrada(banco, criar_conta, comunidade):
    criar_conta("ana@exemplo.com", "ana", SENHA, situacao="Pendente")
    assert erro(entrar("ana"), 401) == "Seu cadastro ainda está aguardando aprovação"
    c = TestClient(app)
    criar_conta("bia@exemplo.com", "bia", SENHA, situacao="Pendente")
    token = c.post("/auth/entrar", json={"login": "bia", "senha": SENHA})
    assert token.status_code == 401
    # pendente + uso pessoal: entra
    with banco, banco.cursor() as cur:
        cur.execute("SELECT id FROM conta WHERE username = 'bia'")
        bia = cur.fetchone()["id"]
        cur.execute("UPDATE participacao SET situacao = 'Aprovada' WHERE conta_id = %s", (bia,))
        cur.execute("UPDATE participacao SET situacao = 'Pendente' WHERE conta_id = %s", (bia,))
    from app.servicos import criar_uso_pessoal

    with banco:
        criar_uso_pessoal(banco, bia, "bia")
    sessao = entrar("bia").json()["conta"]
    assert [x["nome"] for x in sessao["comunidades"]] == ["Uso pessoal"] and len(sessao["pendentes"]) == 1


# --- o dono usa o uso pessoal ------------------------------------------------------------------------------


def test_dono_gerencia_emprestimos_no_uso_pessoal(banco, hoje):
    criar(modo="pessoal")
    api = entrar_api("victor", SENHA)
    emp = emprestar(api, novo_objeto(api, "Dom Casmurro"), novo_contato(api, "Ana"), "2026-11-02", 10)
    assert api.get(f"/emprestimos/{emp}").status_code == 200
    assert api.get("/painel").status_code == 200
    assert api.get("/participacoes").json()["membros"][0]["username"] == "victor"  # a API segue respondendo


def test_dois_usos_pessoais_nao_se_veem(banco, hoje):
    criar(modo="pessoal")
    criar(modo="pessoal", email="b@exemplo.com", username="bia")
    victor, bia = entrar_api("victor", SENHA), entrar_api("bia", SENHA)
    objeto = novo_objeto(victor, "Dom Casmurro")
    assert bia.get(f"/objetos/{objeto}").status_code == 404
    assert bia.get("/objetos").json()["itens"] == []
    assert entrar_api("bia", SENHA, victor.comunidade_id).get("/objetos").status_code == 403
