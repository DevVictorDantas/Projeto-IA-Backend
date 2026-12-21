"""HU01 (entrar), RN04, RN65, RN66, RN71, RN74–RN76 — contra um PostgreSQL de teste."""

from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient

from app import seguranca
from app.main import app
from app.seguranca import criar_token
from db.criar_banco import criar_admin_se_faltar

cliente = TestClient(app)
MODULOS = ["objetos", "contatos", "emprestimos", "pontos_facultativos", "peguei_emprestado"]


def entrar(login, senha):
    return cliente.post("/auth/entrar", json={"login": login, "senha": senha})


def cabecalho(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def victor(criar_conta):
    return criar_conta("victor@exemplo.com", "victor", "senha-forte-10")


# --- Entrar (HU01, RN75) ------------------------------------------------------


def test_entrar_com_email(victor):
    resposta = entrar("victor@exemplo.com", "senha-forte-10")
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["token_type"] == "bearer"
    assert corpo["conta"] == {
        "id": str(victor["id"]), "email": "victor@exemplo.com", "username": "victor", "administrador_plataforma": False,
        "comunidades": [{"id": str(victor["comunidade_id"]), "nome": "Comunidade teste", "papel": "Membro", "modulos": MODULOS, "pessoal": False, "convidado": False}],
        "pendentes": [], "telefone": None, "avisos_whatsapp": False,
        "nome_completo": None, "apelido": None, "cpf": None,
    }


@pytest.mark.parametrize("login", ["victor", "Victor", "VICTOR@Exemplo.com", "  victor  "])
def test_entrar_com_username_ou_email_sem_diferenciar_maiusculas(victor, login):
    assert entrar(login, "senha-forte-10").status_code == 200


@pytest.mark.parametrize(("login", "senha"), [("victor", "senha-errada"), ("ninguem", "senha-forte-10"), ("x@y.com", "qualquer")])
def test_login_invalido_nao_diz_o_que_errou(victor, login, senha):
    resposta = entrar(login, senha)
    assert resposta.status_code == 401
    assert resposta.json() == {"detail": "Usuário ou senha incorretos"}  # RN04


def test_conta_desativada_com_senha_certa(criar_conta):
    criar_conta("ana@exemplo.com", "ana", "senha-forte-10", ativa=False)
    resposta = entrar("ana", "senha-forte-10")
    assert resposta.status_code == 403
    assert resposta.json() == {"detail": "Conta desativada. Fale com o administrador do sistema"}  # RN66


def test_conta_desativada_com_senha_errada_vale_rn04(criar_conta):
    criar_conta("ana@exemplo.com", "ana", "senha-forte-10", ativa=False)
    assert entrar("ana", "errada").json() == {"detail": "Usuário ou senha incorretos"}


def test_senha_nao_fica_em_texto_puro(victor, banco):
    with banco.cursor() as cur:
        cur.execute("SELECT senha_hash FROM conta WHERE id = %s", (victor["id"],))
        guardado = cur.fetchone()["senha_hash"]
    assert "senha-forte-10" not in guardado
    assert guardado.startswith("$2b$")  # bcrypt (custo 12 no sistema, 4 nos testes)


# --- Sessão de 60 minutos (RN76) ---------------------------------------------


def test_token_vale_60_minutos(victor):
    antes = datetime.now(UTC)
    corpo = entrar("victor", "senha-forte-10").json()
    expira_em = datetime.fromisoformat(corpo["expira_em"])
    assert timedelta(minutes=59, seconds=59) <= expira_em - antes <= timedelta(minutes=60, seconds=5)
    carga = jwt.decode(corpo["access_token"], seguranca.JWT_SECRET, algorithms=["HS256"])
    assert carga["exp"] - carga["iat"] == 3600


def test_sessao_valida(victor):
    token = entrar("victor", "senha-forte-10").json()["access_token"]
    resposta = cliente.get("/auth/eu", headers=cabecalho(token))
    assert resposta.status_code == 200
    assert resposta.json()["username"] == "victor"


def test_sessao_expirada(victor):
    token, _ = criar_token(victor["id"], datetime.now(UTC) - timedelta(minutes=61))
    resposta = cliente.get("/auth/eu", headers=cabecalho(token))
    assert resposta.status_code == 401
    assert resposta.json() == {"detail": "Sua sessão expirou. Entre novamente"}


def test_sessao_ainda_valida_aos_59_minutos(victor):
    token, _ = criar_token(victor["id"], datetime.now(UTC) - timedelta(minutes=59))
    assert cliente.get("/auth/eu", headers=cabecalho(token)).status_code == 200


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer lixo"}, {"Authorization": "Basic abc"}],
    ids=["sem-token", "token-invalido", "outro-esquema"],
)
def test_sem_login(victor, headers):
    resposta = cliente.get("/auth/eu", headers=headers)
    assert resposta.status_code == 401  # RN01


