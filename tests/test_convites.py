"""Convite e ligação: o dono gera um código no contato; quem pegou emprestado o usa e passa a ver
os empréstimos daquele contato. Código de uso único, válido por 7 dias, trocado ao gerar de novo."""

import re

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.nucleo.convites import ALFABETO, formatar_codigo, gerar_codigo, normalizar_codigo
from conftest import entrar_api
from test_acervo import erro, novo_contato

cliente = TestClient(app)
INVALIDO = "Código de convite inválido ou expirado"


def conta_contato(criar_conta, username="ana"):
    criar_conta(f"{username}@exemplo.com", username, "senha-forte-10", perfil="Contato")
    return entrar_api(username, "senha-forte-10")


def convite(dono, contato_id):
    resposta = dono.post(f"/contatos/{contato_id}/convite")
    assert resposta.status_code == 200, resposta.json()
    return resposta.json()


def usar(api, codigo):
    return api.post("/peguei-emprestado/ligacoes", json={"codigo": codigo})


# --- código (puro) ----------------------------------------------------------------------------


def test_codigo_tem_8_caracteres_sem_confundiveis():
    for _ in range(200):
        codigo = gerar_codigo()
        assert len(codigo) == 8 and set(codigo) <= set(ALFABETO)
    assert not set("01IOL") & set(ALFABETO)
    assert formatar_codigo("K7PM29QX") == "K7PM-29QX"
    assert normalizar_codigo(" k7pm-29qx ") == normalizar_codigo("K7PM 29QX") == "K7PM29QX"


# --- lado do dono -----------------------------------------------------------------------------


def test_gerar_convite(dono, hoje):
    ana = novo_contato(dono, "Ana Souza")
    corpo = convite(dono, ana)
    assert re.fullmatch(r"[A-Z2-9]{4}-[A-Z2-9]{4}", corpo["codigo"])
    assert corpo["expira_em"].startswith("2026-11-09")  # hoje 02/11/2026 + 7 dias
    assert corpo["texto"] == (
        f"Use o código {corpo['codigo']} no Empresta Aí para ver o que você pegou emprestado de victor."
        " Vale até 09/11/2026."
    )
    item = dono.get(f"/contatos/{ana}").json()
    assert item["usa_o_sistema"] is False
    assert item["convite"] == {"codigo": corpo["codigo"], "expira_em": corpo["expira_em"]}
    assert dono.get("/contatos").json()["itens"][0]["convite"]["codigo"] == corpo["codigo"]


def test_convite_vencido_some_do_contato(dono, hoje):
    ana = novo_contato(dono, "Ana Souza")
    convite(dono, ana)
    hoje("2026-11-10")
    assert dono.get(f"/contatos/{ana}").json()["convite"] is None


def test_contato_de_outra_conta_404(dono, criar_conta):
    ana = novo_contato(dono, "Ana Souza")
    criar_conta("bia@exemplo.com", "bia", "senha-forte-10")
    bia = entrar_api("bia", "senha-forte-10")
    assert erro(bia.post(f"/contatos/{ana}/convite"), 404) == "Contato não encontrado"
    assert erro(bia.delete(f"/contatos/{ana}/ligacao"), 404) == "Contato não encontrado"


# --- usar o código ----------------------------------------------------------------------------


def test_usar_codigo_liga_a_conta(dono, criar_conta):
    contato = novo_contato(dono, "Ana Souza")
    codigo = convite(dono, contato)["codigo"]
    ana = conta_contato(criar_conta)
    resposta = usar(ana, codigo.lower().replace("-", " "))
    assert resposta.status_code == 200, resposta.json()
    assert resposta.json() == {"dono": {"username": "victor"}}
    item = dono.get(f"/contatos/{contato}").json()
    assert (item["usa_o_sistema"], item["convite"]) == (True, None)
    assert erro(usar(ana, codigo)) == INVALIDO  # uso único


def test_codigo_vazio(dono, criar_conta):
    ana = conta_contato(criar_conta)
    assert erro(usar(ana, "  ")) == "Informe o código do convite"


