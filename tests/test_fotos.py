"""Aceite da RN79: foto opcional do objeto (enviar, ver, trocar, remover; contas separadas)."""

import io

from PIL import Image

from conftest import entrar_api
from test_acervo import emprestar, erro, novo_contato, novo_objeto


def png(cor=(200, 50, 50), tamanho=(120, 90)) -> bytes:
    saida = io.BytesIO()
    Image.new("RGB", tamanho, cor).save(saida, "PNG")
    return saida.getvalue()


def enviar(api, objeto_id, dados=None, nome="foto.png", tipo="image/png", url=None):
    return api.put(url or f"/objetos/{objeto_id}/foto", files={"foto": (nome, dados or png(), tipo)})


def admin_de(criar_conta):
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    return entrar_api("admin", "admin123")


def test_objeto_sem_foto_tem_foto_atualizada_em_nula(dono):
    objeto = novo_objeto(dono, "Dom Casmurro")
    assert dono.get(f"/objetos/{objeto}").json()["foto_atualizada_em"] is None
    assert erro(dono.get(f"/objetos/{objeto}/foto"), 404) == "Foto não encontrada"


def test_envia_e_ve_a_foto(dono):
    objeto = novo_objeto(dono, "Dom Casmurro")
    resposta = enviar(dono, objeto)
    assert resposta.status_code == 200, resposta.json()
    versao = resposta.json()["foto_atualizada_em"]
    assert versao
    assert resposta.json()["nome"] == "Dom Casmurro"  # devolve o objeto com status
    assert dono.get(f"/objetos/{objeto}").json()["foto_atualizada_em"] == versao
    assert dono.get("/objetos").json()["itens"][0]["foto_atualizada_em"] == versao

    foto = dono.get(f"/objetos/{objeto}/foto")
    assert foto.status_code == 200
    assert foto.headers["content-type"] == "image/webp"
    # a URL não muda com a versão: o navegador não pode guardar a foto (trocada ou de outra sessão)
    assert foto.headers["cache-control"] == "private, no-store"
    img = Image.open(io.BytesIO(foto.content))
    assert (img.format, img.size) == ("WEBP", (120, 90))


def test_emprestimo_traz_foto_e_categoria_do_objeto(dono):
    objeto = novo_objeto(dono, "Zelda", categoria="Video game")
    emp = emprestar(dono, objeto, novo_contato(dono, "Ana Souza"), "2026-11-02", 7)
    assert dono.get(f"/emprestimos/{emp}").json()["objeto"] == {
        "id": objeto,
        "nome": "Zelda",
        "categoria": "Video game",
        "foto_atualizada_em": None,
    }
    versao = enviar(dono, objeto).json()["foto_atualizada_em"]
    assert dono.get(f"/emprestimos/{emp}").json()["objeto"]["foto_atualizada_em"] == versao
    assert dono.get("/emprestimos").json()["itens"][0]["objeto"]["foto_atualizada_em"] == versao


def test_trocar_a_foto_muda_a_versao_e_o_conteudo(dono):
    objeto = novo_objeto(dono, "Dom Casmurro")
    primeira = enviar(dono, objeto, png((255, 0, 0))).json()["foto_atualizada_em"]
    antes = dono.get(f"/objetos/{objeto}/foto").content
    segunda = enviar(dono, objeto, png((0, 0, 255))).json()["foto_atualizada_em"]
    assert segunda != primeira
    assert dono.get(f"/objetos/{objeto}/foto").content != antes


def test_remover_a_foto(dono):
    objeto = novo_objeto(dono, "Dom Casmurro")
    enviar(dono, objeto)
    assert dono.delete(f"/objetos/{objeto}/foto").status_code == 204
    assert erro(dono.get(f"/objetos/{objeto}/foto"), 404) == "Foto não encontrada"
    assert dono.get(f"/objetos/{objeto}").json()["foto_atualizada_em"] is None
    assert dono.delete(f"/objetos/{objeto}/foto").status_code == 204  # remover sem foto não é erro


