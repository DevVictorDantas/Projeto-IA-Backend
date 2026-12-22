"""Avisos pelo WhatsApp: cada evento enfileira as mensagens certas para as pessoas certas (fila
mensagem_whatsapp), respeitando o consentimento (avisos da conta, opção do contato, SAIR) e só
quando WHATSAPP_MODO não é "desligado"."""

import io

import pytest
from PIL import Image

from app.whatsapp import fila
from conftest import entrar_api
from test_acervo import emprestar, novo_contato, novo_objeto

SENHA = "senha-forte-10"
FRONT = "http://front.teste"
RODAPE = "\n\nResponda MENU para ver as opções."
TEL_ANA = "5511987654321"  # contato "Ana Souza" no caderno do victor
TEL_CONTA_ANA = "5521999998888"  # conta "ana", quando ela usa o sistema
TEL_VICTOR = "5511912345678"


@pytest.fixture
def simulador(monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "simulador")
    monkeypatch.setenv("FRONTEND_URL", FRONT + "/")


def mensagens(banco):
    with banco, banco.cursor() as cur:
        cur.execute(
            "SELECT telefone, texto, evento, direcao, situacao FROM mensagem_whatsapp ORDER BY criada_em, id"
        )
        return cur.fetchall()


def para(banco, telefone):
    return [m["texto"] for m in mensagens(banco) if m["telefone"] == telefone]


def minha_conta(api, **corpo):
    resposta = api.cliente.patch("/auth/eu", json=corpo, headers={"Authorization": api.headers["Authorization"]})
    assert resposta.status_code == 200, resposta.json()


def png() -> bytes:
    saida = io.BytesIO()
    Image.new("RGB", (20, 10), (200, 30, 30)).save(saida, "PNG")
    return saida.getvalue()


@pytest.fixture
def cena(dono):
    contato = novo_contato(dono, "Ana Souza", telefone="(11) 98765-4321", avisar_whatsapp=True)
    livro = novo_objeto(dono, "Dom Casmurro")
    return {"contato": contato, "livro": livro}


@pytest.fixture
def ana(criar_conta, dono):
    conta = criar_conta("ana@exemplo.com", "ana", SENHA)
    api = entrar_api("ana", SENHA)
    api.conta_id = str(conta["id"])
    return api


def ligar(dono, contato, ana):
    codigo = dono.post(f"/contatos/{contato}/convite").json()["codigo"]
    assert ana.post("/peguei-emprestado/ligacoes", json={"codigo": codigo}).status_code == 200


# --- modo e consentimento ------------------------------------------------------------------------


def test_desligado_nao_enfileira_nada(cena, dono, banco, monkeypatch):
    monkeypatch.delenv("WHATSAPP_MODO", raising=False)
    minha_conta(dono, telefone=TEL_VICTOR, avisos_whatsapp=True)
    emprestar(dono, cena["livro"], cena["contato"], "2026-11-02", 15)
    assert mensagens(banco) == []


def test_registrar_avisa_o_contato_sem_conta(simulador, cena, dono, banco):
    emprestar(dono, cena["livro"], cena["contato"], "2026-11-02", 15)
    [msg] = mensagens(banco)
    assert msg["telefone"] == TEL_ANA
    assert (msg["evento"], msg["direcao"], msg["situacao"]) == ("emprestimo_registrado", "saida", "Pendente")
    assert msg["texto"] == (
        "victor registrou no Empresta Aí que te emprestou Dom Casmurro. Devolver até 17/11/2026." + RODAPE
    )


def test_registrar_avisa_o_dono_com_telefone_e_avisos(simulador, cena, dono, banco):
    minha_conta(dono, telefone="(11) 91234-5678", avisos_whatsapp=True)
    emprestimo = emprestar(dono, cena["livro"], cena["contato"], "2026-11-02", 15)
    assert para(banco, TEL_VICTOR) == [
        "Empréstimo registrado: Dom Casmurro com Ana Souza, até 17/11/2026.\n"
        f"Veja: {FRONT}/emprestimos/{emprestimo}?comunidade={dono.comunidade_id}" + RODAPE
    ]
    assert len(para(banco, TEL_ANA)) == 1