def test_codigo_vencido(dono, criar_conta, hoje):
    codigo = convite(dono, novo_contato(dono, "Ana Souza"))["codigo"]
    ana = conta_contato(criar_conta)
    hoje("2026-11-10")
    assert erro(usar(ana, codigo)) == INVALIDO


def test_gerar_de_novo_troca_o_codigo(dono, criar_conta):
    contato = novo_contato(dono, "Ana Souza")
    antigo = convite(dono, contato)["codigo"]
    novo = convite(dono, contato)["codigo"]
    assert novo != antigo
    ana = conta_contato(criar_conta)
    assert erro(usar(ana, antigo)) == INVALIDO
    assert usar(ana, novo).status_code == 200


def test_contato_ligado_nao_gera_convite_e_desfazer_libera(dono, criar_conta):
    contato = novo_contato(dono, "Ana Souza")
    codigo = convite(dono, contato)["codigo"]
    ana = conta_contato(criar_conta)
    usar(ana, codigo)
    assert erro(dono.post(f"/contatos/{contato}/convite"), 409) == (
        "Este contato já usa o sistema. Desfaça a ligação para gerar outro convite"
    )
    assert dono.delete(f"/contatos/{contato}/ligacao").status_code == 204
    assert dono.get(f"/contatos/{contato}").json()["usa_o_sistema"] is False
    assert erro(usar(ana, codigo)) == INVALIDO  # o código antigo não volta a valer
    assert usar(ana, convite(dono, contato)["codigo"]).status_code == 200


def test_desfazer_apaga_convite_pendente(dono):
    contato = novo_contato(dono, "Ana Souza")
    convite(dono, contato)
    assert dono.delete(f"/contatos/{contato}/ligacao").status_code == 204
    assert dono.get(f"/contatos/{contato}").json()["convite"] is None


def test_nao_usa_convite_de_contato_proprio(dono):
    codigo = convite(dono, novo_contato(dono, "Eu mesmo"))["codigo"]
    assert erro(usar(dono, codigo)) == "Você não pode usar o convite de um contato seu"


def test_um_contato_por_dono_e_varios_donos(dono, criar_conta):
    c1, c2 = novo_contato(dono, "Ana Souza"), novo_contato(dono, "Ana (trabalho)")
    ana = conta_contato(criar_conta)
    usar(ana, convite(dono, c1)["codigo"])
    assert erro(usar(ana, convite(dono, c2)["codigo"]), 409) == "Sua conta já está ligada a um contato deste dono"
    criar_conta("bia@exemplo.com", "bia", "senha-forte-10")
    bia = entrar_api("bia", "senha-forte-10")
    assert usar(ana, convite(bia, novo_contato(bia, "Ana"))["codigo"]).json() == {"dono": {"username": "bia"}}


def test_excluir_contato_desfaz_a_ligacao(dono, criar_conta, banco):
    contato = novo_contato(dono, "Ana Souza")
    ana = conta_contato(criar_conta)
    usar(ana, convite(dono, contato)["codigo"])
    assert dono.delete(f"/contatos/{contato}").status_code == 204
    with banco.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM contato WHERE conta_ligada_id IS NOT NULL")
        assert cur.fetchone()["n"] == 0


def test_limite_de_tentativas(dono, criar_conta, hoje):
    ana = conta_contato(criar_conta)
    for _ in range(10):
        assert erro(usar(ana, "AAAA-AAAA")) == INVALIDO
    codigo = convite(dono, novo_contato(dono, "Ana Souza"))["codigo"]
    assert erro(usar(ana, codigo), 429) == "Muitas tentativas. Tente novamente mais tarde"
    hoje("2026-11-02", "13:01")  # passou 1 hora
    assert usar(ana, codigo).status_code == 200


