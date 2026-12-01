"""Área "Peguei emprestado": quem pegou emprestado vê os empréstimos dos contatos ligados à conta
dele (em aberto e histórico), com o dono de cada um, e nada mais do dono."""

import io

import pytest
from PIL import Image

from conftest import entrar_api
from test_acervo import emprestar, erro, novo_contato, novo_objeto

URL = "/peguei-emprestado"
SEM_LIGACAO = "Você ainda não tem empréstimos ligados à sua conta. Peça ao dono o código do convite."


def ligar(dono, contato_id, quem):
    codigo = dono.post(f"/contatos/{contato_id}/convite").json()["codigo"]
    resposta = quem.post(f"{URL}/ligacoes", json={"codigo": codigo})
    assert resposta.status_code == 200, resposta.json()


@pytest.fixture
def ana(criar_conta):
    conta = criar_conta("ana@exemplo.com", "ana", "senha-forte-10", perfil="Contato")
    api = entrar_api("ana", "senha-forte-10")
    api.conta_id = str(conta["id"])
    return api


@pytest.fixture
def cenario(dono, ana):
    """victor emprestou 3 coisas à Ana (contato ligado): 2 em aberto e 1 devolvida."""
    contato = novo_contato(dono, "Ana Souza", telefone="(11) 98765-4321", observacao="Sempre atrasa")
    ligar(dono, contato, ana)
    livro = novo_objeto(dono, "Dom Casmurro")
    furadeira = dono.post("/objetos", json={
        "nome": "Furadeira", "categoria": "Ferramentas", "estado_conservacao": "Bom", "observacao": "220 V",
    }).json()["id"]
    cd = novo_objeto(dono, "Abbey Road", categoria="CD")
    e_cd = emprestar(dono, cd, contato, "2026-10-01", 5)
    dono.post(f"/emprestimos/{e_cd}/devolucao", json={"data_devolucao": "2026-10-04", "estado_conservacao_retorno": "Bom"})
    e_livro = emprestar(dono, livro, contato, "2026-11-02", 20)
    e_fur = dono.post("/emprestimos", json={
        "objeto_id": furadeira, "contato_id": contato, "data_emprestimo": "2026-11-02", "prazo_dias": 5,
        "observacao": "Devolver com a maleta",
    }).json()["id"]
    return {"contato": contato, "livro": e_livro, "furadeira": e_fur, "cd": e_cd, "objeto_furadeira": furadeira}


def test_lista_em_aberto_e_historico(cenario, ana):
    corpo = ana.get(URL).json()
    assert [i["objeto"]["nome"] for i in corpo["em_aberto"]["itens"]] == ["Furadeira", "Dom Casmurro"]  # por data limite
    assert [i["objeto"]["nome"] for i in corpo["historico"]["itens"]] == ["Abbey Road"]
    assert (corpo["ligacoes"], corpo["mensagem_sem_ligacao"]) == (1, None)
    assert corpo["em_aberto"]["mensagem"] is None and corpo["historico"]["mensagem"] is None
    fur = corpo["em_aberto"]["itens"][0]
    assert fur["objeto"] == {"nome": "Furadeira", "categoria": "Ferramentas", "foto_atualizada_em": None, "observacao": "220 V"}
    assert fur["dono"] == {"username": "victor", "email": "victor@exemplo.com"}
    assert fur["observacao"] == "Devolver com a maleta"
    assert (fur["situacao"], fur["texto_lista"]) == ("Ativo", "07/11/2026 — faltam 5 dias")
    assert fur["pode_informar_devolucao"] is True
    cd = corpo["historico"]["itens"][0]
    assert (cd["situacao"], cd["data_devolucao"], cd["estado_retorno"]) == ("Devolvido", "2026-10-04", "Bom")
    assert cd["pode_informar_devolucao"] is False


def test_nao_mostra_dados_do_dono_alem_do_necessario(cenario, ana):
    lista, detalhe = ana.get(URL).json(), ana.get(f"{URL}/{cenario['livro']}").json()
    itens = lista["em_aberto"]["itens"] + lista["historico"]["itens"] + [detalhe]
    for item in itens:
        for chave in ("conta_id", "contato_id", "contato", "acoes", "confirmacao_exclusao", "objeto_id"):
            assert chave not in item, chave
    texto = str(lista) + str(detalhe)
    for proibido in ("Ana Souza", "98765", "Sempre atrasa"):  # nome, telefone e observação do contato
        assert proibido not in texto, proibido


def test_detalhe(cenario, ana):
    item = ana.get(f"{URL}/{cenario['furadeira']}").json()
    assert item["id"] == cenario["furadeira"]
    assert item["renovacoes"] == []
    assert item["aviso_devolucao"] is None and item["aviso_recusado_em"] is None


def test_renovacoes_aparecem(cenario, dono, ana):
    dono.post(f"/emprestimos/{cenario['livro']}/renovacoes", json={"dias_adicionais": 10})
    assert len(ana.get(f"{URL}/{cenario['livro']}").json()["renovacoes"]) == 1


