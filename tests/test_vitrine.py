"""Vitrine "Objetos da comunidade" (GET /comunidade/objetos e foto) e o filtro `situacao` de /objetos."""

import io

import pytest
from PIL import Image

from conftest import entrar_api
from test_acervo import emprestar, erro, mudar_permissao, novo_contato, novo_objeto
from test_isolamento_rotas import comunidade_b  # noqa: F401  (fixture)

SENHA = "senha-forte-10"
MSG_SITUACAO = "Situação inválida: use Disponível, Emprestado ou Extraviado"


def png() -> bytes:
    saida = io.BytesIO()
    Image.new("RGB", (20, 10), (10, 120, 30)).save(saida, "PNG")
    return saida.getvalue()


@pytest.fixture
def ana(criar_conta, dono):
    """Segunda conta (membro) da mesma comunidade do `dono` (victor)."""
    criar_conta("ana@exemplo.com", "ana", SENHA)
    return entrar_api("ana", SENHA)


def nao_devolvido(api, emprestimo):
    resposta = api.post(f"/emprestimos/{emprestimo}/nao-devolucao", json={"motivo": "Sumiu"})
    assert resposta.status_code == 200, resposta.json()


def test_vitrine_mostra_objetos_de_outros_com_dono_e_volta_ate(dono, ana):
    livro = novo_objeto(ana, "Dom Casmurro")
    zelda = novo_objeto(ana, "Zelda", categoria="Video game")
    emprestar(ana, zelda, novo_contato(ana, "Contato Secreto"), "2026-11-02", 10)
    resposta = dono.get("/comunidade/objetos")
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["mensagem"] is None
    assert "Video game" in corpo["categorias"]
    itens = {i["nome"]: i for i in corpo["itens"]}
    assert [i["nome"] for i in corpo["itens"]] == ["Dom Casmurro", "Zelda"]
    assert itens["Dom Casmurro"]["status"] == "Disponível"
    assert itens["Dom Casmurro"]["volta_ate"] is None
    assert itens["Dom Casmurro"]["id"] == livro
    assert itens["Dom Casmurro"]["dono"]["username"] == "ana"
    assert itens["Dom Casmurro"]["seu"] is False and itens["Dom Casmurro"]["pode_pedir"] is True
    assert itens["Dom Casmurro"]["meu_pedido"] is None
    assert itens["Zelda"]["status"] == "Emprestado"
    assert itens["Zelda"]["volta_ate"] == "2026-11-12"
    assert itens["Zelda"]["atrasado"] is False
    assert itens["Zelda"]["pode_pedir"] is True  # Emprestado também pode ser pedido
    assert "Contato Secreto" not in resposta.text  # nunca o nome do contato


def test_vitrine_atrasado(dono, ana, hoje):
    objeto = novo_objeto(ana, "Livro")
    emprestar(ana, objeto, novo_contato(ana, "Beto"), "2026-10-01", 5)
    item = dono.get("/comunidade/objetos").json()["itens"][0]
    assert item["atrasado"] is True and item["volta_ate"] == "2026-10-06"


def test_vitrine_inclui_os_proprios_marcados_seu(dono, ana):
    novo_objeto(dono, "Meu livro")
    item = dono.get("/comunidade/objetos").json()["itens"][0]
    assert item["seu"] is True and item["pode_pedir"] is False and item["dono"]["username"] == "victor"


def test_extraviado_nao_pode_ser_pedido(dono, ana):
    objeto = novo_objeto(ana, "Livro")
    nao_devolvido(ana, emprestar(ana, objeto, novo_contato(ana, "Beto"), "2026-10-01", 5))
    item = dono.get("/comunidade/objetos").json()["itens"][0]
    assert item["status"] == "Extraviado" and item["pode_pedir"] is False and item["volta_ate"] is None


def test_vitrine_nao_depende_das_permissoes_de_modulo(dono, ana, banco, comunidade):
    novo_objeto(ana, "Livro")
    mudar_permissao(banco, comunidade["id"], "objetos", consultar=False)
    assert dono.get("/objetos").status_code == 403
    assert len(dono.get("/comunidade/objetos").json()["itens"]) == 1


def test_esconde_suspensos_e_pendentes(dono, ana, banco, criar_conta):
    novo_objeto(ana, "Do Ana")
    criar_conta("bruno@exemplo.com", "bruno", SENHA)
    bruno = entrar_api("bruno", SENHA)
    novo_objeto(bruno, "Do Bruno")
    for situacao, conta in (("Suspensa", "ana"), ("Pendente", "bruno")):
        with banco, banco.cursor() as cur:
            cur.execute(
                "UPDATE participacao SET situacao = %s WHERE conta_id = (SELECT id FROM conta WHERE username = %s)",
                (situacao, conta),
            )
    corpo = dono.get("/comunidade/objetos").json()
    assert corpo["itens"] == [] and corpo["mensagem"] == "Nenhum objeto na comunidade"