def test_token_assinado_com_outra_chave(victor):
    falso = jwt.encode({"sub": str(victor["id"]), "exp": datetime.now(UTC) + timedelta(minutes=5)}, "x" * 40, algorithm="HS256")
    assert cliente.get("/auth/eu", headers=cabecalho(falso)).status_code == 401


def test_conta_desativada_durante_a_sessao_perde_acesso(victor, banco):
    token = entrar("victor", "senha-forte-10").json()["access_token"]
    with banco, banco.cursor() as cur:
        cur.execute("UPDATE conta SET ativa = false WHERE id = %s", (victor["id"],))
    resposta = cliente.get("/auth/eu", headers=cabecalho(token))
    assert resposta.status_code == 401
    assert resposta.json() == {"detail": "Conta desativada. Fale com o administrador do sistema"}  # RN66


# --- Primeiro administrador (RN65) -------------------------------------------


def test_admin_inicial_criado_uma_vez(banco, monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "administrador@admin.com")
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_SENHA", "admin123")
    assert criar_admin_se_faltar() is True
    assert criar_admin_se_faltar() is False
    corpo = entrar("administrador@admin.com", "admin123").json()
    assert corpo["conta"]["administrador_plataforma"] is True
    assert (corpo["conta"]["comunidades"], corpo["conta"]["pendentes"]) == ([], [])  # nenhuma comunidade ainda
    assert entrar("admin", "admin123").status_code == 200


def test_admin_inicial_recusa_senha_curta(banco, monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "administrador@admin.com")
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_SENHA", "admin")
    assert criar_admin_se_faltar() is False  # RN02


# --- Nome de usuário no banco (RN74) -----------------------------------------


@pytest.mark.parametrize("username", ["vi", "a" * 31, "victor@x", "vítor", "com espaço"])
def test_username_invalido_recusado_pelo_banco(criar_conta, username):
    import psycopg2

    with pytest.raises(psycopg2.errors.CheckViolation):
        criar_conta("novo@exemplo.com", username, "senha-forte-10")


def test_username_unico_sem_diferenciar_maiusculas(criar_conta, victor):
    import psycopg2

    with pytest.raises(psycopg2.errors.UniqueViolation):
        criar_conta("outro@exemplo.com", "VICTOR", "senha-forte-10")


# --- Sessão renovada pelo uso (RN76) -----------------------------------------


def test_uso_renova_a_sessao(victor):
    """Token de 59 minutos atrás ainda vale e a resposta traz um token novo com mais 60 minutos."""
    antigo, _ = criar_token(victor["id"], datetime.now(UTC) - timedelta(minutes=59))
    antes = datetime.now(UTC)
    resposta = cliente.get("/auth/eu", headers=cabecalho(antigo))
    assert resposta.status_code == 200
    novo = resposta.headers["X-Token"]
    expira_em = datetime.fromisoformat(resposta.headers["X-Token-Expira-Em"])
    assert timedelta(minutes=59, seconds=59) <= expira_em - antes <= timedelta(minutes=60, seconds=5)
    assert jwt.decode(novo, seguranca.JWT_SECRET, algorithms=["HS256"])["sub"] == str(victor["id"])
    assert cliente.get("/auth/eu", headers=cabecalho(novo)).status_code == 200


def test_sessao_vencida_nao_e_renovada(victor):
    antigo, _ = criar_token(victor["id"], datetime.now(UTC) - timedelta(minutes=61))
    resposta = cliente.get("/auth/eu", headers=cabecalho(antigo))
    assert resposta.status_code == 401
    assert "X-Token" not in resposta.headers


# --- Renovação em pedidos recusados e "Sair" (RN76, HU01) ---------------------------------------


def test_pedido_recusado_tambem_renova_a_sessao(criar_conta, hoje):
    from conftest import entrar_api

    criar_conta("victor@exemplo.com", "victor", "senha-forte-10")
    api = entrar_api("victor", "senha-forte-10")
    for resposta in (
        api.post("/objetos", json={"nome": ""}),  # 422: regra da espec
        api.get("/contas"),  # 403: sem permissão
        api.get("/objetos/00000000-0000-0000-0000-000000000000"),  # 404
    ):
        assert resposta.status_code in (403, 404, 422)
        assert "X-Token" in resposta.headers and "X-Token-Expira-Em" in resposta.headers


