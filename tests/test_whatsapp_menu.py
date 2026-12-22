"""Menu pelo WhatsApp (menu.tratar_entrada): só números cadastrados (conta ou contato) e só as
palavras-chave MENU, 1–4, SAIR e VOLTAR; o resto é ignorado sem gravar nada. As respostas vão pela
fila, com links já na comunidade certa, e nunca mostram dados que a conta não veria nas telas."""

import pytest

from app.whatsapp import fila, menu
from conftest import entrar_api, na_comunidade
from test_acervo import emprestar, mudar_permissao, novo_contato, novo_objeto
from test_convidado import com_comunidade, logado, nova_comunidade, usar

SENHA = "senha-forte-10"
FRONT = "http://front.teste"
RODAPE = "\n\nResponda MENU para ver as opções."
TEL_VICTOR = "5511991234567"
TEL_VICTOR_SEM_9 = "551191234567"
TEL_ANA = "5521999998888"  # conta "ana"
TEL_CONTATO = "5511987654321"  # contato "Caio" do victor, sem conta


@pytest.fixture
def simulador(monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "simulador")
    monkeypatch.setenv("FRONTEND_URL", FRONT)


def minha_conta(api, **corpo):
    resposta = api.cliente.patch("/auth/eu", json=corpo, headers={"Authorization": api.headers["Authorization"]})
    assert resposta.status_code == 200, resposta.json()


def mensagens(banco):
    with banco, banco.cursor() as cur:
        cur.execute("SELECT telefone, texto, evento, direcao, situacao FROM mensagem_whatsapp ORDER BY criada_em, id")
        return cur.fetchall()


def entrada(banco, telefone, texto) -> int:
    with banco:
        return menu.tratar_entrada(banco, telefone, texto)


def respostas(banco, telefone):
    return [m["texto"] for m in mensagens(banco) if m["telefone"] == telefone and m["direcao"] == "saida"]


def ultima(banco, telefone):
    return respostas(banco, telefone)[-1]


@pytest.fixture
def victor(simulador, dono):
    minha_conta(dono, telefone=TEL_VICTOR, avisos_whatsapp=True)
    return dono


@pytest.fixture
def ana(simulador, criar_conta, dono):
    """Conta "ana", membro aprovada da mesma comunidade do victor, com telefone."""
    criar_conta("ana@exemplo.com", "ana", SENHA)
    api = entrar_api("ana", SENHA)
    minha_conta(api, telefone=TEL_ANA, avisos_whatsapp=True)
    return api


def link(caminho, comunidade_id):
    return f"{FRONT}{caminho}?comunidade={comunidade_id}"


# --- quem recebe resposta ------------------------------------------------------------------------


def test_texto_livre_de_numero_cadastrado_e_ignorado(victor, banco):
    for texto in ("oi", "menu por favor", "5", "1.", "", "   "):
        assert entrada(banco, TEL_VICTOR, texto) == 0
    assert mensagens(banco) == []


def test_numero_desconhecido_e_ignorado(simulador, banco, dono):
    assert entrada(banco, "5511900000000", "MENU") == 0
    assert entrada(banco, "5511900000000", "SAIR") == 0
    assert mensagens(banco) == []
    assert not with_cursor(banco, lambda cur: fila.descadastrado(cur, "5511900000000"))


def with_cursor(banco, funcao):
    with banco, banco.cursor() as cur:
        return funcao(cur)


def test_desligado_nao_faz_nada(victor, banco, monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "desligado")
    assert entrada(banco, TEL_VICTOR, "MENU") == 0
    assert mensagens(banco) == []


def test_menu_da_conta_grava_entrada_e_responde(victor, banco):
    assert entrada(banco, TEL_VICTOR, "  menu \n") == 1
    entrada_, saida = mensagens(banco)
    assert (entrada_["telefone"], entrada_["direcao"], entrada_["situacao"]) == (TEL_VICTOR, "entrada", "Recebida")
    assert entrada_["texto"] == "  menu \n"
    assert (saida["telefone"], saida["direcao"], saida["situacao"]) == (TEL_VICTOR, "saida", "Pendente")
    assert saida["texto"] == (
        "Empresta Aí 👋 O que você quer fazer?\n"
        "1 - Quero emprestar\n2 - Quero pegar emprestado\n3 - Quero reservar\n4 - Quero devolver"
    )


