"""Lembretes automáticos pelo WhatsApp (RN145–RN147): prazo próximo (2 dias antes) e atraso (dias 1,
4 e 7), só entre 9h e 19h59 de Brasília, nunca repetidos (aviso_prazo), com os mesmos destinatários e
consentimentos dos outros avisos. Também: a rota dos avisos de um empréstimo e o consentimento do
contato desmarcado por padrão (RN152)."""

from datetime import datetime

import pytest

from app.whatsapp import fila, lembretes
from conftest import BRASILIA, entrar_api, na_comunidade
from test_acervo import emprestar, novo_contato, novo_objeto
from test_whatsapp_avisos import (
    FRONT,
    RODAPE,
    SENHA,
    TEL_ANA,
    TEL_CONTA_ANA,
    TEL_VICTOR,
    ligar,
    mensagens,
    minha_conta,
    para,
)


def rodar(banco, data: str, hora: str = "09:00") -> int:
    agora = datetime.fromisoformat(f"{data}T{hora}").replace(tzinfo=BRASILIA)
    return lembretes.gerar_lembretes(banco, agora)


def limpar_fila(banco):
    with banco, banco.cursor() as cur:
        cur.execute("DELETE FROM mensagem_whatsapp")


def avisos_gerados(banco):
    with banco, banco.cursor() as cur:
        cur.execute("SELECT tipo, data_limite, numero FROM aviso_prazo ORDER BY gerado_em, tipo, numero")
        return [(a["tipo"], a["data_limite"].isoformat(), a["numero"]) for a in cur.fetchall()]


@pytest.fixture
def simulador(monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "simulador")
    monkeypatch.setenv("FRONTEND_URL", FRONT + "/")


@pytest.fixture
def cena(simulador, dono, banco):
    """Dom Casmurro emprestado à Ana (contato sem conta, avisos marcados) em 02/11, até 17/11/2026
    (terça, dia útil); o victor tem telefone e avisos ligados. A fila começa vazia."""
    minha_conta(dono, telefone=TEL_VICTOR, avisos_whatsapp=True)
    contato = novo_contato(dono, "Ana Souza", telefone="(11) 98765-4321", avisar_whatsapp=True)
    livro = novo_objeto(dono, "Dom Casmurro")
    emprestimo = emprestar(dono, livro, contato, "2026-11-02", 15)
    limpar_fila(banco)
    return {"contato": contato, "livro": livro, "emprestimo": emprestimo}


def link_emprestimo(dono, emprestimo):
    return f"{FRONT}/emprestimos/{emprestimo}?comunidade={dono.comunidade_id}"


def prazo_ana(data_texto="vence em 2 dias (17/11/2026)"):
    return f"Lembrete: Dom Casmurro, que victor te emprestou, {data_texto}." + RODAPE


def prazo_victor(dono, emprestimo, data_texto="vence em 2 dias (17/11/2026)"):
    return (f"Lembrete: o empréstimo de Dom Casmurro para Ana Souza {data_texto}.\n"
            f"Veja: {link_emprestimo(dono, emprestimo)}" + RODAPE)


def atraso_ana(n):
    return f"Dom Casmurro, que victor te emprestou, está atrasado há {n}. Combine a devolução com victor." + RODAPE


def atraso_victor(dono, emprestimo, n):
    return f"Dom Casmurro com Ana Souza está atrasado há {n}.\nVeja: {link_emprestimo(dono, emprestimo)}" + RODAPE


# --- prazo próximo -------------------------------------------------------------------------------


def test_prazo_proximo_dois_dias_antes_as_9h(cena, dono, banco):
    assert rodar(banco, "2026-11-15", "09:00") == 2
    assert para(banco, TEL_ANA) == [prazo_ana()]
    assert para(banco, TEL_VICTOR) == [prazo_victor(dono, cena["emprestimo"])]
    with banco, banco.cursor() as cur:
        cur.execute("SELECT telefone, evento, situacao, emprestimo_id, papel FROM mensagem_whatsapp ORDER BY id")
        linhas = cur.fetchall()
    assert {(m["telefone"], m["evento"], m["situacao"], str(m["emprestimo_id"]), m["papel"]) for m in linhas} == {
        (TEL_ANA, "lembrete_prazo", "Pendente", cena["emprestimo"], "quem_pegou"),
        (TEL_VICTOR, "lembrete_prazo", "Pendente", cena["emprestimo"], "dono"),
    }
    assert avisos_gerados(banco) == [("prazo_proximo", "2026-11-17", 1)]