def test_sair_invalida_o_token_e_copias(victor):
    token = entrar("victor", "senha-forte-10").json()["access_token"]
    copia = dict(cabecalho(token))
    resposta = cliente.post("/auth/sair", headers=copia)
    assert resposta.status_code == 204
    assert "X-Token" not in resposta.headers  # a saída não entrega token novo
    negado = cliente.get("/auth/eu", headers=copia)
    assert (negado.status_code, negado.json()) == (401, {"detail": "Entre para continuar"})
    import time

    time.sleep(1.1)  # tokens são marcados ao segundo: uma nova entrada vale a partir do segundo seguinte
    novo = entrar("victor", "senha-forte-10").json()["access_token"]
    assert cliente.get("/auth/eu", headers=cabecalho(novo)).status_code == 200


def test_senha_redefinida_derruba_sessoes_abertas(victor, criar_conta):
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    sessao_victor = cabecalho(entrar("victor", "senha-forte-10").json()["access_token"])
    admin = cabecalho(entrar("admin", "admin123").json()["access_token"])
    cliente.patch(f"/contas/{victor['id']}", json={"senha": "senha-nova-123"}, headers=admin)
    assert cliente.get("/auth/eu", headers=sessao_victor).status_code == 401


# --- bcrypt ------------------------------------------------------------------------------------


def test_senha_antiga_em_argon2_continua_entrando_e_vira_bcrypt(banco):
    from pwdlib.hashers.argon2 import Argon2Hasher

    with banco, banco.cursor() as cur:
        cur.execute(
            "INSERT INTO conta (email, username, senha_hash) VALUES ('velho@exemplo.com', 'velho', %s)",
            (Argon2Hasher().hash("senha-antiga-1"),),
        )
    assert entrar("velho", "senha-antiga-1").status_code == 200
    with banco.cursor() as cur:
        cur.execute("SELECT senha_hash FROM conta WHERE username = 'velho'")
        assert cur.fetchone()["senha_hash"].startswith("$2b$")  # convertida no login
    assert entrar("velho", "senha-antiga-1").status_code == 200  # e continua entrando
    assert entrar("velho", "senha-errada").status_code == 401


def test_senha_acima_de_72_bytes(criar_conta, comunidade):
    criar_conta("administrador@admin.com", "admin", "admin123", perfil="Administrador")
    admin = cabecalho(entrar("admin", "admin123").json()["access_token"])
    nova = {
        "email": "longa@exemplo.com",
        "username": "longa",
        "senha": "a" * 73,
        "comunidade_id": str(comunidade["id"]),
        "papel": "Membro",
    }
    resposta = cliente.post("/contas", json=nova, headers=admin)
    assert (resposta.status_code, resposta.json()["detail"]) == (422, "A senha deve ter no máximo 72 caracteres")
    assert cliente.post("/contas", json={**nova, "senha": "a" * 72}, headers=admin).status_code == 201
    # no login, senha longa demais é só uma senha errada (sem erro 500)
    assert entrar("admin", "x" * 100).json() == {"detail": "Usuário ou senha incorretos"}


def test_sistema_usa_bcrypt_custo_12():
    # _HASH_FICTICIO é gerado na carga do módulo, com o hash do sistema (antes do ajuste dos testes)
    assert seguranca.CUSTO_BCRYPT == 12
    assert seguranca._HASH_FICTICIO.startswith("$2b$12$")


# --- Sessão com comunidades (RN77, RN97, RN102, RN103) -----------------------------------------


def nova_comunidade(banco, nome, ativa=True):
    with banco, banco.cursor() as cur:
        cur.execute("INSERT INTO comunidade (nome, ativa) VALUES (%s, %s) RETURNING id, nome", (nome, ativa))
        linha = cur.fetchone()
        cur.execute("SELECT criar_permissoes_padrao(%s)", (linha["id"],))
    return linha


def participar(banco, conta, comunidade, papel="Membro", situacao="Aprovada"):
    with banco, banco.cursor() as cur:
        cur.execute(
            "INSERT INTO participacao (conta_id, comunidade_id, papel, situacao) VALUES (%s, %s, %s, %s)",
            (conta["id"], comunidade["id"], papel, situacao),
        )


