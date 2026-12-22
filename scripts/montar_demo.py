"""Monta do zero o banco da apresentação (padrão: empresta_ai_demo) com uma história pronta.

Uso (de dentro de backend/, com o venv ativo):
    python scripts/montar_demo.py                 # banco empresta_ai_demo
    python scripts/montar_demo.py empresta_ai_demo2

Apaga e recria o banco (só aceita nomes que começam com "empresta_ai_demo"), aplica o schema,
cria o administrador da plataforma do .env e grava os dados pela própria API (em processo, sem
precisar dela no ar), com o WhatsApp desligado: a fila começa vazia. As datas são relativas a
HOJE: rode no dia da apresentação, para "vence em 2 dias" e "atrasado" baterem.

Depois suba a API neste banco no modo simulador (ver ROTEIRO-DEMO.md):
    DB_NAME=empresta_ai_demo WHATSAPP_MODO=simulador uvicorn app.main:app --port 8000

Os telefones são fictícios: use o modo simulador (nada sai da máquina). No modo waha, nunca ponha
esses números em WHATSAPP_DESTINOS_PERMITIDOS.
"""

import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

BANCO = sys.argv[1] if len(sys.argv) > 1 else "empresta_ai_demo"
if not BANCO.startswith("empresta_ai_demo"):
    sys.exit(f"Recusado: o banco da demo precisa começar com 'empresta_ai_demo' (recebido: {BANCO}).")
os.environ["DB_NAME"] = BANCO  # antes de importar app.db, que lê o .env só para o que faltar
os.environ["WHATSAPP_MODO"] = "desligado"

from dotenv import load_dotenv  # noqa: E402

load_dotenv(RAIZ / ".env")

from fastapi.testclient import TestClient  # noqa: E402
from psycopg2 import sql  # noqa: E402

from app import db  # noqa: E402
from app.main import app  # noqa: E402
from app.nucleo.datas import hoje_brasilia  # noqa: E402
from db.criar_banco import preparar_banco  # noqa: E402

SENHA = "demo-2026"
HOJE = hoje_brasilia(datetime.now(UTC))  # RN22: o "hoje" de Brasília


def dia(delta: int) -> str:
    return (HOJE + timedelta(days=delta)).isoformat()


def recriar_banco() -> None:
    conexao = db.conectar(db.DB_ADMIN_NAME)
    conexao.autocommit = True
    with conexao.cursor() as cur:
        cur.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(BANCO)))
        cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(BANCO)))
    conexao.close()


recriar_banco()
preparar_banco()
api = TestClient(app)  # sem "with": não inicia os laços do WhatsApp


def ok(resposta):
    if resposta.status_code >= 400:
        print("ERRO", resposta.request.method, resposta.request.url, resposta.status_code, resposta.text)
        sys.exit(1)
    return resposta.json() if resposta.content else None


def entrar(login: str, senha: str = SENHA) -> dict:
    dados = ok(api.post("/auth/entrar", json={"login": login, "senha": senha}))
    return {"Authorization": f"Bearer {dados['access_token']}"}


# ---------- comunidade e contas ----------
plataforma = entrar(os.environ["ADMIN_USERNAME"], os.environ["ADMIN_SENHA"])
cid = ok(api.post("/comunidades", json={"nome": "Condomínio Jardim"}, headers=plataforma))["id"]
for email, usuario, papel in [("victor@demo.com", "victor", "Administrador"), ("ana@demo.com", "ana", "Membro")]:
    ok(api.post("/contas", json={"email": email, "username": usuario, "senha": SENHA, "comunidade_id": cid, "papel": papel},
                headers=plataforma))

victor = entrar("victor")
ana = entrar("ana")
ok(api.patch("/auth/eu", json={"nome_completo": "Victor de Sá Dantas", "apelido": "Victor",
                               "telefone": "(11) 98888-1111", "avisos_whatsapp": True}, headers=victor))
ok(api.patch("/auth/eu", json={"nome_completo": "Ana Souza", "telefone": "(11) 97777-2222", "avisos_whatsapp": True},
             headers=ana))
