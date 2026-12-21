"""Menu pelo WhatsApp: tratador único das mensagens que chegam (webhook do WAHA e simulador).

Regras (decisão do dono):
- só responde a números cadastrados (telefone de uma conta ativa ou de um contato, com ou sem o
  9º dígito) e só às palavras-chave exatas (sem espaços nas pontas, sem diferenciar maiúsculas):
  MENU, 1, 2, 3, 4, SAIR, VOLTAR. Qualquer outra mensagem, ou de número desconhecido, é ignorada e
  nada é gravado (o número pessoal do dono continua funcionando para as conversas dele);
- a palavra-chave aceita é gravada como entrada e as respostas vão pela fila (fila.enfileirar),
  para o número que escreveu;
- SAIR descadastra o número (whatsapp_descadastro) e confirma; VOLTAR tira o descadastro e confirma.
  Número descadastrado não recebe nenhuma outra resposta;
- contato sem conta: SAIR e VOLTAR; para MENU e 1–4, a lista do que pegou emprestado e está em
  aberto (de todos os contatos com o telefone, agrupada por comunidade) com o convite para criar a
  conta; sem nada em aberto, só o convite;
- conta: MENU e 1–4 respondem direto, com links já na comunidade certa. Considera o uso pessoal,
  as comunidades em que participa (Aprovada, comunidade ativa) e as em que é só convidada,
  respeitando o papel (convidado: só "Peguei emprestado"; membro: os módulos que o papel consulta)
  e o isolamento (cada leitura com app.comunidade_id da comunidade lida e filtro por comunidade_id;
  a variável volta ao valor anterior no fim).
"""

import os
from contextlib import contextmanager
from uuid import UUID

from psycopg2.extensions import connection as Conexao

from app.nucleo.datas import Situacao, fmt
from app.rotas.auth import nome_na_sessao
from app.seguranca import modulos_do_papel
from app.servicos import SQL_OBJETOS_COM_STATUS, consulta
from app.whatsapp import fila
from app.whatsapp.avisos import RODAPE
from app.whatsapp.telefone import normalizar

PALAVRAS = ("MENU", "1", "2", "3", "4", "SAIR", "VOLTAR")

TEXTO_MENU = (
    "Empresta Aí 👋 O que você quer fazer?\n"
    "1 - Quero emprestar\n"
    "2 - Quero pegar emprestado\n"
    "3 - Quero reservar\n"
    "4 - Quero devolver"
)
TEXTO_SAIR = "Pronto: este número não vai mais receber avisos do Empresta Aí. Para voltar a receber, responda VOLTAR."
TEXTO_VOLTAR = "Pronto: este número voltou a receber avisos do Empresta Aí. Para parar, responda SAIR."
TEXTO_VOLTAR_LIGAR_AVISOS = (
    'Para receber os avisos da sua conta, ligue "Quero receber avisos pelo WhatsApp" em Minha conta.'
)
TEXTO_SEM_LUGAR_PARA_EMPRESTAR = (
    "Você ainda não tem onde emprestar. Entre no Empresta Aí e comece o uso pessoal ou participe de uma comunidade."
)
TEXTO_SEM_COMUNIDADE = (
    "Você ainda não participa de nenhuma comunidade. Entre no Empresta Aí e peça para participar de uma."
)
TEXTO_COMO_RESERVAR = (
    "Para reservar um objeto que está emprestado, toque em Quero pegar em Explorar comunidade. O dono decide se aceita."
)
TEXTO_NADA_EM_ABERTO = "Você não tem nada emprestado em aberto no Empresta Aí."

# ---------- consultas (valores sempre como parâmetros) ----------