def test_tres_dias_antes_nao_dispara(cena, banco):
    assert rodar(banco, "2026-11-14", "12:00") == 0
    assert mensagens(banco) == []


@pytest.mark.parametrize("hora", ["08:59", "20:00", "23:30", "00:00"])
def test_fora_da_janela_nao_dispara(cena, banco, hora):
    assert rodar(banco, "2026-11-15", hora) == 0
    assert mensagens(banco) == [] and avisos_gerados(banco) == []


def test_ultimo_minuto_da_janela_dispara(cena, banco):
    assert rodar(banco, "2026-11-15", "19:59") == 2


def test_janela_usa_a_hora_de_brasilia(cena, banco):
    # 11h59 em UTC = 08h59 em Brasília: fora; 12h00 UTC = 09h00: dentro.
    from datetime import UTC

    assert lembretes.gerar_lembretes(banco, datetime(2026, 11, 15, 11, 59, tzinfo=UTC)) == 0
    assert lembretes.gerar_lembretes(banco, datetime(2026, 11, 15, 12, 0, tzinfo=UTC)) == 2


def test_vence_amanha_e_vence_hoje(simulador, dono, banco):
    contato = novo_contato(dono, "Ana Souza", telefone="(11) 98765-4321", avisar_whatsapp=True)
    amanha = emprestar(dono, novo_objeto(dono, "Livro A"), contato, "2026-11-02", 15)  # 17/11
    hoje = emprestar(dono, novo_objeto(dono, "Livro B"), contato, "2026-11-02", 14)  # 16/11
    limpar_fila(banco)
    assert rodar(banco, "2026-11-16", "10:00") == 2
    assert sorted(para(banco, TEL_ANA)) == [
        "Lembrete: Livro A, que victor te emprestou, vence amanhã (17/11/2026)." + RODAPE,
        "Lembrete: Livro B, que victor te emprestou, vence hoje (16/11/2026)." + RODAPE,
    ]
    assert amanha != hoje


def test_registrado_hoje_nao_recebe_lembrete_no_mesmo_dia(simulador, dono, banco, hoje):
    minha_conta(dono, telefone=TEL_VICTOR, avisos_whatsapp=True)
    contato = novo_contato(dono, "Ana Souza", telefone="(11) 98765-4321", avisar_whatsapp=True)
    hoje("2026-11-15")
    emprestimo = emprestar(dono, novo_objeto(dono, "Dom Casmurro"), contato, "2026-11-15", 2)  # até 17/11
    limpar_fila(banco)
    assert rodar(banco, "2026-11-15", "10:00") == 0
    assert rodar(banco, "2026-11-16", "10:00") == 2
    assert para(banco, TEL_ANA) == [prazo_ana("vence amanhã (17/11/2026)")]
    assert para(banco, TEL_VICTOR) == [prazo_victor(dono, emprestimo, "vence amanhã (17/11/2026)")]


def test_ja_gerado_nao_repete(cena, banco):
    assert rodar(banco, "2026-11-15", "09:00") == 2
    assert rodar(banco, "2026-11-15", "09:10") == 0
    assert rodar(banco, "2026-11-16", "09:00") == 0  # mesma data limite: o prazo próximo é um só
    assert len(mensagens(banco)) == 2


def test_encerrado_nao_recebe(cena, dono, banco):
    resposta = dono.post(f"/emprestimos/{cena['emprestimo']}/devolucao", json={"estado_conservacao_retorno": "Bom"})
    assert resposta.status_code == 200
    limpar_fila(banco)
    assert rodar(banco, "2026-11-15") == 0
    assert rodar(banco, "2026-11-20") == 0
    assert mensagens(banco) == [] and avisos_gerados(banco) == []


def test_cancelado_nao_recebe(cena, dono, banco):
    assert dono.post(f"/emprestimos/{cena['emprestimo']}/cancelamento").status_code == 200
    limpar_fila(banco)
    assert rodar(banco, "2026-11-15") == 0
    assert rodar(banco, "2026-11-20") == 0
    assert mensagens(banco) == []