def test_numero_sem_o_9_digito_casa_com_a_conta(victor, banco):
    assert entrada(banco, TEL_VICTOR_SEM_9, "Menu") == 1
    [_, saida] = mensagens(banco)
    assert saida["telefone"] == TEL_VICTOR_SEM_9  # responde para o número que escreveu
    assert saida["texto"].startswith("Empresta Aí 👋")


def test_contato_sem_conta(simulador, dono, banco):
    novo_contato(dono, "Caio", telefone="(11) 98765-4321")
    esperado = (
        "O menu do Empresta Aí é para quem tem conta: com ela você cadastra e empresta seus objetos, pede emprestado e reserva o que outras pessoas oferecem.\n"
        "Você continua recebendo aqui os avisos dos empréstimos registrados para você.\n"
        f"Se quiser usar, crie sua conta em {FRONT}/criar-conta e informe este telefone em Minha conta.\n"
        "Para não receber mais avisos, responda SAIR."
    )
    for texto in ("MENU", "1", "2", "3", "4"):
        assert entrada(banco, TEL_CONTATO, texto) == 1
        assert ultima(banco, TEL_CONTATO) == esperado
    assert entrada(banco, TEL_CONTATO, "sair") == 1
    assert ultima(banco, TEL_CONTATO) == (
        "Pronto: este número não vai mais receber avisos do Empresta Aí. Para voltar a receber, responda VOLTAR."
    )
    assert with_cursor(banco, lambda cur: fila.descadastrado(cur, TEL_CONTATO))
    assert entrada(banco, TEL_CONTATO, "VOLTAR") == 1
    assert ultima(banco, TEL_CONTATO) == (
        "Pronto: este número voltou a receber avisos do Empresta Aí. Para parar, responda SAIR."
    )
    assert not with_cursor(banco, lambda cur: fila.descadastrado(cur, TEL_CONTATO))


def test_contato_sem_conta_ve_o_que_pegou_por_comunidade(simulador, dono, criar_conta, banco, hoje):
    """O telefone é contato em duas comunidades: a resposta lista só os empréstimos em aberto desse
    telefone, agrupados por comunidade (por nome), sem links, e nada de outros contatos."""
    outra = nova_comunidade(banco, "Condomínio Azul")
    criar_conta("bruno@exemplo.com", "bruno", SENHA, comunidade=outra)
    bruno = entrar_api("bruno", SENHA, comunidade_id=outra["id"])
    caio = novo_contato(dono, "Caio", telefone="(11) 98765-4321")
    caio_b = novo_contato(bruno, "Caio Lima", telefone="(11) 8765-4321")  # sem o 9º dígito
    bia = novo_contato(dono, "Bia Lima", telefone="(11) 97777-6666")
    emprestar(dono, novo_objeto(dono, "Dom Casmurro"), caio, "2026-11-02", 20)
    emprestar(dono, novo_objeto(dono, "Trena"), caio, "2026-11-02", 5)
    devolvido = emprestar(dono, novo_objeto(dono, "Já devolvido"), caio, "2026-11-02", 3)
    assert dono.post(f"/emprestimos/{devolvido}/devolucao", json={"estado_conservacao_retorno": "Bom"}).status_code == 200
    emprestar(dono, novo_objeto(dono, "Da Bia"), bia, "2026-11-02", 5)
    emprestar(bruno, novo_objeto(bruno, "Furadeira", categoria="Ferramentas"), caio_b, "2026-11-02", 10)
    esperado = (
        "Empresta Aí — o que você pegou emprestado:\n\n"
        "Comunidade teste:\n"
        "- Trena, de victor, devolver até 07/11/2026\n"
        "- Dom Casmurro, de victor, devolver até 22/11/2026\n\n"
        "Condomínio Azul:\n"
        "- Furadeira, de bruno, devolver até 12/11/2026\n\n"
        "Para devolver ou combinar o prazo, fale com quem emprestou.\n"
        f"Para cadastrar e emprestar seus próprios objetos, crie sua conta em {FRONT}/criar-conta.\n"
        "Para não receber mais avisos, responda SAIR."
    )
    for texto in ("MENU", "4"):
        assert entrada(banco, TEL_CONTATO, texto) == 1
        assert ultima(banco, TEL_CONTATO) == esperado
    assert "Da Bia" not in esperado and "Já devolvido" not in esperado