def test_dono_com_telefone_sem_avisos_nao_recebe(simulador, cena, dono, banco):
    minha_conta(dono, telefone=TEL_VICTOR, avisos_whatsapp=False)
    emprestar(dono, cena["livro"], cena["contato"], "2026-11-02", 15)
    assert para(banco, TEL_VICTOR) == []


def test_contato_sem_telefone_ou_desmarcado_nao_recebe(simulador, dono, banco):
    sem_telefone = novo_contato(dono, "Caio")
    desmarcado = novo_contato(dono, "Bia", telefone="(11) 97777-6666", avisar_whatsapp=False)
    emprestar(dono, novo_objeto(dono, "Livro 1"), sem_telefone, "2026-11-02", 5)
    emprestar(dono, novo_objeto(dono, "Livro 2"), desmarcado, "2026-11-02", 5)
    assert mensagens(banco) == []


def test_contato_ligado_recebe_no_telefone_da_conta(simulador, cena, dono, ana, banco):
    ligar(dono, cena["contato"], ana)
    minha_conta(ana, telefone=TEL_CONTA_ANA, avisos_whatsapp=True)
    emprestimo = emprestar(dono, cena["livro"], cena["contato"], "2026-11-02", 15)
    assert para(banco, TEL_ANA) == []  # nunca o telefone do contato
    assert para(banco, TEL_CONTA_ANA) == [
        "victor registrou no Empresta Aí que te emprestou Dom Casmurro. Devolver até 17/11/2026.\n"
        f"Veja: {FRONT}/peguei-emprestado/{emprestimo}?comunidade={dono.comunidade_id}" + RODAPE
    ]


def test_contato_ligado_sem_avisos_na_conta_nao_recebe(simulador, cena, dono, ana, banco):
    ligar(dono, cena["contato"], ana)
    minha_conta(ana, telefone=TEL_CONTA_ANA, avisos_whatsapp=False)
    emprestar(dono, cena["livro"], cena["contato"], "2026-11-02", 15)
    assert mensagens(banco) == []


def test_descadastrado_nao_recebe_nem_religando(simulador, cena, dono, banco):
    with banco, banco.cursor() as cur:
        fila.descadastrar(cur, "551187654321")  # o SAIR veio do número sem o 9º dígito
    contato = dono.get(f"/contatos/{cena['contato']}").json()
    assert (contato["avisar_whatsapp"], contato["whatsapp_descadastrado"]) == (True, True)
    resposta = dono.put(f"/contatos/{cena['contato']}", json={"nome": "Ana Souza", "telefone": "(11) 98765-4321",
                                                             "avisar_whatsapp": True})
    assert resposta.status_code == 200
    emprestar(dono, cena["livro"], cena["contato"], "2026-11-02", 15)
    assert mensagens(banco) == []
    with banco, banco.cursor() as cur:
        fila.recadastrar(cur, TEL_ANA)
    assert dono.get(f"/contatos/{cena['contato']}").json()["whatsapp_descadastrado"] is False


def test_contato_avisar_whatsapp_padrao_e_put(dono):
    contato = novo_contato(dono, "Ana Souza", telefone="(11) 98765-4321")
    item = dono.get("/contatos").json()["itens"][0]
    assert (item["avisar_whatsapp"], item["whatsapp_descadastrado"]) == (False, False)  # RN152: desmarcado por padrão
    url = f"/contatos/{contato}"
    assert dono.put(url, json={"nome": "Ana Souza", "avisar_whatsapp": True}).json()["avisar_whatsapp"] is True
    assert dono.put(url, json={"nome": "Ana"}).json()["avisar_whatsapp"] is True  # PUT sem o campo mantém
    assert dono.put(url, json={"nome": "Ana", "avisar_whatsapp": False}).json()["avisar_whatsapp"] is False
    assert dono.put(url, json={"nome": "Ana"}).json()["avisar_whatsapp"] is False


# --- eventos do empréstimo -----------------------------------------------------------------------


@pytest.fixture
def emprestado(simulador, cena, dono, banco):
    """Livro emprestado à Ana (contato sem conta); a fila começa vazia."""
    minha_conta(dono, telefone=TEL_VICTOR, avisos_whatsapp=True)
    emprestimo = emprestar(dono, cena["livro"], cena["contato"], "2026-11-02", 15)
    with banco, banco.cursor() as cur:
        cur.execute("DELETE FROM mensagem_whatsapp")
    return emprestimo


