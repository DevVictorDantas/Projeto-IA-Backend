"""Fila de mensagens do WhatsApp e consultas por telefone (tabelas fora do RLS).

Os eventos chamam `enfileirar` com o cursor da própria rota: a mensagem entra na mesma transação da
ação (se a ação falha, nada fica na fila). O envio em segundo plano (app/whatsapp/envio.py) entrega
as pendentes. Com WHATSAPP_MODO=desligado (padrão), nada é enfileirado.
"""

import os
from contextlib import contextmanager
from uuid import UUID

from app.whatsapp.telefone import normalizar, variantes

MODOS = ("desligado", "simulador", "waha")
FRONTEND_PADRAO = "http://localhost:5173"


def modo() -> str:
    """Modo do WhatsApp, lido de WHATSAPP_MODO a cada chamada: "desligado" (padrão e para valores
    desconhecidos), "simulador" ou "waha"."""
    valor = os.getenv("WHATSAPP_MODO", "").strip().lower()
    return valor if valor in MODOS else "desligado"


def _variantes(numero: str | None) -> list[str]:
    n = normalizar(numero)
    return variantes(n) if n else []


# ---------- descadastro (SAIR / VOLTAR) ----------


def descadastrado(cur, numero: str) -> bool:
    """O número (em qualquer das formas, com ou sem o 9º dígito) respondeu SAIR e não voltou?"""
    formas = _variantes(numero)
    if not formas:
        return False
    cur.execute("SELECT 1 FROM whatsapp_descadastro WHERE telefone = ANY(%s)", (formas,))
    return cur.fetchone() is not None


def descadastrar(cur, numero: str) -> None:
    """SAIR: grava o número (normalizado) em whatsapp_descadastro. Enquanto existir, nada é enviado
    a ele, seja qual for a configuração da conta ou do contato. Repetir não faz nada."""
    n = normalizar(numero)
    if n:
        cur.execute("INSERT INTO whatsapp_descadastro (telefone) VALUES (%s) ON CONFLICT DO NOTHING", (n,))


def recadastrar(cur, numero: str) -> None:
    """VOLTAR: apaga o descadastro do número (as duas formas, com e sem o 9º dígito)."""
    formas = _variantes(numero)
    if formas:
        cur.execute("DELETE FROM whatsapp_descadastro WHERE telefone = ANY(%s)", (formas,))


# ---------- fila ----------


def enfileirar(
    cur,
    telefone: str,
    texto: str,
    evento: str,
    direcao: str = "saida",
    emprestimo_id: UUID | None = None,
    papel: str | None = None,
) -> bool:
    """Insere uma mensagem na fila mensagem_whatsapp, na transação do cursor.

    - Em modo "desligado" não faz nada.
    - telefone é normalizado (vazio/sem dígitos → não faz nada).
    - direcao "saida" (padrão): situacao Pendente, para o envio entregar; número descadastrado
      (SAIR) → não faz nada.
    - direcao "entrada": registro da palavra-chave recebida (situacao Recebida, nunca enviada);
      não olha o descadastro (o SAIR/VOLTAR também é gravado).
    evento: nome curto do motivo (ex.: "emprestimo_registrado", "menu").
    emprestimo_id / papel: o empréstimo do aviso e quem o recebe ("dono", "quem_pegou",
    "quem_pediu"); None nas mensagens do menu. Servem à lista de avisos do empréstimo.
    Devolve True se a mensagem entrou na fila.
    """
    if modo() == "desligado":
        return False
    numero = normalizar(telefone)
    if not numero:
        return False
    if direcao == "saida":
        if descadastrado(cur, numero):
            return False
        situacao = "Pendente"
    elif direcao == "entrada":
        situacao = "Recebida"
    else:
        raise ValueError("direcao deve ser 'saida' ou 'entrada'")
    cur.execute(
        "INSERT INTO mensagem_whatsapp (telefone, texto, direcao, evento, situacao, emprestimo_id, papel)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (numero, texto, direcao, evento, situacao, emprestimo_id, papel),
    )
    return True


# ---------- quem é o dono do número ----------