SQL_PARTICIPACOES = (
    "SELECT c.id, c.nome, c.pessoal, c.dono_pessoal_id, d.username AS dono_username, p.papel::text AS papel"
    " FROM participacao p JOIN comunidade c ON c.id = p.comunidade_id"
    " LEFT JOIN conta d ON d.id = c.dono_pessoal_id"
    " WHERE p.conta_id = %s AND p.situacao = 'Aprovada' AND c.ativa"
    " ORDER BY c.pessoal DESC, lower(c.nome), c.nome"
)
SQL_CONVIDADA = (
    "SELECT DISTINCT c.id, c.nome, c.pessoal, c.dono_pessoal_id, d.username AS dono_username"
    " FROM ligacao_convidado l JOIN comunidade c ON c.id = l.comunidade_id"
    " LEFT JOIN conta d ON d.id = c.dono_pessoal_id"
    " WHERE l.conta_id = %s AND c.ativa AND NOT EXISTS ("
    "  SELECT 1 FROM participacao p WHERE p.conta_id = l.conta_id AND p.comunidade_id = c.id AND p.situacao = 'Aprovada')"
)
FILTRO_MEUS_OBJETOS = "o.comunidade_id = %s AND o.conta_id = %s"
FILTRO_OBJETOS_DOS_OUTROS = (
    "o.comunidade_id = %s AND o.conta_id <> %s AND EXISTS (SELECT 1 FROM participacao pa"
    " WHERE pa.conta_id = o.conta_id AND pa.comunidade_id = o.comunidade_id AND pa.situacao = 'Aprovada')"
)
SQL_PEDIDOS_PENDENTES = (
    "SELECT o.nome AS objeto, d.username AS dono FROM pedido_emprestimo p"
    " JOIN objeto o ON o.id = p.objeto_id JOIN conta d ON d.id = o.conta_id"
    " WHERE p.conta_id = %s AND p.comunidade_id = %s AND p.situacao = 'Pendente'"
    " ORDER BY p.pedido_em, p.id"
)
SQL_PEGUEI_EM_ABERTO = (
    "SELECT e.id, e.comunidade_id, e.data_limite, e.criado_em, o.nome AS objeto, d.username AS dono"
    " FROM emprestimo e JOIN objeto o ON o.id = e.objeto_id JOIN contato c ON c.id = e.contato_id"
    " JOIN conta d ON d.id = e.conta_id"
    " WHERE c.conta_ligada_id = %s AND e.comunidade_id = %s AND e.encerramento IS NULL AND e.cancelado_em IS NULL"
)
SQL_COMUNIDADE_NOME = (
    "SELECT c.nome, c.pessoal, d.username AS dono_username FROM comunidade c"
    " LEFT JOIN conta d ON d.id = c.dono_pessoal_id WHERE c.id = %s AND c.ativa"
)
SQL_CONTATO_EM_ABERTO = (
    "SELECT e.data_limite, e.criado_em, o.nome AS objeto, d.username AS dono"
    " FROM emprestimo e JOIN objeto o ON o.id = e.objeto_id JOIN conta d ON d.id = e.conta_id"
    " WHERE e.contato_id = ANY(%s) AND e.comunidade_id = %s AND e.encerramento IS NULL AND e.cancelado_em IS NULL"
    " ORDER BY e.data_limite, e.criado_em"
)


def _base() -> str:
    return (os.getenv("FRONTEND_URL", "").strip() or fila.FRONTEND_PADRAO).rstrip("/")


def texto_sem_conta() -> str:
    return (
        "O menu do Empresta Aí é para quem tem conta: com ela você cadastra e empresta seus objetos, pede emprestado e reserva o que outras pessoas oferecem.\n"
        "Você continua recebendo aqui os avisos dos empréstimos registrados para você.\n"
        f"Se quiser usar, crie sua conta em {_base()}/criar-conta e informe este telefone em Minha conta.\n"
        "Para não receber mais avisos, responda SAIR."
    )


def texto_contato_sem_conta(cur, contatos: list[dict]) -> str:
    """Para quem não tem conta: o que pegou emprestado e está em aberto, por comunidade (cada leitura
    com o RLS da comunidade do contato). Sem nada em aberto, o convite para criar a conta."""
    por_comunidade: dict[UUID, list[UUID]] = {}
    for c in contatos:
        por_comunidade.setdefault(c["comunidade_id"], []).append(c["contato_id"])
    blocos = []
    for comunidade_id, ids in por_comunidade.items():
        with _na_comunidade(cur, comunidade_id):
            cur.execute(SQL_COMUNIDADE_NOME, (comunidade_id,))
            comunidade = cur.fetchone()
            if comunidade is None:
                continue
            cur.execute(SQL_CONTATO_EM_ABERTO, (ids, comunidade_id))
            abertos = cur.fetchall()
        if not abertos:
            continue
        nome = f"Empréstimos de {comunidade['dono_username']}" if comunidade["pessoal"] else comunidade["nome"]
        itens = "\n".join(f"- {e['objeto']}, de {e['dono']}, devolver até {fmt(e['data_limite'])}" for e in abertos)
        blocos.append((nome.lower(), nome, f"{nome}:\n{itens}"))
    if not blocos:
        return texto_sem_conta()
    blocos.sort(key=lambda b: (b[0], b[1]))
    return (
        "Empresta Aí — o que você pegou emprestado:\n\n"
        + "\n\n".join(b[2] for b in blocos)
        + "\n\nPara devolver ou combinar o prazo, fale com quem emprestou.\n"
        f"Para cadastrar e emprestar seus próprios objetos, crie sua conta em {_base()}/criar-conta.\n"
        "Para não receber mais avisos, responda SAIR."
    )