def test_modo_desligado_nao_faz_nada(cena, banco, monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "desligado")
    assert rodar(banco, "2026-11-15") == 0
    assert mensagens(banco) == [] and avisos_gerados(banco) == []


def test_contato_sem_consentimento_so_o_dono_recebe(cena, dono, banco):
    assert dono.put(f"/contatos/{cena['contato']}", json={"nome": "Ana Souza", "avisar_whatsapp": False}).status_code == 200
    assert rodar(banco, "2026-11-15") == 1
    assert para(banco, TEL_ANA) == []
    assert para(banco, TEL_VICTOR) == [prazo_victor(dono, cena["emprestimo"])]


def test_numero_que_respondeu_sair_nao_recebe(cena, dono, banco):
    with banco, banco.cursor() as cur:
        fila.descadastrar(cur, TEL_ANA)
    assert rodar(banco, "2026-11-15") == 1
    assert para(banco, TEL_ANA) == []
    assert avisos_gerados(banco) == [("prazo_proximo", "2026-11-17", 1)]


def test_dono_sem_avisos_so_quem_pegou_recebe(cena, dono, banco):
    minha_conta(dono, avisos_whatsapp=False)
    assert rodar(banco, "2026-11-15") == 1
    assert para(banco, TEL_VICTOR) == []
    assert para(banco, TEL_ANA) == [prazo_ana()]


def test_contato_ligado_recebe_na_conta_com_link(simulador, dono, banco, criar_conta):
    conta = criar_conta("ana@exemplo.com", "ana", SENHA)
    ana = entrar_api("ana", SENHA)
    ana.conta_id = str(conta["id"])
    minha_conta(ana, telefone=TEL_CONTA_ANA, avisos_whatsapp=True)
    contato = novo_contato(dono, "Ana Souza", telefone="(11) 98765-4321", avisar_whatsapp=True)
    ligar(dono, contato, ana)
    emprestimo = emprestar(dono, novo_objeto(dono, "Dom Casmurro"), contato, "2026-11-02", 15)
    limpar_fila(banco)
    assert rodar(banco, "2026-11-15") == 1
    assert para(banco, TEL_ANA) == []
    link = f"{FRONT}/peguei-emprestado/{emprestimo}?comunidade={dono.comunidade_id}"
    assert para(banco, TEL_CONTA_ANA) == [
        f"Lembrete: Dom Casmurro, que victor te emprestou, vence em 2 dias (17/11/2026).\nVeja: {link}" + RODAPE
    ]
    limpar_fila(banco)
    assert rodar(banco, "2026-11-18") == 1
    assert para(banco, TEL_CONTA_ANA) == [
        "Dom Casmurro, que victor te emprestou, está atrasado há 1 dia. Combine a devolução com victor."
        f"\nVeja: {link}" + RODAPE
    ]


def test_renovacao_gera_novo_lembrete(cena, dono, banco, hoje):
    assert rodar(banco, "2026-11-15") == 2
    hoje("2026-11-15")
    assert dono.post(f"/emprestimos/{cena['emprestimo']}/renovacoes", json={"dias_adicionais": 7}).status_code == 200
    limpar_fila(banco)
    assert rodar(banco, "2026-11-16") == 0
    assert rodar(banco, "2026-11-22") == 2  # nova data limite 24/11/2026
    assert para(banco, TEL_ANA) == [prazo_ana("vence em 2 dias (24/11/2026)")]
    assert avisos_gerados(banco) == [("prazo_proximo", "2026-11-17", 1), ("prazo_proximo", "2026-11-24", 1)]


def test_tolerancia_usa_o_texto_e_o_vencimento_efetivo(simulador, dono, banco):
    """Data limite numa sexta (13/11) antes do fim de semana com o feriado de domingo: vencimento
    efetivo na segunda (16/11). No sábado ainda é tolerância (sem atraso); atraso só na terça."""
    minha_conta(dono, telefone=TEL_VICTOR, avisos_whatsapp=True)
    contato = novo_contato(dono, "Ana Souza", telefone="(11) 98765-4321", avisar_whatsapp=True)
    emprestimo = emprestar(dono, novo_objeto(dono, "Dom Casmurro"), contato, "2026-11-02", 11)  # 13/11
    limpar_fila(banco)
    assert rodar(banco, "2026-11-14") == 2  # a primeira passada caiu na tolerância
    tolerancia = "venceu em 13/11/2026; dá para devolver sem atraso até 16/11/2026"
    assert para(banco, TEL_ANA) == [prazo_ana(tolerancia)]
    assert rodar(banco, "2026-11-16") == 0  # vencimento efetivo: ainda não atrasou
    assert rodar(banco, "2026-11-17") == 2
    assert para(banco, TEL_VICTOR)[-1] == atraso_victor(dono, emprestimo, "1 dia")


