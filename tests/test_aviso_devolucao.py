"""Devolução informada por quem pegou emprestado, com foto obrigatória; o dono confirma (registra a
devolução com a data informada) ou recusa. Foto opcional na devolução registrada pelo dono."""

import io

import pytest
from PIL import Image

from conftest import entrar_api
from test_acervo import emprestar, erro, novo_contato, novo_objeto

URL = "/peguei-emprestado"


def png(cor=(200, 50, 50)) -> bytes:
    saida = io.BytesIO()
    Image.new("RGB", (60, 40), cor).save(saida, "PNG")
    return saida.getvalue()


def informar(api, emp, foto=True, **campos):
    arquivos = {"foto": ("devolucao.png", png(), "image/png")} if foto else None
    return api.post(f"{URL}/{emp}/devolucao", data={k: v for k, v in campos.items() if v is not None}, files=arquivos)


@pytest.fixture
def cena(dono, criar_conta, hoje):
    """Ana (perfil Contato, ligada) pegou o livro do victor em 02/11 por 10 dias (limite 12/11)."""
    criar_conta("ana@exemplo.com", "ana", "senha-forte-10", perfil="Contato")
    ana = entrar_api("ana", "senha-forte-10")
    contato = novo_contato(dono, "Ana Souza")
    codigo = dono.post(f"/contatos/{contato}/convite").json()["codigo"]
    ana.post(f"{URL}/ligacoes", json={"codigo": codigo})
    emp = emprestar(dono, novo_objeto(dono, "Dom Casmurro"), contato, "2026-11-02", 10)
    return {"ana": ana, "emp": emp, "contato": contato}


def test_informar_devolucao_e_dono_confirma_sem_atraso(cena, dono, hoje):
    ana, emp = cena["ana"], cena["emp"]
    hoje("2026-11-10")
    resposta = informar(ana, emp, comentario="Deixei na portaria")
    assert resposta.status_code == 200, resposta.json()
    item = resposta.json()
    assert item["aviso_devolucao"]["data_devolucao"] == "2026-11-10"
    assert item["aviso_devolucao"]["comentario"] == "Deixei na portaria"
    assert item["pode_informar_devolucao"] is False
    assert item["situacao"] == "Ativo"  # o aviso não encerra

    do_dono = dono.get(f"/emprestimos/{emp}").json()
    assert do_dono["aviso_devolucao"]["username"] == "ana"
    assert do_dono["aviso_devolucao"]["data_devolucao"] == "2026-11-10"
    assert do_dono["acoes"]["confirmar_devolucao"] is True and do_dono["acoes"]["recusar_aviso"] is True
    assert dono.get(f"/emprestimos/{emp}/foto-aviso").headers["content-type"] == "image/webp"

    hoje("2026-11-17")  # o dono só confirma 5 dias depois do limite
    confirmada = dono.post(f"/emprestimos/{emp}/devolucao", json={"estado_conservacao_retorno": "Bom"})
    assert confirmada.status_code == 200, confirmada.json()
    corpo = confirmada.json()
    assert (corpo["situacao"], corpo["data_devolucao"], corpo["dias_atraso_devolucao"]) == ("Devolvido", "2026-11-10", 0)
    assert corpo["aviso_devolucao"] is None and corpo["tem_foto_devolucao"] is True
    assert dono.get(f"/emprestimos/{emp}/foto-devolucao").status_code == 200
    vista = ana.get(f"{URL}/{emp}").json()
    assert (vista["situacao"], vista["tem_foto_devolucao"]) == ("Devolvido", True)
    assert ana.get(f"{URL}/{emp}/foto-devolucao").headers["content-type"] == "image/webp"


def test_foto_e_obrigatoria_e_erros_juntos(cena, hoje):
    hoje("2026-11-05")
    resposta = informar(cena["ana"], cena["emp"], foto=False, data_devolucao="2026-11-30", comentario="x" * 501)
    assert resposta.status_code == 422
    assert resposta.json()["erros"] == [
        "Anexe uma foto do objeto", "A data de devolução não pode ser futura", "O comentário deve ter até 500 caracteres",
    ]


def test_arquivo_que_nao_e_imagem(cena):
    resposta = cena["ana"].post(f"{URL}/{cena['emp']}/devolucao", files={"foto": ("a.jpg", b"texto", "image/jpeg")})
    assert erro(resposta) == "A foto deve ser uma imagem JPEG, PNG ou WebP"


def test_aviso_duplicado_e_encerrado(cena, dono):
    assert informar(cena["ana"], cena["emp"]).status_code == 200
    assert erro(informar(cena["ana"], cena["emp"]), 409) == "A devolução deste empréstimo já foi informada"
    dono.post(f"/emprestimos/{cena['emp']}/devolucao", json={"estado_conservacao_retorno": "Bom"})
    assert erro(informar(cena["ana"], cena["emp"]), 409) == "Este empréstimo já foi encerrado"