@contextmanager
def _na_comunidade(cur, comunidade_id: UUID):
    """Lê sob o RLS da comunidade e devolve app.comunidade_id ao valor anterior."""
    cur.execute("SELECT current_setting('app.comunidade_id', true) AS anterior")
    anterior = cur.fetchone()["anterior"] or ""
    cur.execute("SELECT set_config('app.comunidade_id', %s, true)", (str(comunidade_id),))
    try:
        yield
    finally:
        cur.execute("SELECT set_config('app.comunidade_id', %s, true)", (anterior,))


# ---------- comunidades da conta ----------


def _comunidades(conexao: Conexao, cur, conta: dict) -> list[dict]:
    """Onde a conta está: [{id, nome (como na sessão), pessoal, convidado, modulos}].
    Ordem: uso pessoal, comunidades por nome, depois as de convidado."""
    cur.execute(SQL_PARTICIPACOES, (conta["id"],))
    membro = cur.fetchall()
    cur.execute(SQL_CONVIDADA, (conta["id"],))
    convidada = sorted(cur.fetchall(), key=lambda c: (c["nome"].lower(), c["nome"]))
    saida = []
    for c in membro:
        saida.append({
            "id": c["id"],
            "nome": nome_na_sessao(c["nome"], c["pessoal"], c["dono_pessoal_id"], c["dono_username"], conta["id"]),
            "pessoal": c["pessoal"],
            "convidado": False,
            "modulos": set(modulos_do_papel(conexao, c["id"], c["papel"])),
        })
    for c in convidada:
        saida.append({
            "id": c["id"],
            "nome": nome_na_sessao(c["nome"], c["pessoal"], c["dono_pessoal_id"], c["dono_username"], conta["id"]),
            "pessoal": c["pessoal"],
            "convidado": True,
            "modulos": {"peguei_emprestado"},
        })
    return saida


def _disponiveis(cur, filtro: str, comunidade_id: UUID, conta_id: UUID) -> int:
    """Objetos Disponíveis (RN10: sem empréstimo em aberto e não extraviados) do filtro."""
    with _na_comunidade(cur, comunidade_id):
        cur.execute(consulta(SQL_OBJETOS_COM_STATUS, filtro), (comunidade_id, conta_id))
        linhas = cur.fetchall()
    return sum(
        1 for l in linhas if l["emprestimo_aberto_id"] is None and l["ultimo_encerramento"] != Situacao.NAO_DEVOLVIDO
    )


def _qtd(n: int) -> str:
    if n == 0:
        return "nenhum objeto disponível"
    if n == 1:
        return "1 objeto disponível"
    return f"{n} objetos disponíveis"


def _resposta(titulo: str, *blocos: str) -> str:
    return "\n\n".join((titulo, *blocos)) + RODAPE


def opcao_1(conexao: Conexao, cur, conta: dict) -> str:
    titulo = "1 - Quero emprestar"
    blocos = []
    for c in _comunidades(conexao, cur, conta):
        if c["convidado"] or "objetos" not in c["modulos"]:
            continue
        n = _disponiveis(cur, FILTRO_MEUS_OBJETOS, c["id"], conta["id"])
        blocos.append(
            f"{c['nome']}: {_qtd(n)} para emprestar.\n"
            f"Emprestei: {fila.link('/emprestimos', c['id'])}\n"
            f"Meus objetos: {fila.link('/objetos', c['id'])}"
        )
    if not blocos:
        return _resposta(titulo, TEXTO_SEM_LUGAR_PARA_EMPRESTAR)
    return _resposta(titulo, "\n\n".join(blocos), "Para registrar, use Novo empréstimo na tela Emprestei.")


def _comunidades_da_vitrine(conexao: Conexao, cur, conta: dict) -> list[dict]:
    """Comunidades (não o uso pessoal) em que a conta é membro aprovada: onde vê a vitrine e pede."""
    return [c for c in _comunidades(conexao, cur, conta) if not c["convidado"] and not c["pessoal"]]


def opcao_2(conexao: Conexao, cur, conta: dict) -> str:
    titulo = "2 - Quero pegar emprestado"
    blocos = []
    for c in _comunidades_da_vitrine(conexao, cur, conta):
        n = _disponiveis(cur, FILTRO_OBJETOS_DOS_OUTROS, c["id"], conta["id"])
        blocos.append(f"{c['nome']}: {_qtd(n)} de outros membros.\nVeja: {fila.link('/comunidade', c['id'])}")
    if not blocos:
        return _resposta(titulo, TEXTO_SEM_COMUNIDADE)
    return _resposta(titulo, "\n\n".join(blocos), "Em Explorar comunidade, escolha o objeto e toque em Quero pegar.")