def test_contato_sem_conta_descadastrado_nao_recebe_a_lista(simulador, dono, banco, hoje):
    caio = novo_contato(dono, "Caio", telefone="(11) 98765-4321")
    emprestar(dono, novo_objeto(dono, "Trena"), caio, "2026-11-02", 5)
    entrada(banco, TEL_CONTATO, "SAIR")
    assert entrada(banco, TEL_CONTATO, "MENU") == 0


def test_contato_sem_conta_restaura_a_comunidade_do_rls(simulador, dono, banco, hoje):
    caio = novo_contato(dono, "Caio", telefone="(11) 98765-4321")
    emprestar(dono, novo_objeto(dono, "Trena"), caio, "2026-11-02", 5)
    with na_comunidade(banco, dono.comunidade_id) as cur:
        cur.execute("SELECT set_config('app.comunidade_id', '', true)")
        menu.tratar_entrada(banco, TEL_CONTATO, "MENU")
        cur.execute("SELECT current_setting('app.comunidade_id', true) AS c")
        assert cur.fetchone()["c"] == ""


# --- SAIR / VOLTAR -------------------------------------------------------------------------------


def test_sair_confirma_bloqueia_avisos_e_menu_e_voltar_religa(victor, banco):
    assert entrada(banco, TEL_VICTOR, "SAIR") == 1
    assert respostas(banco, TEL_VICTOR) == [
        "Pronto: este número não vai mais receber avisos do Empresta Aí. Para voltar a receber, responda VOLTAR."
    ]
    # descadastrado: nem aviso nem resposta do menu (a entrada fica registrada)
    emprestar(victor, novo_objeto(victor, "Livro"), novo_contato(victor, "Bia"), "2026-11-02", 5)
    assert entrada(banco, TEL_VICTOR, "MENU") == 0
    assert len(respostas(banco, TEL_VICTOR)) == 1
    # SAIR de novo continua confirmando
    assert entrada(banco, TEL_VICTOR_SEM_9, "SAIR") == 1
    assert with_cursor(banco, lambda cur: fila.descadastrado(cur, TEL_VICTOR))
    assert entrada(banco, TEL_VICTOR, "voltar") == 1
    assert ultima(banco, TEL_VICTOR) == (
        "Pronto: este número voltou a receber avisos do Empresta Aí. Para parar, responda SAIR."
    )
    assert entrada(banco, TEL_VICTOR, "MENU") == 1
    emprestar(victor, novo_objeto(victor, "Outro"), novo_contato(victor, "Caio"), "2026-11-02", 5)
    assert ultima(banco, TEL_VICTOR).startswith("Empréstimo registrado: Outro")


def test_voltar_lembra_de_ligar_os_avisos_da_conta(simulador, dono, banco):
    minha_conta(dono, telefone=TEL_VICTOR, avisos_whatsapp=False)
    assert entrada(banco, TEL_VICTOR, "VOLTAR") == 1
    assert ultima(banco, TEL_VICTOR) == (
        "Pronto: este número voltou a receber avisos do Empresta Aí. Para parar, responda SAIR.\n"
        'Para receber os avisos da sua conta, ligue "Quero receber avisos pelo WhatsApp" em Minha conta.'
    )


# --- opções 1 a 4 --------------------------------------------------------------------------------


def test_opcao_1_conta_objetos_disponiveis(victor, banco, hoje):
    cid = victor.comunidade_id
    novo_objeto(victor, "Livro A")
    emprestado = novo_objeto(victor, "Livro B")
    emprestar(victor, emprestado, novo_contato(victor, "Bia"), "2026-11-02", 5)
    assert entrada(banco, TEL_VICTOR, "1") == 1
    assert ultima(banco, TEL_VICTOR) == (
        "1 - Quero emprestar\n\n"
        "Comunidade teste: 1 objeto disponível para emprestar.\n"
        f"Emprestei: {link('/emprestimos', cid)}\n"
        f"Meus objetos: {link('/objetos', cid)}\n\n"
        "Para registrar, use Novo empréstimo na tela Emprestei." + RODAPE
    )


def test_opcao_1_sem_comunidade(simulador, criar_conta, banco):
    criar_conta("zeca@exemplo.com", "zeca", SENHA, situacao=None)
    with banco, banco.cursor() as cur:
        cur.execute("UPDATE conta SET telefone = %s WHERE username = 'zeca'", (TEL_VICTOR,))
    assert entrada(banco, TEL_VICTOR, "1") == 1
    assert ultima(banco, TEL_VICTOR) == (
        "1 - Quero emprestar\n\nVocê ainda não tem onde emprestar. Entre no Empresta Aí e comece o uso "
        "pessoal ou participe de uma comunidade." + RODAPE
    )