def test_entrar_devolve_comunidades(criar_conta, banco):
    from conftest import na_comunidade

    beta, alfa = nova_comunidade(banco, "Beta"), nova_comunidade(banco, "alfa")
    gama, delta = nova_comunidade(banco, "Gama"), nova_comunidade(banco, "Delta")
    fechada = nova_comunidade(banco, "Fechada", ativa=False)
    ana = criar_conta("ana@exemplo.com", "ana", "senha-forte-10", situacao=None)
    participar(banco, ana, beta, papel="Administrador")
    participar(banco, ana, alfa)
    participar(banco, ana, gama, situacao="Pendente")
    participar(banco, ana, delta, situacao="Suspensa")
    participar(banco, ana, fechada)
    with na_comunidade(banco, alfa["id"]) as cur:  # módulos são por comunidade e papel
        cur.execute(
            "UPDATE permissao_papel SET consultar = false WHERE comunidade_id = %s AND papel = 'Membro' AND modulo = 'objetos'",
            (alfa["id"],),
        )
    resposta = entrar("ana", "senha-forte-10")
    assert resposta.status_code == 200
    conta = resposta.json()["conta"]
    assert "perfil" not in conta and "modulos" not in conta
    assert conta["administrador_plataforma"] is False
    assert conta["comunidades"] == [
        {"id": str(alfa["id"]), "nome": "alfa", "papel": "Membro", "modulos": MODULOS[1:], "pessoal": False, "convidado": False},
        {"id": str(beta["id"]), "nome": "Beta", "papel": "Administrador", "modulos": MODULOS, "pessoal": False, "convidado": False},
    ]
    assert conta["pendentes"] == [{"id": str(gama["id"]), "nome": "Gama"}]
    eu = cliente.get("/auth/eu", headers=cabecalho(resposta.json()["access_token"]))
    assert eu.json() == conta


@pytest.mark.parametrize("situacao", [None, "Suspensa"])
def test_entrar_sem_participacao(criar_conta, situacao):
    criar_conta("ana@exemplo.com", "ana", "senha-forte-10", situacao=situacao)
    resposta = entrar("ana", "senha-forte-10")
    assert resposta.status_code == 200
    conta = resposta.json()["conta"]
    assert (conta["comunidades"], conta["pendentes"]) == ([], [])


def test_entrar_so_com_pendentes(criar_conta):
    criar_conta("ana@exemplo.com", "ana", "senha-forte-10", situacao="Pendente")
    resposta = entrar("ana", "senha-forte-10")
    assert (resposta.status_code, resposta.json()) == (401, {"detail": "Seu cadastro ainda está aguardando aprovação"})


def test_plataforma_ve_todas_as_comunidades(criar_conta, banco, comunidade):
    beta, alfa = nova_comunidade(banco, "Beta"), nova_comunidade(banco, "Alfa")
    nova_comunidade(banco, "Fechada", ativa=False)
    ti = criar_conta("ti@exemplo.com", "equipe_ti", "senha-forte-10", perfil="Administrador", situacao=None)
    participar(banco, ti, beta)  # participa como Membro, mas é Administrador para a plataforma
    resposta = entrar("equipe_ti", "senha-forte-10")
    assert resposta.status_code == 200
    conta = resposta.json()["conta"]
    assert conta["administrador_plataforma"] is True
    assert conta["comunidades"] == [
        {"id": str(alfa["id"]), "nome": "Alfa", "papel": "Administrador", "modulos": MODULOS, "pessoal": False, "convidado": False},
        {"id": str(beta["id"]), "nome": "Beta", "papel": "Administrador", "modulos": MODULOS, "pessoal": False, "convidado": False},
        {"id": str(comunidade["id"]), "nome": "Comunidade teste", "papel": "Administrador", "modulos": MODULOS, "pessoal": False, "convidado": False},
    ]


def test_plataforma_com_pendente_entra(criar_conta):
    criar_conta("ti@exemplo.com", "equipe_ti", "senha-forte-10", perfil="Administrador", situacao="Pendente")
    resposta = entrar("equipe_ti", "senha-forte-10")
    assert resposta.status_code == 200
    assert [c["nome"] for c in resposta.json()["conta"]["comunidades"]] == ["Comunidade teste"]


def test_quero_emprestar_removida(victor):
    token = entrar("victor", "senha-forte-10").json()["access_token"]
    assert cliente.post("/auth/quero-emprestar", headers=cabecalho(token)).status_code in (404, 405)