def opcao_3(conexao: Conexao, cur, conta: dict) -> str:
    titulo = "3 - Quero reservar"
    blocos = []
    for c in _comunidades_da_vitrine(conexao, cur, conta):
        with _na_comunidade(cur, c["id"]):
            cur.execute(SQL_PEDIDOS_PENDENTES, (conta["id"], c["id"]))
            pedidos = cur.fetchall()
        veja = f"Veja: {fila.link('/comunidade', c['id'])}"
        if pedidos:
            itens = "\n".join(f"- {p['objeto']}, de {p['dono']}" for p in pedidos)
            blocos.append(f"{c['nome']} — seus pedidos pendentes:\n{itens}\n{veja}")
        else:
            blocos.append(f"{c['nome']}: nenhum pedido pendente.\n{veja}")
    if not blocos:
        return _resposta(titulo, TEXTO_COMO_RESERVAR, TEXTO_SEM_COMUNIDADE)
    return _resposta(titulo, TEXTO_COMO_RESERVAR, "\n\n".join(blocos))


def opcao_4(conexao: Conexao, cur, conta: dict) -> str:
    titulo = "4 - Quero devolver"
    abertos = []
    for c in _comunidades(conexao, cur, conta):
        if "peguei_emprestado" not in c["modulos"]:
            continue
        with _na_comunidade(cur, c["id"]):
            cur.execute(SQL_PEGUEI_EM_ABERTO, (conta["id"], c["id"]))
            abertos += cur.fetchall()
    if not abertos:
        return _resposta(titulo, TEXTO_NADA_EM_ABERTO)
    abertos.sort(key=lambda e: (e["data_limite"], e["criado_em"]))
    itens = "\n".join(
        f"- {e['objeto']}, de {e['dono']}, devolver até {fmt(e['data_limite'])}\n"
        f"  {fila.link(f'/peguei-emprestado/{e["id"]}', e['comunidade_id'])}"
        for e in abertos
    )
    return _resposta(titulo, f"Você está com:\n{itens}", "Abra o link para informar a devolução.")


OPCOES = {"1": opcao_1, "2": opcao_2, "3": opcao_3, "4": opcao_4}


# ---------- tratador ----------


def _responder(cur, numero: str, texto: str, evento: str) -> int:
    """Enfileira a resposta; número descadastrado não recebe (0)."""
    if fila.descadastrado(cur, numero):
        return 0
    fila.enfileirar(cur, numero, texto, evento)
    return 1


def tratar_entrada(conexao: Conexao, telefone: str, texto: str) -> int:
    """Trata uma mensagem recebida. Devolve quantas respostas foram enfileiradas (0 = ignorada ou
    número descadastrado). Roda na transação da conexão (quem chama faz o commit)."""
    if fila.modo() == "desligado":
        return 0
    numero = normalizar(telefone)
    palavra = (texto or "").strip().upper()
    if not numero or palavra not in PALAVRAS:
        return 0
    with conexao.cursor() as cur:
        conta = fila.buscar_conta_por_telefone(cur, numero)
        contatos = fila.buscar_contatos_por_telefone(cur, numero) if conta is None else []
        if conta is None and not contatos:
            return 0
        fila.enfileirar(cur, numero, texto, "entrada", direcao="entrada")
        if palavra == "SAIR":
            # A confirmação entra na fila antes do descadastro (o envio não confere de novo); se já
            # estava descadastrado, tira e põe de volta para confirmar mesmo assim.
            fila.recadastrar(cur, numero)
            fila.enfileirar(cur, numero, TEXTO_SAIR, "sair")
            fila.descadastrar(cur, numero)
            return 1
        if palavra == "VOLTAR":
            fila.recadastrar(cur, numero)
            resposta = TEXTO_VOLTAR
            if conta is not None and not conta["avisos_whatsapp"]:
                resposta += "\n" + TEXTO_VOLTAR_LIGAR_AVISOS
            return _responder(cur, numero, resposta, "voltar")
        if conta is None:
            return _responder(cur, numero, texto_contato_sem_conta(cur, contatos), "menu_sem_conta")
        if palavra == "MENU":
            return _responder(cur, numero, TEXTO_MENU, "menu")
        if fila.descadastrado(cur, numero):
            return 0
        return _responder(cur, numero, OPCOES[palavra](conexao, cur, conta), f"menu_{palavra}")