def test_filtros_e_mensagens(dono, ana):
    livro = novo_objeto(ana, "Dom Casmurro")
    zelda = novo_objeto(ana, "Zelda", categoria="Video game")
    emprestar(ana, zelda, novo_contato(ana, "Beto"), "2026-11-02", 10)
    nomes = lambda url: [i["nome"] for i in dono.get(url).json()["itens"]]  # noqa: E731
    assert nomes("/comunidade/objetos?situacao=Emprestado") == ["Zelda"]
    assert nomes("/comunidade/objetos?situacao=Disponível&situacao=Emprestado") == ["Dom Casmurro", "Zelda"]
    assert nomes("/comunidade/objetos?situacao=") == ["Dom Casmurro", "Zelda"]
    assert nomes("/comunidade/objetos?categoria=Livro") == ["Dom Casmurro"]
    assert nomes("/comunidade/objetos?busca=zélda") == ["Zelda"]
    vazio = dono.get("/comunidade/objetos?situacao=Extraviado").json()
    assert vazio["itens"] == []
    assert vazio["mensagem"] == "Nenhum objeto encontrado para a busca e os filtros escolhidos"
    assert erro(dono.get("/comunidade/objetos?situacao=Perdido")) == MSG_SITUACAO
    assert livro


def test_vitrine_vazia(dono):
    assert dono.get("/comunidade/objetos").json()["mensagem"] == "Nenhum objeto na comunidade"


def test_foto_da_vitrine(dono, ana):
    objeto = novo_objeto(ana, "Livro")
    sem_foto = novo_objeto(ana, "Sem foto")
    assert ana.put(f"/objetos/{objeto}/foto", files={"foto": ("f.png", png(), "image/png")}).status_code == 200
    resposta = dono.get(f"/comunidade/objetos/{objeto}/foto")
    assert resposta.status_code == 200
    assert resposta.headers["content-type"] == "image/webp"
    assert resposta.headers["cache-control"] == "private, no-store"
    assert erro(dono.get(f"/comunidade/objetos/{sem_foto}/foto"), 404) == "Foto não encontrada"
    assert dono.get("/comunidade/objetos").json()["itens"][0]["foto_atualizada_em"]


def test_foto_de_conta_suspensa_404(dono, ana, banco):
    objeto = novo_objeto(ana, "Livro")
    ana.put(f"/objetos/{objeto}/foto", files={"foto": ("f.png", png(), "image/png")})
    with banco, banco.cursor() as cur:
        cur.execute("UPDATE participacao SET situacao = 'Suspensa' WHERE conta_id = (SELECT id FROM conta WHERE username = 'ana')")
    assert erro(dono.get(f"/comunidade/objetos/{objeto}/foto"), 404) == "Objeto não encontrado"


def test_isolamento_entre_comunidades(dono, ana, criar_conta, comunidade_b):
    criar_conta("bia@exemplo.com", "bia", SENHA, comunidade=comunidade_b)
    bia = entrar_api("bia", SENHA, comunidade_b["id"])
    de_b = novo_objeto(bia, "Livro de B")
    bia.put(f"/objetos/{de_b}/foto", files={"foto": ("f.png", png(), "image/png")})
    novo_objeto(ana, "Livro de A")
    assert [i["nome"] for i in dono.get("/comunidade/objetos").json()["itens"]] == ["Livro de A"]
    assert [i["nome"] for i in bia.get("/comunidade/objetos").json()["itens"]] == ["Livro de B"]
    assert erro(dono.get(f"/comunidade/objetos/{de_b}/foto"), 404) == "Objeto não encontrado"


def test_plataforma_sem_participacao_ve_a_vitrine_sem_pedir(dono, ana, criar_conta, comunidade):
    criar_conta("ti@exemplo.com", "equipe_ti", SENHA, perfil="Administrador", situacao=None)
    ti = entrar_api("equipe_ti", SENHA, comunidade["id"])
    objeto = novo_objeto(ana, "Livro")
    item = ti.get("/comunidade/objetos").json()["itens"][0]
    assert item["seu"] is False and item["pode_pedir"] is False
    assert erro(ti.post(f"/comunidade/objetos/{objeto}/pedidos"), 403) == "Você não tem permissão para esta ação"


def test_vitrine_ignora_conta_na_url(dono, ana):
    novo_objeto(ana, "Livro")
    item = dono.get(f"/comunidade/objetos?conta={dono.conta_id}").json()["itens"][0]
    assert item["seu"] is False


def test_objetos_filtra_por_situacao(dono):
    livre = novo_objeto(dono, "Livre")
    emprestado = novo_objeto(dono, "Emprestado")
    emprestar(dono, emprestado, novo_contato(dono, "Beto"), "2026-11-02", 10)
    perdido = novo_objeto(dono, "Perdido")
    nao_devolvido(dono, emprestar(dono, perdido, novo_contato(dono, "Cris"), "2026-10-01", 5))
    nomes = lambda url: [i["nome"] for i in dono.get(url).json()["itens"]]  # noqa: E731
    assert nomes("/objetos") == ["Emprestado", "Livre", "Perdido"]
    assert nomes("/objetos?situacao=Disponível") == ["Livre"]
    assert nomes("/objetos?situacao=Emprestado&situacao=Extraviado") == ["Emprestado", "Perdido"]
    assert nomes("/objetos?situacao=Disponível&situacao=Emprestado&situacao=Extraviado") == ["Emprestado", "Livre", "Perdido"]
    assert dono.get("/objetos?situacao=Extraviado&busca=livre").json()["mensagem"] == (
        "Nenhum objeto encontrado para a busca e o filtro escolhidos"
    )
    assert erro(dono.get("/objetos?situacao=Quebrado")) == MSG_SITUACAO
    assert livre