# --- atraso --------------------------------------------------------------------------------------


def test_atraso_nos_dias_1_4_e_7_e_nunca_mais_de_3(cena, dono, banco):
    emp = cena["emprestimo"]
    esperado = {"2026-11-18": "1 dia", "2026-11-21": "4 dias", "2026-11-24": "7 dias"}
    for dia in range(18, 31):
        data = f"2026-11-{dia}"
        gerados = rodar(banco, data, "15:00")
        assert gerados == (2 if data in esperado else 0), data
    assert para(banco, TEL_ANA) == [atraso_ana(n) for n in esperado.values()]
    assert para(banco, TEL_VICTOR) == [atraso_victor(dono, emp, n) for n in esperado.values()]
    assert {m["evento"] for m in mensagens(banco)} == {"lembrete_atraso"}
    assert avisos_gerados(banco) == [("atraso", "2026-11-17", 1), ("atraso", "2026-11-17", 2), ("atraso", "2026-11-17", 3)]
    assert rodar(banco, "2026-12-20") == 0


def test_recuperacao_api_fora_no_dia_1(cena, banco):
    assert rodar(banco, "2026-11-19", "11:00") == 2  # dia 2 de atraso: ainda o aviso 1
    assert para(banco, TEL_ANA) == [atraso_ana("2 dias")]
    assert rodar(banco, "2026-11-20", "11:00") == 0
    assert avisos_gerados(banco) == [("atraso", "2026-11-17", 1)]


def test_recuperacao_pula_para_o_aviso_da_vez(cena, banco):
    assert rodar(banco, "2026-11-23") == 2  # dia 6: aviso 2; o 1 não é mais mandado
    assert avisos_gerados(banco) == [("atraso", "2026-11-17", 2)]
    assert rodar(banco, "2026-11-24") == 2  # dia 7: aviso 3
    assert rodar(banco, "2026-11-25") == 0


def test_recuperacao_so_dentro_da_faixa_do_aviso(cena, banco):
    """Aviso n só nos dias 3n−2 a 3n: o aviso 3 não é gerado no dia 10 nem depois."""
    assert rodar(banco, "2026-11-27") == 0  # dia 10 de atraso, nenhum aviso gerado antes
    assert rodar(banco, "2026-12-20") == 0
    assert mensagens(banco) == [] and avisos_gerados(banco) == []


def test_recuperacao_no_dia_9_ainda_manda_o_aviso_3(cena, banco):
    assert rodar(banco, "2026-11-26") == 2
    assert para(banco, TEL_ANA) == [atraso_ana("9 dias")]
    assert avisos_gerados(banco) == [("atraso", "2026-11-17", 3)]


@pytest.mark.parametrize(("dias_atraso", "numero"), [(0, None), (1, 1), (3, 1), (4, 2), (6, 2), (7, 3), (9, 3),
                                                     (10, None), (40, None)])
def test_numero_do_atraso(dias_atraso, numero):
    assert lembretes.numero_do_atraso(dias_atraso) == numero


def test_duas_execucoes_ao_mesmo_tempo_nao_duplicam(cena, dono, banco):
    """Outra execução já gravou o lembrete (aviso_prazo): esta não enfileira de novo."""
    with na_comunidade(banco, dono.comunidade_id) as cur:
        cur.execute(
            "INSERT INTO aviso_prazo (emprestimo_id, tipo, data_limite, numero) VALUES (%s, 'prazo_proximo', '2026-11-17', 1)",
            (cena["emprestimo"],),
        )
    assert rodar(banco, "2026-11-15") == 0
    assert mensagens(banco) == []