def test_contato_sem_permissao_de_usar_codigo(dono, criar_conta):
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    admin = entrar_api("admin", "admin123")
    marcas = admin.get("/permissoes/Contato").json()
    marcas["peguei_emprestado"]["cadastrar"] = False
    admin.put("/permissoes/Contato", json=marcas)
    ana = conta_contato(criar_conta)
    assert usar(ana, "AAAA-AAAA").status_code == 403


# --- criar conta com código -------------------------------------------------------------------

NOVA = {"email": "ana@exemplo.com", "username": "ana", "senha": "senha-forte-10", "confirmacao_senha": "senha-forte-10"}


def test_criar_conta_com_codigo_ja_liga(dono):
    contato = novo_contato(dono, "Ana Souza")
    codigo = convite(dono, contato)["codigo"]
    resposta = cliente.post("/auth/criar-conta", json={**NOVA, "tipo": "peguei_emprestado", "codigo_convite": codigo})
    assert resposta.status_code == 201, resposta.json()
    assert resposta.json()["perfil"] == "Contato"
    assert dono.get(f"/contatos/{contato}").json()["usa_o_sistema"] is True


def test_criar_conta_com_codigo_invalido_nada_e_salvo(dono):
    resposta = cliente.post(
        "/auth/criar-conta",
        json={**NOVA, "senha": "curta", "confirmacao_senha": "curta", "tipo": "peguei_emprestado", "codigo_convite": "ZZZZ-ZZZZ"},
    )
    assert resposta.status_code == 422
    assert resposta.json()["erros"] == ["A senha deve ter pelo menos 8 caracteres", INVALIDO]
    assert cliente.post("/auth/entrar", json={"login": "ana", "senha": "curta"}).status_code == 401


def test_criar_conta_codigo_vazio_e_ignorado(banco):
    resposta = cliente.post("/auth/criar-conta", json={**NOVA, "tipo": "peguei_emprestado", "codigo_convite": "  "})
    assert resposta.status_code == 201


@pytest.mark.parametrize("codigo", ["ABCD-EFGH", "X"])
def test_criar_conta_sou_dono_nao_aceita_codigo(banco, codigo):
    resposta = cliente.post("/auth/criar-conta", json={**NOVA, "tipo": "dono", "codigo_convite": codigo})
    assert resposta.status_code == 422
    assert resposta.json()["detail"] == "Dados inválidos"


def test_ip_atras_do_proxy(monkeypatch):
    """No Render, o pedido chega pelo proxy: o IP real é o último do X-Forwarded-For (o que o proxy viu)."""
    from starlette.requests import Request

    from app.rotas import peguei_emprestado

    def pedido(xff=None):
        cab = [(b"x-forwarded-for", xff.encode())] if xff else []
        return Request({"type": "http", "headers": cab, "client": ("10.0.0.1", 1234)})

    monkeypatch.setattr(peguei_emprestado, "CONFIAR_PROXY", False)
    assert peguei_emprestado.ip_de(pedido("6.6.6.6, 1.2.3.4")) == "10.0.0.1"
    monkeypatch.setattr(peguei_emprestado, "CONFIAR_PROXY", True)
    assert peguei_emprestado.ip_de(pedido("6.6.6.6, 1.2.3.4")) == "1.2.3.4"  # o primeiro pode ser forjado
    assert peguei_emprestado.ip_de(pedido()) == "10.0.0.1"


def test_admin_ve_a_conta_ligada_ao_contato_e_o_dono_nao(dono, criar_conta):
    contato = novo_contato(dono, "Ana Souza")
    ana = conta_contato(criar_conta)
    usar(ana, convite(dono, contato)["codigo"])
    assert dono.get(f"/contatos/{contato}").json()["conta_ligada"] is None  # o dono só sabe que usa o sistema
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    admin = entrar_api("admin", "admin123")
    esperado = "ana"  # só o nome (de usuário) da conta ligada
    assert admin.get(f"/contatos/{contato}?conta={dono.conta_id}").json()["conta_ligada"] == esperado
    assert admin.get(f"/contatos?conta={dono.conta_id}").json()["itens"][0]["conta_ligada"] == esperado