def buscar_conta_por_telefone(cur, numero: str) -> dict | None:
    """Conta ATIVA com o telefone (com ou sem o 9º dígito), ou None.

    Devolve {id, email, username, telefone, avisos_whatsapp, administrador_plataforma}. O telefone
    é único entre as contas (conferido também nas variantes ao salvar), então há no máximo uma.
    """
    formas = _variantes(numero)
    if not formas:
        return None
    cur.execute(
        "SELECT id, email, username, telefone, avisos_whatsapp, administrador_plataforma FROM conta"
        " WHERE telefone = ANY(%s) AND ativa ORDER BY array_position(%s, telefone) LIMIT 1",
        (formas, formas),
    )
    return cur.fetchone()


@contextmanager
def _na_comunidade(cur, comunidade_id: UUID):
    """Lê sob o RLS de uma comunidade e devolve a variável app.comunidade_id ao valor anterior
    (a rota que chamou continua na comunidade dela)."""
    cur.execute("SELECT current_setting('app.comunidade_id', true) AS anterior")
    anterior = cur.fetchone()["anterior"] or ""
    cur.execute("SELECT set_config('app.comunidade_id', %s, true)", (str(comunidade_id),))
    try:
        yield
    finally:
        cur.execute("SELECT set_config('app.comunidade_id', %s, true)", (anterior,))


def buscar_contatos_por_telefone(cur, numero: str) -> list[dict]:
    """Contatos (de qualquer dono e comunidade) com o telefone, com ou sem o 9º dígito.

    Acha pelo índice telefone_contato (fora do RLS) e lê cada contato com a comunidade dele
    definida. Cada item: {contato_id, comunidade_id, conta_id (dono), conta_ligada_id (conta de quem
    pegou emprestado, ou None), nome, avisar_whatsapp}. Ordem: comunidade, nome.
    """
    formas = _variantes(numero)
    if not formas:
        return []
    cur.execute(
        "SELECT contato_id, comunidade_id FROM telefone_contato WHERE telefone = ANY(%s) ORDER BY comunidade_id",
        (formas,),
    )
    por_comunidade: dict[UUID, list[UUID]] = {}
    for linha in cur.fetchall():
        por_comunidade.setdefault(linha["comunidade_id"], []).append(linha["contato_id"])
    saida = []
    for comunidade_id, ids in por_comunidade.items():
        with _na_comunidade(cur, comunidade_id):
            cur.execute(
                "SELECT id AS contato_id, comunidade_id, conta_id, conta_ligada_id, nome, avisar_whatsapp FROM contato"
                " WHERE id = ANY(%s) AND comunidade_id = %s ORDER BY lower(nome), id",
                (ids, comunidade_id),
            )
            saida += cur.fetchall()
    return saida


def listar_telefones(cur) -> list[dict]:
    """Telefones cadastrados, sem repetir, por número: [{telefone, nome, tipo: "conta"|"contato"}].

    Contas ativas com telefone (nome = username) e contatos com telefone (nome = nome do contato).
    Número de conta (em qualquer forma) prevalece sobre o de contato. Para o simulador.
    """
    cur.execute("SELECT telefone, username FROM conta WHERE telefone IS NOT NULL AND ativa")
    itens = {c["telefone"]: {"telefone": c["telefone"], "nome": c["username"], "tipo": "conta"} for c in cur.fetchall()}
    das_contas = {forma for numero in itens for forma in variantes(numero)}
    cur.execute("SELECT DISTINCT ON (telefone) telefone, contato_id, comunidade_id FROM telefone_contato ORDER BY telefone, contato_id")
    for linha in cur.fetchall():
        if linha["telefone"] in das_contas or linha["telefone"] in itens:
            continue
        with _na_comunidade(cur, linha["comunidade_id"]):
            cur.execute("SELECT nome FROM contato WHERE id = %s", (linha["contato_id"],))
            contato = cur.fetchone()
        if contato is not None:
            itens[linha["telefone"]] = {"telefone": linha["telefone"], "nome": contato["nome"], "tipo": "contato"}
    return [itens[t] for t in sorted(itens)]


# ---------- links ----------


def link(caminho: str, comunidade_id) -> str:
    """Endereço de uma tela do frontend já na comunidade certa:
    <FRONTEND_URL><caminho>?comunidade=<uuid> (FRONTEND_URL padrão http://localhost:5173, sem a
    barra final). caminho começa com "/" (ex.: "/emprestimos/<id>")."""
    base = (os.getenv("FRONTEND_URL", "").strip() or FRONTEND_PADRAO).rstrip("/")
    return f"{base}{caminho}?comunidade={comunidade_id}"