def test_falha_de_envio_nao_afeta(cena, banco, monkeypatch):
    """A rotina só põe na fila: não chama o transporte (um WAHA fora do ar não a atrapalha)."""
    from app.whatsapp import transporte

    def explodir(*_a, **_k):
        raise RuntimeError("não deveria enviar")

    monkeypatch.setattr(transporte, "transporte_do_modo", explodir)
    assert rodar(banco, "2026-11-15") == 2
    assert {m["situacao"] for m in mensagens(banco)} == {"Pendente"}


def test_comunidades_separadas(cena, dono, banco, criar_conta, hoje):
    """Empréstimos de outra comunidade também recebem, com o calendário e o link dela."""
    with banco, banco.cursor() as cur:
        cur.execute("INSERT INTO comunidade (nome) VALUES ('Outra') RETURNING id")
        outra = cur.fetchone()["id"]
        cur.execute("SELECT criar_permissoes_padrao(%s)", (outra,))
    criar_conta("bruno@exemplo.com", "bruno", SENHA, comunidade=outra)
    bruno = entrar_api("bruno", SENHA, outra)
    contato = novo_contato(bruno, "Caio", telefone="(11) 97777-6666", avisar_whatsapp=True)
    emprestar(bruno, novo_objeto(bruno, "Disco"), contato, "2026-11-02", 15)
    limpar_fila(banco)
    assert rodar(banco, "2026-11-15") == 3
    assert para(banco, "5511977776666") == ["Lembrete: Disco, que bruno te emprestou, vence em 2 dias (17/11/2026)." + RODAPE]


# --- rota dos avisos do empréstimo ---------------------------------------------------------------


def test_rota_avisos_do_emprestimo(simulador, dono, banco, criar_conta):
    minha_conta(dono, telefone=TEL_VICTOR, avisos_whatsapp=True)
    contato = novo_contato(dono, "Ana Souza", telefone="(11) 98765-4321", avisar_whatsapp=True)
    emprestimo = emprestar(dono, novo_objeto(dono, "Dom Casmurro"), contato, "2026-11-02", 15)
    rodar(banco, "2026-11-15")
    with banco, banco.cursor() as cur:
        fila.enfileirar(cur, TEL_VICTOR, "menu qualquer", "menu")  # sem empréstimo: não aparece
        fila.enfileirar(cur, TEL_VICTOR, "MENU", "menu", direcao="entrada", emprestimo_id=emprestimo)  # entrada: não
    resposta = dono.get(f"/emprestimos/{emprestimo}/avisos-whatsapp")
    assert resposta.status_code == 200, resposta.json()
    itens = resposta.json()["itens"]
    assert [(i["evento"], i["papel"]) for i in itens] == [
        ("lembrete_prazo", "dono"),
        ("lembrete_prazo", "quem_pegou"),
        ("emprestimo_registrado", "dono"),
        ("emprestimo_registrado", "quem_pegou"),
    ]
    assert set(itens[0]) == {"id", "evento", "papel", "texto", "situacao", "criada_em", "enviada_em", "erro"}
    assert itens[0]["texto"] == prazo_victor(dono, emprestimo)
    assert (itens[0]["situacao"], itens[0]["enviada_em"], itens[0]["erro"]) == ("Pendente", None, None)
    corpo = resposta.text
    assert TEL_ANA not in corpo and TEL_VICTOR not in corpo
    # outra conta da mesma comunidade não vê
    criar_conta("bruno@exemplo.com", "bruno", SENHA)
    bruno = entrar_api("bruno", SENHA)
    resposta = bruno.get(f"/emprestimos/{emprestimo}/avisos-whatsapp")
    assert resposta.status_code == 404
    assert resposta.json()["detail"] == "Empréstimo não encontrado"


def test_rota_avisos_limite_e_ordem(simulador, dono, banco):
    contato = novo_contato(dono, "Ana Souza", telefone="(11) 98765-4321", avisar_whatsapp=True)
    emprestimo = emprestar(dono, novo_objeto(dono, "Dom Casmurro"), contato, "2026-11-02", 15)
    with banco, banco.cursor() as cur:
        for n in range(60):
            fila.enfileirar(cur, TEL_ANA, f"msg {n}", "teste", emprestimo_id=emprestimo, papel="quem_pegou")
    itens = dono.get(f"/emprestimos/{emprestimo}/avisos-whatsapp").json()["itens"]
    assert len(itens) == 50
    assert itens[0]["texto"] == "msg 59"