def test_prazo_usa_o_calendario_do_dono(dono, ana, hoje):
    hoje("2026-11-03")
    contato = novo_contato(dono, "Ana Souza")
    ligar(dono, contato, ana)
    emp = emprestar(dono, novo_objeto(dono, "Dom Casmurro"), contato, "2026-11-03", 7)  # limite terça 10/11
    dono.post("/configuracoes/datas-nao-uteis", json={"data": "2026-11-11", "nome": "Feriado municipal"})
    hoje("2026-11-11")
    do_dono = dono.get(f"/emprestimos/{emp}").json()["texto_prazo"]
    assert ana.get(f"{URL}/{emp}").json()["texto_prazo"] == do_dono
    assert ana.get(f"{URL}/{emp}").json()["situacao"] == "Ativo"


def test_isolamento(cenario, dono, ana, criar_conta):
    criar_conta("bia@exemplo.com", "bia", "senha-forte-10", perfil="Contato")
    bia = entrar_api("bia", "senha-forte-10")
    assert bia.get(URL).json()["em_aberto"]["itens"] == []
    for caminho in (f"{URL}/{cenario['livro']}", f"{URL}/{cenario['livro']}/foto"):
        assert erro(bia.get(caminho), 404) == "Empréstimo não encontrado"
    # ligação desfeita: some tudo, inclusive o histórico
    dono.delete(f"/contatos/{cenario['contato']}/ligacao")
    corpo = ana.get(URL).json()
    assert (corpo["em_aberto"]["itens"], corpo["historico"]["itens"], corpo["ligacoes"]) == ([], [], 0)
    assert erro(ana.get(f"{URL}/{cenario['cd']}"), 404) == "Empréstimo não encontrado"


def test_sem_ligacao_e_ligado_sem_emprestimos(dono, ana):
    corpo = ana.get(URL).json()
    assert (corpo["ligacoes"], corpo["mensagem_sem_ligacao"]) == (0, SEM_LIGACAO)
    ligar(dono, novo_contato(dono, "Ana Souza"), ana)
    corpo = ana.get(URL).json()
    assert corpo["mensagem_sem_ligacao"] is None
    assert corpo["em_aberto"]["mensagem"] == "Nenhum empréstimo em aberto"
    assert corpo["historico"]["mensagem"] == "Nenhum empréstimo encerrado"


def test_dois_donos_e_dono_tambem_usa_a_area(dono, ana, criar_conta):
    criar_conta("bia@exemplo.com", "bia", "senha-forte-10")
    bia = entrar_api("bia", "senha-forte-10")
    for quem, nome in ((dono, "Livro do Victor"), (bia, "Jogo da Bia")):
        contato = novo_contato(quem, "Ana")
        ligar(quem, contato, ana)
        emprestar(quem, novo_objeto(quem, nome), contato, "2026-11-02", 10)
    itens = ana.get(URL).json()["em_aberto"]["itens"]
    assert sorted((i["objeto"]["nome"], i["dono"]["username"]) for i in itens) == [("Jogo da Bia", "bia"), ("Livro do Victor", "victor")]
    # victor (perfil Dono) pegou algo da Bia
    contato_victor = novo_contato(bia, "Victor")
    ligar(bia, contato_victor, dono)
    emprestar(bia, novo_objeto(bia, "Catan"), contato_victor, "2026-11-02", 10)
    assert [i["objeto"]["nome"] for i in dono.get(URL).json()["em_aberto"]["itens"]] == ["Catan"]


def test_admin_ve_a_area_da_conta_escolhida(cenario, ana, criar_conta):
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    admin = entrar_api("admin", "admin123")
    assert admin.get(URL).json()["em_aberto"]["itens"] == []  # a própria, nunca todas juntas
    escolhida = admin.get(f"{URL}?conta={ana.conta_id}").json()
    assert len(escolhida["em_aberto"]["itens"]) == 2
    assert admin.get(f"{URL}/{cenario['livro']}?conta={ana.conta_id}").status_code == 200


def test_foto_do_objeto(cenario, dono, ana):
    assert erro(ana.get(f"{URL}/{cenario['furadeira']}/foto"), 404) == "Foto não encontrada"
    saida = io.BytesIO()
    Image.new("RGB", (40, 30), (10, 200, 10)).save(saida, "PNG")
    dono.put(f"/objetos/{cenario['objeto_furadeira']}/foto", files={"foto": ("f.png", saida.getvalue(), "image/png")})
    foto = ana.get(f"{URL}/{cenario['furadeira']}/foto")
    assert (foto.status_code, foto.headers["content-type"], foto.headers["cache-control"]) == (200, "image/webp", "private, no-store")
    assert ana.get(URL).json()["em_aberto"]["itens"][0]["objeto"]["foto_atualizada_em"]


def test_sem_permissao_de_consultar(cenario, ana, criar_conta):
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    admin = entrar_api("admin", "admin123")
    marcas = admin.get("/permissoes/Contato").json()
    marcas["peguei_emprestado"]["consultar"] = False
    admin.put("/permissoes/Contato", json=marcas)
    assert ana.get(URL).status_code == 403