def test_renovacao(emprestado, dono, banco):
    assert dono.post(f"/emprestimos/{emprestado}/renovacoes", json={"dias_adicionais": 5}).status_code == 200
    assert para(banco, TEL_ANA) == ["victor renovou o empréstimo de Dom Casmurro. Nova data limite: 22/11/2026." + RODAPE]
    assert para(banco, TEL_VICTOR) == []
    assert mensagens(banco)[0]["evento"] == "emprestimo_renovado"


def test_acao_recusada_nao_enfileira(emprestado, dono, banco):
    assert dono.post(f"/emprestimos/{emprestado}/renovacoes", json={"dias_adicionais": 0}).status_code == 422
    assert dono.post(f"/emprestimos/{emprestado}/devolucao", json={"data_devolucao": "2030-01-01",
                                                                    "estado_conservacao_retorno": "Bom"}).status_code == 422
    assert mensagens(banco) == []


def test_devolucao_registrada(emprestado, dono, banco):
    resposta = dono.post(f"/emprestimos/{emprestado}/devolucao", json={"estado_conservacao_retorno": "Bom"})
    assert resposta.status_code == 200
    assert para(banco, TEL_ANA) == ["Devolução de Dom Casmurro confirmada. Obrigado!" + RODAPE]
    assert mensagens(banco)[0]["evento"] == "devolucao_confirmada"


def test_nao_devolucao_nao_avisa(emprestado, dono, banco):
    resposta = dono.post(f"/emprestimos/{emprestado}/nao-devolucao", json={"motivo": "Perdeu"})
    assert resposta.status_code == 200
    assert mensagens(banco) == []


def test_cancelamento(emprestado, dono, banco):
    assert dono.post(f"/emprestimos/{emprestado}/cancelamento").status_code == 200
    assert para(banco, TEL_ANA) == ["O empréstimo de Dom Casmurro foi cancelado por victor." + RODAPE]
    assert para(banco, TEL_VICTOR) == []


def test_devolucao_informada_avisa_o_dono_e_confirmacao_avisa_quem_pegou(simulador, cena, dono, ana, banco):
    minha_conta(dono, telefone=TEL_VICTOR, avisos_whatsapp=True)
    minha_conta(ana, telefone=TEL_CONTA_ANA, avisos_whatsapp=True)
    ligar(dono, cena["contato"], ana)
    emprestimo = emprestar(dono, cena["livro"], cena["contato"], "2026-11-02", 15)
    with banco, banco.cursor() as cur:
        cur.execute("DELETE FROM mensagem_whatsapp")
    resposta = ana.post(f"/peguei-emprestado/{emprestimo}/devolucao", files={"foto": ("f.png", png(), "image/png")})
    assert resposta.status_code == 200, resposta.json()
    assert para(banco, TEL_VICTOR) == [
        "Ana Souza informou que devolveu Dom Casmurro. Confirme em "
        f"{FRONT}/emprestimos/{emprestimo}?comunidade={dono.comunidade_id}." + RODAPE
    ]
    assert para(banco, TEL_CONTA_ANA) == []
    dono.post(f"/emprestimos/{emprestimo}/devolucao", json={"estado_conservacao_retorno": "Bom"})
    assert para(banco, TEL_CONTA_ANA) == ["Devolução de Dom Casmurro confirmada. Obrigado!" + RODAPE]


# --- pedidos "Quero pegar" -----------------------------------------------------------------------