def test_arquivo_que_nao_e_imagem_e_recusado_mesmo_com_nome_e_tipo_de_imagem(dono):
    objeto = novo_objeto(dono, "Dom Casmurro")
    resposta = enviar(dono, objeto, b"so texto", nome="foto.jpg", tipo="image/jpeg")
    assert erro(resposta) == "A foto deve ser uma imagem JPEG, PNG ou WebP"
    assert resposta.json()["erros"] == ["A foto deve ser uma imagem JPEG, PNG ou WebP"]
    assert dono.get(f"/objetos/{objeto}").json()["foto_atualizada_em"] is None


def test_foto_grande_demais_e_recusada(dono):
    objeto = novo_objeto(dono, "Dom Casmurro")
    resposta = enviar(dono, objeto, b"\x89PNG" + b"0" * (5 * 1024 * 1024))
    assert erro(resposta) == "A foto deve ter até 5 MB"


def test_envio_sem_o_campo_foto(dono):
    objeto = novo_objeto(dono, "Dom Casmurro")
    assert erro(dono.put(f"/objetos/{objeto}/foto", files={"outro": ("a.png", png(), "image/png")})) == "Dados inválidos"


def test_objeto_inexistente(dono):
    falso = "00000000-0000-0000-0000-000000000000"
    assert erro(enviar(dono, falso), 404) == "Objeto não encontrado"
    assert erro(dono.get(f"/objetos/{falso}/foto"), 404) == "Objeto não encontrado"


def test_outra_conta_nao_ve_nem_mexe_na_foto(dono, criar_conta):
    objeto = novo_objeto(dono, "Dom Casmurro")
    enviar(dono, objeto)
    criar_conta("bia@exemplo.com", "bia", "senha-forte-10")
    bia = entrar_api("bia", "senha-forte-10")
    assert erro(bia.get(f"/objetos/{objeto}/foto"), 404) == "Objeto não encontrado"
    assert erro(enviar(bia, objeto), 404) == "Objeto não encontrado"
    assert erro(bia.delete(f"/objetos/{objeto}/foto"), 404) == "Objeto não encontrado"
    assert dono.get(f"/objetos/{objeto}/foto").status_code == 200  # continua lá


def test_admin_envia_e_ve_na_conta_escolhida(dono, criar_conta):
    admin = admin_de(criar_conta)
    objeto = novo_objeto(dono, "Dom Casmurro")
    resposta = enviar(admin, objeto, url=f"/objetos/{objeto}/foto?conta={dono.conta_id}")
    assert resposta.status_code == 200, resposta.json()
    assert admin.get(f"/objetos/{objeto}/foto?conta={dono.conta_id}").status_code == 200
    assert dono.get(f"/objetos/{objeto}/foto").status_code == 200


def test_enviar_e_remover_exigem_editar_e_ver_exige_consultar(dono, criar_conta):
    admin = admin_de(criar_conta)
    objeto = novo_objeto(dono, "Dom Casmurro")
    enviar(dono, objeto)
    marcas = admin.get("/permissoes/Dono").json()
    marcas["objetos"]["editar"] = False
    admin.put("/permissoes/Dono", json=marcas)
    proibido = "Você não tem permissão para esta ação"
    assert erro(enviar(dono, objeto), 403) == proibido
    assert erro(dono.delete(f"/objetos/{objeto}/foto"), 403) == proibido
    assert dono.get(f"/objetos/{objeto}/foto").status_code == 200
    marcas["objetos"]["consultar"] = False
    admin.put("/permissoes/Dono", json=marcas)
    assert erro(dono.get(f"/objetos/{objeto}/foto"), 403) == proibido


def test_excluir_o_objeto_apaga_a_foto(dono, banco):
    objeto = novo_objeto(dono, "Dom Casmurro")
    enviar(dono, objeto)
    assert dono.delete(f"/objetos/{objeto}").status_code == 204
    with banco.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM objeto_foto")
        assert cur.fetchone()["n"] == 0
