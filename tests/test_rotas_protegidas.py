"""RN01 — só a tela de entrar fica aberta: no servidor, o login (POST /auth/entrar), o criar conta
acessado a partir dela (POST /auth/criar-conta, RN77) e a busca de comunidades que ele usa
(GET /comunidades/busca, só id e nome das ativas, RN96). /saude só diz se a API e o banco estão no
ar, sem nenhum dado. Toda outra rota exige login; uma rota nova sem proteção faz este teste falhar."""

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.main import app

ROTAS_PUBLICAS = {
    ("POST", "/auth/entrar"), ("POST", "/auth/criar-conta"), ("GET", "/saude"), ("GET", "/comunidades/busca"),
    # WhatsApp: o webhook do WAHA confere a assinatura HMAC (401 sem ela); o simulador é ferramenta
    # local de demonstração e só existe com WHATSAPP_MODO=simulador (senão 404).
    ("POST", "/whatsapp/webhook"),
    ("GET", "/simulador-whatsapp/telefones"),
    ("GET", "/simulador-whatsapp/conversas/{telefone}"),
    ("POST", "/simulador-whatsapp/mensagens"),
}
# exigir_plataforma e exigir_admin_comunidade também dependem de conta_atual; ficam aqui pelo nome,
# para a lista mostrar todas as proteções em uso. verificar = exigir_permissao(modulo, operacao).
PROTECOES = {"conta_atual", "exigir_plataforma", "exigir_admin_comunidade", "comunidade_atual", "verificar"}


def _dependencias(dependant) -> set[str]:
    nomes = set()
    for d in dependant.dependencies:
        nomes.add(getattr(d.call, "__name__", ""))
        nomes |= _dependencias(d)
    return nomes


def _rotas() -> list[APIRoute]:
    rotas = []
    for item in app.routes:
        filhas = item.original_router.routes if hasattr(item, "original_router") else [item]
        rotas += [r for r in filhas if isinstance(r, APIRoute)]
    return rotas


def test_so_login_criar_conta_busca_e_saude_sao_publicas():
    publicas = {
        (metodo, r.path)
        for r in _rotas()
        if not _dependencias(r.dependant) & PROTECOES
        for metodo in r.methods
    }
    assert publicas == ROTAS_PUBLICAS


def test_sem_token_as_rotas_protegidas_respondem_401():
    cliente = TestClient(app)
    id_qualquer = "00000000-0000-0000-0000-000000000000"
    for r in _rotas():
        for metodo in r.methods:
            if (metodo, r.path) in ROTAS_PUBLICAS:
                continue
            caminho = r.path
            for parametro in r.param_convertors or {}:
                caminho = caminho.replace("{" + parametro + "}", "carnaval" if parametro == "chave" else id_qualquer)
            resposta = cliente.request(metodo, caminho, json={})
            assert resposta.status_code == 401, (metodo, caminho, resposta.status_code)