def test_pedido_criado_aprovado_e_recusado(simulador, dono, ana, banco):
    minha_conta(dono, telefone=TEL_VICTOR, avisos_whatsapp=True)
    minha_conta(ana, telefone=TEL_CONTA_ANA, avisos_whatsapp=True)
    livro = novo_objeto(dono, "Dom Casmurro")
    cid = dono.comunidade_id
    pedido = ana.post(f"/comunidade/objetos/{livro}/pedidos", json={"dias": 7}).json()["id"]
    assert para(banco, TEL_VICTOR) == [f"ana quer pegar Dom Casmurro por 7 dias.\nVeja: {FRONT}/objetos/{livro}?comunidade={cid}" + RODAPE]
    # a aprovação cria o empréstimo (revisão de 22/12): quem pediu recebe UMA mensagem, com o início
    # e a data limite e o link do empréstimo; não recebe também o "registrou no Empresta Aí que te emprestou"
    resposta = dono.post(f"/pedidos/{pedido}/aprovacao")
    assert resposta.status_code == 200, resposta.json()
    emprestimo = resposta.json()["emprestimo"]["id"]
    assert para(banco, TEL_CONTA_ANA) == [
        "Seu pedido para pegar Dom Casmurro foi aprovado por victor. O empréstimo começa hoje: devolver até 09/11/2026."
        f"\nVeja: {FRONT}/peguei-emprestado/{emprestimo}?comunidade={cid}" + RODAPE
    ]
    # o dono recebe o "Empréstimo registrado" de sempre
    assert para(banco, TEL_VICTOR)[-1] == (
        f"Empréstimo registrado: Dom Casmurro com ana, até 09/11/2026.\nVeja: {FRONT}/emprestimos/{emprestimo}?comunidade={cid}"
        + RODAPE
    )
    outro = ana.post(f"/comunidade/objetos/{livro}/pedidos", json={"dias": 7}).json()["id"]
    assert dono.post(f"/pedidos/{outro}/recusa").status_code == 200
    assert para(banco, TEL_CONTA_ANA)[-1] == (
        f"Seu pedido para pegar Dom Casmurro foi recusado por victor.\nVeja: {FRONT}/comunidade?comunidade={cid}" + RODAPE
    )
    eventos = [m["evento"] for m in mensagens(banco)]
    assert eventos == ["pedido_criado", "emprestimo_registrado", "pedido_aprovado", "pedido_criado", "pedido_recusado"]


def test_aprovacao_com_data_que_nao_e_hoje(simulador, dono, ana, banco):
    minha_conta(ana, telefone=TEL_CONTA_ANA, avisos_whatsapp=True)
    livro = novo_objeto(dono, "Dom Casmurro")
    pedido = ana.post(f"/comunidade/objetos/{livro}/pedidos", json={"dias": 7}).json()["id"]
    resposta = dono.post(f"/pedidos/{pedido}/aprovacao", json={"data_emprestimo": "2026-10-30", "prazo_dias": 10})
    assert resposta.status_code == 200, resposta.json()
    emprestimo = resposta.json()["emprestimo"]["id"]
    assert para(banco, TEL_CONTA_ANA) == [
        "Seu pedido para pegar Dom Casmurro foi aprovado por victor. O empréstimo começa em 30/10/2026: devolver até 09/11/2026."
        f"\nVeja: {FRONT}/peguei-emprestado/{emprestimo}?comunidade={dono.comunidade_id}" + RODAPE
    ]


def test_aprovacao_recusada_nao_avisa(simulador, dono, ana, banco):
    minha_conta(dono, telefone=TEL_VICTOR, avisos_whatsapp=True)
    minha_conta(ana, telefone=TEL_CONTA_ANA, avisos_whatsapp=True)
    livro = novo_objeto(dono, "Dom Casmurro")
    pedido = ana.post(f"/comunidade/objetos/{livro}/pedidos", json={"dias": 7}).json()["id"]
    assert dono.post(f"/pedidos/{pedido}/aprovacao", json={"prazo_dias": 0}).status_code == 422
    assert [m["evento"] for m in mensagens(banco)] == ["pedido_criado"]


def test_registrar_do_pedido_antigo_avisa_como_registro(simulador, dono, ana, banco):
    """O `POST /pedidos/{id}/emprestimo` (pedido antigo) segue com os avisos do registro comum."""
    from conftest import na_comunidade

    minha_conta(ana, telefone=TEL_CONTA_ANA, avisos_whatsapp=True)
    livro = novo_objeto(dono, "Dom Casmurro")
    pedido = ana.post(f"/comunidade/objetos/{livro}/pedidos", json={"dias": 7}).json()["id"]
    with na_comunidade(banco, dono.comunidade_id) as cur:
        cur.execute("UPDATE pedido_emprestimo SET situacao = 'Aprovado', respondido_em = now() WHERE id = %s", (pedido,))
    resposta = dono.post(f"/pedidos/{pedido}/emprestimo")
    assert resposta.status_code == 201, resposta.json()
    emprestimo = resposta.json()["emprestimo"]["id"]
    assert para(banco, TEL_CONTA_ANA) == [
        "victor registrou no Empresta Aí que te emprestou Dom Casmurro. Devolver até 09/11/2026."
        f"\nVeja: {FRONT}/peguei-emprestado/{emprestimo}?comunidade={dono.comunidade_id}" + RODAPE
    ]