def test_rota_avisos_sem_mensagens(dono):
    contato = novo_contato(dono, "Ana Souza")
    emprestimo = emprestar(dono, novo_objeto(dono, "Dom Casmurro"), contato, "2026-11-02", 15)
    assert dono.get(f"/emprestimos/{emprestimo}/avisos-whatsapp").json() == {"itens": []}


# --- papel e emprestimo_id nos avisos de evento --------------------------------------------------


def test_avisos_de_evento_gravam_emprestimo_e_papel(simulador, dono, banco, criar_conta):
    minha_conta(dono, telefone=TEL_VICTOR, avisos_whatsapp=True)
    conta = criar_conta("ana@exemplo.com", "ana", SENHA)
    ana = entrar_api("ana", SENHA)
    ana.conta_id = str(conta["id"])
    minha_conta(ana, telefone=TEL_CONTA_ANA, avisos_whatsapp=True)
    livro = novo_objeto(dono, "Dom Casmurro")
    pedido = ana.post(f"/comunidade/objetos/{livro}/pedidos", json={"dias": 7}).json()["id"]
    emprestimo = dono.post(f"/pedidos/{pedido}/aprovacao").json()["emprestimo"]["id"]
    outro = ana.post(f"/comunidade/objetos/{novo_objeto(dono, 'Disco')}/pedidos", json={"dias": 7}).json()["id"]
    assert dono.post(f"/pedidos/{outro}/recusa").status_code == 200
    with banco, banco.cursor() as cur:
        cur.execute("SELECT evento, emprestimo_id, papel FROM mensagem_whatsapp ORDER BY id")
        linhas = [(m["evento"], str(m["emprestimo_id"]) if m["emprestimo_id"] else None, m["papel"]) for m in cur.fetchall()]
    assert linhas == [
        ("pedido_criado", None, "dono"),
        ("emprestimo_registrado", emprestimo, "dono"),
        ("pedido_aprovado", emprestimo, "quem_pegou"),
        ("pedido_criado", None, "dono"),
        ("pedido_recusado", None, "quem_pediu"),
    ]


def test_avisos_do_emprestimo_gravam_papel(cena, dono, banco):
    assert dono.post(f"/emprestimos/{cena['emprestimo']}/renovacoes", json={"dias_adicionais": 2}).status_code == 200
    assert dono.post(f"/emprestimos/{cena['emprestimo']}/devolucao", json={"estado_conservacao_retorno": "Bom"}).status_code == 200
    with banco, banco.cursor() as cur:
        cur.execute("SELECT evento, emprestimo_id, papel FROM mensagem_whatsapp ORDER BY id")
        linhas = [(m["evento"], str(m["emprestimo_id"]), m["papel"]) for m in cur.fetchall()]
    assert linhas == [
        ("emprestimo_renovado", cena["emprestimo"], "quem_pegou"),
        ("devolucao_confirmada", cena["emprestimo"], "quem_pegou"),
    ]


# --- consentimento do contato (RN152) ------------------------------------------------------------


def test_contato_novo_nasce_sem_avisos(dono):
    contato = novo_contato(dono, "Ana Souza", telefone="(11) 98765-4321")
    assert dono.get(f"/contatos/{contato}").json()["avisar_whatsapp"] is False
    marcado = novo_contato(dono, "Bia", telefone="(11) 97777-6666", avisar_whatsapp=True)
    assert dono.get(f"/contatos/{marcado}").json()["avisar_whatsapp"] is True


def test_contato_criado_na_aprovacao_nasce_sem_avisos(dono, criar_conta):
    criar_conta("ana@exemplo.com", "ana", SENHA)
    ana = entrar_api("ana", SENHA)
    livro = novo_objeto(dono, "Dom Casmurro")
    pedido = ana.post(f"/comunidade/objetos/{livro}/pedidos", json={"dias": 7}).json()["id"]
    resposta = dono.post(f"/pedidos/{pedido}/aprovacao")
    assert resposta.status_code == 200, resposta.json()
    [contato] = dono.get("/contatos").json()["itens"]
    assert contato["avisar_whatsapp"] is False and contato["usa_o_sistema"] is True