# Cadastro pendente, para o administrador aprovar na demo
ok(api.post("/auth/criar-conta", json={"email": "bruno@demo.com", "username": "bruno", "nome_completo": "Bruno Lima",
                                       "senha": SENHA, "confirmacao_senha": SENHA, "modo": "comunidade",
                                       "comunidade_id": cid}))
victor_sem = dict(victor)
ana_sem = dict(ana)
victor["X-Comunidade"] = cid
ana["X-Comunidade"] = cid

# ---------- objetos ----------
obj = {}
for nome, categoria, estado, dono in [
    ("Furadeira Bosch", "Ferramentas", "Bom", victor),
    ("O Hobbit", "Livro", "Ótimo", victor),
    ("Catan", "Jogo de tabuleiro", "Bom", victor),
    ("Zelda: Breath of the Wild", "Video game", "Ótimo", victor),
    ("Barraca de camping", "Outros", "Bom", victor),
    ("Escada de alumínio", "Ferramentas", "Bom", ana),
    ("Duna", "Livro", "Ótimo", ana),
]:
    obj[nome] = ok(api.post("/objetos", json={"nome": nome, "categoria": categoria, "estado_conservacao": estado},
                            headers=dono))["id"]

# ---------- contatos ----------
def contato(dono, nome, telefone="", avisar=False):
    return ok(api.post("/contatos", json={"nome": nome, "telefone": telefone, "email": "", "observacao": "",
                                          "avisar_whatsapp": avisar}, headers=dono))["id"]


ct_ana = contato(victor, "Ana (vizinha do 302)")
ct_rafael = contato(victor, "Rafael Gomes", "(11) 96666-3333", avisar=True)  # concordou em receber avisos
ct_carla = contato(victor, "Carla Mendes")
codigo = ok(api.post(f"/contatos/{ct_ana}/convite", headers=victor))["codigo"]
ok(api.post("/convites/usar", json={"codigo": codigo}, headers=ana_sem))  # Ana passa a ver o que pegou

ct_victor_da_ana = contato(ana, "Victor")
codigo = ok(api.post(f"/contatos/{ct_victor_da_ana}/convite", headers=ana))["codigo"]
ok(api.post("/convites/usar", json={"codigo": codigo}, headers=victor_sem))


# ---------- empréstimos ----------
def emprestar(dono, objeto, contato_id, inicio, prazo, observacao=""):
    return ok(api.post("/emprestimos", json={"objeto_id": obj[objeto], "contato_id": contato_id,
                                             "data_emprestimo": dia(inicio), "prazo_dias": prazo,
                                             "observacao": observacao}, headers=dono))["id"]


# Encerrado (histórico): Zelda com a Carla, devolvido no prazo
zelda = emprestar(victor, "Zelda: Breath of the Wild", ct_carla, -30, 14)
ok(api.post(f"/emprestimos/{zelda}/devolucao", json={"data_devolucao": dia(-17), "estado_conservacao_retorno": "Ótimo",
                                                       "solicitada_pelo_dono": False, "justificativa": ""}, headers=victor))
# Atrasado: Furadeira com o Rafael (prazo venceu há 2 dias)
emprestar(victor, "Furadeira Bosch", ct_rafael, -12, 10, "Emprestada com 2 brocas")
# Prazo próximo: O Hobbit com a Ana (vence em 2 dias)
emprestar(victor, "O Hobbit", ct_ana, -5, 7)
# Vigente com folga: Barraca com a Carla
emprestar(victor, "Barraca de camping", ct_carla, -3, 20)
# A Ana emprestou o Duna ao Victor (ele vê em "Peguei emprestado")
emprestar(ana, "Duna", ct_victor_da_ana, -2, 15)

# ---------- pedido "Quero pegar" pendente ----------
ok(api.post(f"/comunidade/objetos/{obj['Catan']}/pedidos", json={"dias": 7, "recado": "Posso buscar no sábado?"},
            headers=ana))

print(f"Banco {BANCO} pronto ({HOJE.strftime('%d/%m/%Y')}). Contas (senha {SENHA}):")
print("  victor — administrador do Condomínio Jardim, empresta")
print("  ana    — membro, pegou O Hobbit e pediu o Catan")
print("  bruno  — cadastro aguardando aprovação")
print(f"  {os.environ['ADMIN_USERNAME']} — administrador da plataforma (senha do .env)")