def test_pedido_sem_avisos_do_dono_nao_enfileira(simulador, dono, ana, banco):
    livro = novo_objeto(dono, "Dom Casmurro")
    ana.post(f"/comunidade/objetos/{livro}/pedidos", json={"dias": 7})
    assert mensagens(banco) == []


# --- fila: interfaces usadas pelo menu -----------------------------------------------------------


def test_enfileirar_entrada_ignora_descadastro_e_saida_respeita(simulador, banco):
    with banco, banco.cursor() as cur:
        fila.descadastrar(cur, TEL_ANA)
        assert fila.descadastrado(cur, "551187654321") is True
        fila.enfileirar(cur, TEL_ANA, "SAIR", "menu", direcao="entrada")
        fila.enfileirar(cur, TEL_ANA, "oi", "menu")
    assert [(m["direcao"], m["texto"]) for m in mensagens(banco)] == [("entrada", "SAIR")]


def test_buscar_conta_e_contatos_por_telefone(simulador, cena, dono, ana, banco, criar_conta):
    minha_conta(ana, telefone=TEL_CONTA_ANA)
    with banco, banco.cursor() as cur:
        conta = fila.buscar_conta_por_telefone(cur, "552199998888")  # sem o 9º dígito
        assert conta["username"] == "ana" and str(conta["id"]) == ana.conta_id
        assert fila.buscar_conta_por_telefone(cur, "5511000000000") is None
        [contato] = fila.buscar_contatos_por_telefone(cur, "551187654321")
        assert str(contato["contato_id"]) == cena["contato"]
        assert (contato["nome"], contato["conta_ligada_id"]) == ("Ana Souza", None)
        assert str(contato["comunidade_id"]) == dono.comunidade_id
    ligar(dono, cena["contato"], ana)
    dono.put(f"/contatos/{cena['contato']}", json={"nome": "Ana Souza", "telefone": "21 99999-8888"})
    with banco, banco.cursor() as cur:
        assert fila.buscar_contatos_por_telefone(cur, TEL_ANA) == []
        [contato] = fila.buscar_contatos_por_telefone(cur, TEL_CONTA_ANA)
        assert str(contato["conta_ligada_id"]) == ana.conta_id
    dono.delete(f"/contatos/{cena['contato']}")
    with banco, banco.cursor() as cur:
        assert fila.buscar_contatos_por_telefone(cur, TEL_CONTA_ANA) == []


def test_listar_telefones(simulador, cena, dono, ana, banco):
    minha_conta(ana, telefone=TEL_CONTA_ANA)
    novo_contato(dono, "Ana de novo", telefone="11 98765-4321")  # mesmo telefone: não repete
    with banco, banco.cursor() as cur:
        itens = fila.listar_telefones(cur)
    assert [(i["telefone"], i["tipo"]) for i in itens] == [(TEL_ANA, "contato"), (TEL_CONTA_ANA, "conta")]
    assert itens[0]["nome"] in ("Ana Souza", "Ana de novo") and itens[1]["nome"] == "ana"


def test_link(monkeypatch):
    monkeypatch.setenv("FRONTEND_URL", "http://x.teste/")
    assert fila.link("/comunidade", "abc") == "http://x.teste/comunidade?comunidade=abc"
    monkeypatch.delenv("FRONTEND_URL")
    assert fila.link("/objetos", "abc") == "http://localhost:5173/objetos?comunidade=abc"


@pytest.mark.parametrize(("valor", "esperado"), [(None, "desligado"), ("SIMULADOR", "simulador"), ("waha", "waha"),
                                                 ("outro", "desligado")])
def test_modo(monkeypatch, valor, esperado):
    if valor is None:
        monkeypatch.delenv("WHATSAPP_MODO", raising=False)
    else:
        monkeypatch.setenv("WHATSAPP_MODO", valor)
    assert fila.modo() == esperado