def test_opcao_2_objetos_dos_outros_membros(victor, ana, banco, criar_conta, hoje):
    cid = victor.comunidade_id
    novo_objeto(victor, "Livro A")
    novo_objeto(victor, "Livro B")
    novo_objeto(ana, "Da própria ana")  # não conta: é dela
    criar_conta("pendente@exemplo.com", "pendente", SENHA, situacao="Pendente")
    assert entrada(banco, TEL_ANA, "2") == 1
    assert ultima(banco, TEL_ANA) == (
        "2 - Quero pegar emprestado\n\n"
        "Comunidade teste: 2 objetos disponíveis de outros membros.\n"
        f"Veja: {link('/comunidade', cid)}\n\n"
        "Em Explorar comunidade, escolha o objeto e toque em Quero pegar." + RODAPE
    )


def test_opcao_2_e_3_sem_comunidade(simulador, banco, criar_conta):
    criar_conta("zeca@exemplo.com", "zeca", SENHA, situacao=None)
    with banco, banco.cursor() as cur:
        cur.execute("UPDATE conta SET telefone = %s WHERE username = 'zeca'", (TEL_VICTOR,))
    sem = "Você ainda não participa de nenhuma comunidade. Entre no Empresta Aí e peça para participar de uma."
    entrada(banco, TEL_VICTOR, "2")
    assert ultima(banco, TEL_VICTOR) == "2 - Quero pegar emprestado\n\n" + sem + RODAPE
    entrada(banco, TEL_VICTOR, "3")
    assert ultima(banco, TEL_VICTOR).endswith(sem + RODAPE)


def test_opcao_3_pedidos_pendentes(victor, ana, banco, hoje):
    cid = victor.comunidade_id
    livro = novo_objeto(victor, "Dom Casmurro")
    emprestar(victor, livro, novo_contato(victor, "Bia"), "2026-11-02", 5)
    assert ana.post(f"/comunidade/objetos/{livro}/pedidos", json={"dias": 7}).status_code == 201
    explica = (
        "3 - Quero reservar\n\n"
        "Para reservar um objeto que está emprestado, toque em Quero pegar em Explorar comunidade. "
        "O dono decide se aceita.\n\n"
    )
    assert entrada(banco, TEL_ANA, "3") == 1
    assert ultima(banco, TEL_ANA) == (
        explica + "Comunidade teste — seus pedidos pendentes:\n- Dom Casmurro, de victor\n"
        f"Veja: {link('/comunidade', cid)}" + RODAPE
    )
    assert entrada(banco, TEL_VICTOR, "3") == 1
    assert ultima(banco, TEL_VICTOR) == (
        explica + f"Comunidade teste: nenhum pedido pendente.\nVeja: {link('/comunidade', cid)}" + RODAPE
    )


@pytest.fixture
def duas_comunidades(simulador, dono, criar_conta, banco, hoje):
    """ana pegou emprestado do victor (Comunidade teste, onde é só convidada) e do bruno (outra
    comunidade, também convidada). Bia, outra conta ligada ao victor, também pegou algo."""
    criar_conta("ana@exemplo.com", "ana", SENHA, situacao=None)
    criar_conta("bia@exemplo.com", "bia", SENHA, situacao=None)
    outra = nova_comunidade(banco, "Condomínio Azul")
    criar_conta("bruno@exemplo.com", "bruno", SENHA, comunidade=outra)
    bruno = entrar_api("bruno", SENHA, comunidade_id=outra["id"])
    ana_sem = logado("ana")
    minha_conta(ana_sem, telefone=TEL_ANA, avisos_whatsapp=True)
    c_ana = novo_contato(dono, "Ana Souza")
    c_bia = novo_contato(dono, "Bia Lima")
    c_ana_b = novo_contato(bruno, "Aninha")
    assert usar(ana_sem, dono.post(f"/contatos/{c_ana}/convite").json()["codigo"]).status_code == 200
    assert usar(ana_sem, bruno.post(f"/contatos/{c_ana_b}/convite").json()["codigo"]).status_code == 200
    assert usar(logado("bia"), dono.post(f"/contatos/{c_bia}/convite").json()["codigo"]).status_code == 200
    livro = emprestar(dono, novo_objeto(dono, "Dom Casmurro"), c_ana, "2026-11-02", 20)
    furadeira = emprestar(bruno, novo_objeto(bruno, "Furadeira", categoria="Ferramentas"), c_ana_b, "2026-11-02", 5)
    devolvido = emprestar(dono, novo_objeto(dono, "Já devolvido"), c_ana, "2026-11-02", 3)
    assert dono.post(f"/emprestimos/{devolvido}/devolucao", json={"estado_conservacao_retorno": "Bom"}).status_code == 200
    emprestar(dono, novo_objeto(dono, "Da Bia"), c_bia, "2026-11-02", 5)
    return {"victor": dono, "bruno": bruno, "outra": outra["id"], "livro": livro, "furadeira": furadeira}