def test_dono_recusa_o_aviso(cena, dono, hoje):
    hoje("2026-11-05")
    informar(cena["ana"], cena["emp"])
    hoje("2026-11-07")  # o dono só recusa dois dias depois
    assert dono.delete(f"/emprestimos/{cena['emp']}/aviso-devolucao").status_code == 204
    assert dono.get(f"/emprestimos/{cena['emp']}").json()["aviso_devolucao"] is None
    vista = cena["ana"].get(f"{URL}/{cena['emp']}").json()
    assert vista["aviso_devolucao"] is None
    assert vista["aviso_recusado_em"].startswith("2026-11-07")
    assert vista["aviso_recusado_informado_em"].startswith("2026-11-05")  # a frase usa quando foi informada
    assert vista["pode_informar_devolucao"] is True
    novo = informar(cena["ana"], cena["emp"]).json()
    assert novo["aviso_recusado_em"] is None and novo["aviso_devolucao"]


def test_nao_devolucao_descarta_o_aviso(cena, dono, banco):
    informar(cena["ana"], cena["emp"])
    dono.post(f"/emprestimos/{cena['emp']}/nao-devolucao", json={"motivo": "Não voltou de verdade"})
    with banco.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM aviso_devolucao")
        assert cur.fetchone()["n"] == 0
    assert cena["ana"].get(f"{URL}/{cena['emp']}").json()["situacao"] == "Não devolvido"


def test_dono_registra_com_foto_opcional(dono):
    emp = emprestar(dono, novo_objeto(dono, "Abbey Road", categoria="CD"), novo_contato(dono, "Bruno"), "2026-11-02", 5)
    resposta = dono.post(
        f"/emprestimos/{emp}/devolucao",
        data={"estado_conservacao_retorno": "Regular", "solicitada_pelo_dono": "false"},
        files={"foto": ("d.png", png(), "image/png")},
    )
    assert resposta.status_code == 200, resposta.json()
    assert (resposta.json()["estado_retorno"], resposta.json()["tem_foto_devolucao"]) == ("Regular", True)
    sem = emprestar(dono, novo_objeto(dono, "Revolver", categoria="CD"), novo_contato(dono, "Carla"), "2026-11-02", 5)
    assert dono.post(f"/emprestimos/{sem}/devolucao", json={"estado_conservacao_retorno": "Bom"}).json()["tem_foto_devolucao"] is False
    assert erro(dono.get(f"/emprestimos/{sem}/foto-devolucao"), 404) == "Foto não encontrada"


def test_multipart_do_dono_com_erros_de_regra(dono):
    emp = emprestar(dono, novo_objeto(dono, "Abbey Road", categoria="CD"), novo_contato(dono, "Bruno"), "2026-11-02", 5)
    resposta = dono.post(f"/emprestimos/{emp}/devolucao", data={"estado_conservacao_retorno": ""}, files={"foto": ("d.png", png(), "image/png")})
    assert resposta.json()["erros"] == ["Informe o estado de conservação no retorno"]


def test_isolamento_das_fotos_e_do_aviso(cena, criar_conta):
    informar(cena["ana"], cena["emp"])
    criar_conta("bia@exemplo.com", "bia", "senha-forte-10", perfil="Contato")
    bia = entrar_api("bia", "senha-forte-10")
    for caminho in ("foto-aviso", "foto-devolucao"):
        assert bia.get(f"{URL}/{cena['emp']}/{caminho}").status_code == 404
    assert erro(informar(bia, cena["emp"]), 404) == "Empréstimo não encontrado"
    criar_conta("carla@exemplo.com", "carla", "senha-forte-10")
    carla = entrar_api("carla", "senha-forte-10")
    assert carla.get(f"/emprestimos/{cena['emp']}/foto-aviso").status_code == 404


def test_sem_permissao_de_informar(cena, criar_conta):
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    admin = entrar_api("admin", "admin123")
    marcas = admin.get("/permissoes/Contato").json()
    marcas["peguei_emprestado"]["cadastrar"] = False
    admin.put("/permissoes/Contato", json=marcas)
    assert informar(cena["ana"], cena["emp"]).status_code == 403


def test_historico_do_objeto_indica_foto_da_devolucao(dono):
    objeto = novo_objeto(dono, "Abbey Road", categoria="CD")
    emp = emprestar(dono, objeto, novo_contato(dono, "Bruno"), "2026-11-02", 5)
    dono.post(f"/emprestimos/{emp}/devolucao", data={"estado_conservacao_retorno": "Bom"}, files={"foto": ("d.png", png(), "image/png")})
    assert dono.get(f"/objetos/{objeto}/historico").json()["itens"][0]["tem_foto_devolucao"] is True