def test_opcao_4_lista_as_duas_comunidades_sem_dados_de_outros(duas_comunidades, banco):
    d = duas_comunidades
    assert entrada(banco, TEL_ANA, "4") == 1
    assert ultima(banco, TEL_ANA) == (
        "4 - Quero devolver\n\nVocê está com:\n"
        "- Furadeira, de bruno, devolver até 07/11/2026\n"
        f"  {link('/peguei-emprestado/' + d['furadeira'], d['outra'])}\n"
        "- Dom Casmurro, de victor, devolver até 22/11/2026\n"
        f"  {link('/peguei-emprestado/' + d['livro'], d['victor'].comunidade_id)}\n\n"
        "Abra o link para informar a devolução." + RODAPE
    )


def test_opcao_4_nada_em_aberto(victor, banco):
    assert entrada(banco, TEL_VICTOR, "4") == 1
    assert ultima(banco, TEL_VICTOR) == (
        "4 - Quero devolver\n\nVocê não tem nada emprestado em aberto no Empresta Aí." + RODAPE
    )


def test_opcao_4_membro_sem_permissao_nao_ve(simulador, dono, ana, banco, hoje):
    """ana é membro aprovada; sem consultar em peguei_emprestado, a opção 4 não mostra a comunidade
    (como a tela)."""
    c_ana = novo_contato(dono, "Ana Souza")
    codigo = dono.post(f"/contatos/{c_ana}/convite").json()["codigo"]
    assert ana.post("/peguei-emprestado/ligacoes", json={"codigo": codigo}).status_code == 200
    emprestar(dono, novo_objeto(dono, "Dom Casmurro"), c_ana, "2026-11-02", 5)
    entrada(banco, TEL_ANA, "4")
    assert "Dom Casmurro, de victor" in ultima(banco, TEL_ANA)
    mudar_permissao(banco, dono.comunidade_id, "peguei_emprestado", consultar=False)
    entrada(banco, TEL_ANA, "4")
    assert ultima(banco, TEL_ANA).endswith("Você não tem nada emprestado em aberto no Empresta Aí." + RODAPE)


def test_nao_mostra_dados_de_outra_conta(duas_comunidades, banco):
    """victor (dono) pede 4: não aparece nada do que ele emprestou (é dele, não pegou); 1 conta só os
    objetos dele, nunca os do bruno."""
    d = duas_comunidades
    minha_conta(d["victor"], telefone=TEL_VICTOR, avisos_whatsapp=True)
    entrada(banco, TEL_VICTOR, "4")
    assert ultima(banco, TEL_VICTOR).endswith("Você não tem nada emprestado em aberto no Empresta Aí." + RODAPE)
    entrada(banco, TEL_VICTOR, "1")
    texto = ultima(banco, TEL_VICTOR)
    assert "Comunidade teste: 1 objeto disponível para emprestar." in texto
    assert "Condomínio Azul" not in texto and str(d["outra"]) not in texto


def test_restaura_a_comunidade_do_rls(duas_comunidades, banco):
    d = duas_comunidades
    with na_comunidade(banco, d["outra"]) as cur:
        menu.tratar_entrada(banco, TEL_ANA, "4")
        cur.execute("SELECT current_setting('app.comunidade_id', true) AS c")
        assert cur.fetchone()["c"] == str(d["outra"])


def test_ana_convidada_usa_com_comunidade(duas_comunidades):
    # sanidade da cena: a área da ana mostra o livro (o menu mostra o mesmo)
    d = duas_comunidades
    ana = com_comunidade("ana", d["victor"].comunidade_id)
    assert [i["objeto"]["nome"] for i in ana.get("/peguei-emprestado").json()["em_aberto"]["itens"]] == ["Dom Casmurro"]
