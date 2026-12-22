"""Avisos automáticos pelo WhatsApp (eventos de empréstimo e de pedido).

Cada função recebe o cursor da rota (mesma transação e mesma comunidade do RLS, já definida) e
enfileira as mensagens; se a ação falhar depois, o rollback leva as mensagens junto. Em modo
"desligado" não consulta nada.

Destinatários:
- quem pegou emprestado: se o contato está ligado a uma conta, o telefone DA CONTA, só com
  avisos_whatsapp ligado; senão o telefone do contato, só com avisar_whatsapp marcado;
- dono / quem pediu: o telefone da conta, só com avisos_whatsapp ligado;
- em todos os casos, número descadastrado (SAIR) não recebe (conferido em fila.enfileirar).
Não devolução não gera aviso (assunto delicado).
"""

from datetime import date
from uuid import UUID

from app.nucleo.datas import dias, fmt
from app.whatsapp import fila
from app.whatsapp.telefone import normalizar

RODAPE = "\n\nResponda MENU para ver as opções."

# Papel de quem recebe (coluna mensagem_whatsapp.papel).
DONO = "dono"
QUEM_PEGOU = "quem_pegou"
QUEM_PEDIU = "quem_pediu"

SQL_EMPRESTIMO = (
    "SELECT e.id, e.comunidade_id, e.conta_id, e.contato_id, e.data_emprestimo, e.data_limite, o.nome AS objeto,"
    " nome_exibido_contato(c.nome, c.conta_ligada_id) AS contato, c.telefone AS contato_telefone, c.avisar_whatsapp, c.conta_ligada_id,"
    " cl.telefone AS ligada_telefone, cl.avisos_whatsapp AS ligada_avisos,"
    " d.username AS dono, d.telefone AS dono_telefone, d.avisos_whatsapp AS dono_avisos"
    " FROM emprestimo e JOIN objeto o ON o.id = e.objeto_id"
    " LEFT JOIN contato c ON c.id = e.contato_id"
    " LEFT JOIN conta cl ON cl.id = c.conta_ligada_id"
    " JOIN conta d ON d.id = e.conta_id"
    " WHERE e.id = %s"
)

SQL_PEDIDO = (
    "SELECT p.id, p.comunidade_id, p.objeto_id, p.situacao::text AS situacao, p.dias, p.recado, o.nome AS objeto,"
    " q.username AS quem, q.telefone AS quem_telefone, q.avisos_whatsapp AS quem_avisos,"
    " d.username AS dono, d.telefone AS dono_telefone, d.avisos_whatsapp AS dono_avisos,"
    " pe.id AS emprestimo_id, pe.data_emprestimo, pe.data_limite"
    " FROM pedido_emprestimo p JOIN objeto o ON o.id = p.objeto_id"
    " JOIN conta q ON q.id = p.conta_id JOIN conta d ON d.id = o.conta_id"
    " LEFT JOIN emprestimo pe ON pe.id = p.emprestimo_id AND pe.cancelado_em IS NULL"
    " WHERE p.id = %s"
)


def _texto(*linhas: str) -> str:
    return "\n".join(linhas) + RODAPE


def _emprestimo(cur, emprestimo_id: UUID) -> dict | None:
    if fila.modo() == "desligado":
        return None
    cur.execute(SQL_EMPRESTIMO, (emprestimo_id,))
    return cur.fetchone()


def _quem_pegou(e: dict) -> str | None:
    """Telefone de quem pegou emprestado, ou None se não deve receber."""
    if e["contato_id"] is None:
        return None
    if e["conta_ligada_id"] is not None:
        return e["ligada_telefone"] if e["ligada_avisos"] else None
    return normalizar(e["contato_telefone"]) if e["avisar_whatsapp"] else None


def _dono(linha: dict) -> str | None:
    return linha["dono_telefone"] if linha["dono_avisos"] else None


def _veja_quem_pegou(e: dict) -> list[str]:
    """Link da área "Peguei emprestado" (só para quem tem conta ligada ao contato)."""
    if e["conta_ligada_id"] is None:
        return []
    return [f"Veja: {fila.link(f'/peguei-emprestado/{e["id"]}', e['comunidade_id'])}"]


def _enviar(cur, telefone: str | None, texto: str, evento: str, emprestimo_id=None, papel: str | None = None) -> bool:
    """Enfileira se há telefone; devolve True se a mensagem entrou na fila."""
    if telefone:
        return fila.enfileirar(cur, telefone, texto, evento, emprestimo_id=emprestimo_id, papel=papel)
    return False


def emprestimo_registrado(cur, emprestimo_id: UUID, avisar_quem_pegou: bool = True) -> None:
    """Empréstimo registrado: avisa quem pegou e o dono. Na aprovação do pedido (que cria o
    empréstimo), `avisar_quem_pegou=False`: quem pediu recebe só o aviso da aprovação."""
    e = _emprestimo(cur, emprestimo_id)
    if e is None:
        return
    data = fmt(e["data_limite"])
    _enviar(
        cur,
        _quem_pegou(e) if avisar_quem_pegou else None,
        _texto(f"{e['dono']} registrou no Empresta Aí que te emprestou {e['objeto']}. Devolver até {data}.",
               *_veja_quem_pegou(e)),
        "emprestimo_registrado",
        e["id"],
        QUEM_PEGOU,
    )
    _enviar(
        cur,
        _dono(e),
        _texto(f"Empréstimo registrado: {e['objeto']} com {e['contato']}, até {data}.",
               f"Veja: {fila.link(f'/emprestimos/{e["id"]}', e['comunidade_id'])}"),
        "emprestimo_registrado",
        e["id"],
        DONO,
    )


def emprestimo_renovado(cur, emprestimo_id: UUID) -> None:
    """Renovação: avisa quem pegou com a nova data limite."""
    e = _emprestimo(cur, emprestimo_id)
    if e is None:
        return
    _enviar(
        cur,
        _quem_pegou(e),
        _texto(f"{e['dono']} renovou o empréstimo de {e['objeto']}. Nova data limite: {fmt(e['data_limite'])}.",
               *_veja_quem_pegou(e)),
        "emprestimo_renovado",
        e["id"],
        QUEM_PEGOU,
    )


def devolucao_informada(cur, emprestimo_id: UUID) -> None:
    """Quem pegou informou a devolução: avisa o dono, com o link para confirmar."""
    e = _emprestimo(cur, emprestimo_id)
    if e is None:
        return
    _enviar(
        cur,
        _dono(e),
        _texto(f"{e['contato']} informou que devolveu {e['objeto']}. Confirme em "
               f"{fila.link(f'/emprestimos/{e["id"]}', e['comunidade_id'])}."),
        "devolucao_informada",
        e["id"],
        DONO,
    )


def devolucao_confirmada(cur, emprestimo_id: UUID) -> None:
    """Devolução registrada (ou confirmada) pelo dono: avisa quem pegou."""
    e = _emprestimo(cur, emprestimo_id)
    if e is None:
        return
    _enviar(cur, _quem_pegou(e), _texto(f"Devolução de {e['objeto']} confirmada. Obrigado!"), "devolucao_confirmada",
            e["id"], QUEM_PEGOU)


def emprestimo_cancelado(cur, emprestimo_id: UUID) -> None:
    """Cancelamento: avisa quem pegou."""
    e = _emprestimo(cur, emprestimo_id)
    if e is None:
        return
    _enviar(cur, _quem_pegou(e), _texto(f"O empréstimo de {e['objeto']} foi cancelado por {e['dono']}."),
            "emprestimo_cancelado", e["id"], QUEM_PEGOU)


def _pedido(cur, pedido_id: UUID) -> dict | None:
    if fila.modo() == "desligado":
        return None
    cur.execute(SQL_PEDIDO, (pedido_id,))
    return cur.fetchone()


def pedido_criado(cur, pedido_id: UUID) -> None:
    """Pedido "Quero pegar": avisa o dono do objeto, com o link do objeto."""
    p = _pedido(cur, pedido_id)
    if p is None:
        return
    # RN134 revista: "<quem> quer pegar <objeto> por <N dias>.", o recado (se houver) e o link.
    # Pedido antigo, sem dias, mantém a frase de antes.
    frase = f"{p['quem']} quer pegar {p['objeto']}"
    linhas = [f"{frase} por {dias(p['dias'])}." if p["dias"] is not None else f"{frase}."]
    if p["recado"]:
        linhas.append(f'Recado: "{p["recado"]}"')
    linhas.append(f"Veja: {fila.link(f'/objetos/{p["objeto_id"]}', p['comunidade_id'])}")
    _enviar(cur, _dono(p), _texto(*linhas), "pedido_criado", papel=DONO)


def pedido_respondido(cur, pedido_id: UUID, hoje: date | None = None) -> None:
    """Pedido aprovado ou recusado: avisa quem pediu (evento pedido_aprovado / pedido_recusado).

    Aprovado com empréstimo (a aprovação já cria o empréstimo, revisão de 22/12): uma mensagem só,
    com o início ("hoje" quando a data do empréstimo é `hoje`, senão "em DD/MM/AAAA"), a data limite
    e o link do empréstimo em "Peguei emprestado"."""
    p = _pedido(cur, pedido_id)
    if p is None or p["situacao"] not in ("Aprovado", "Recusado"):
        return
    palavra = "aprovado" if p["situacao"] == "Aprovado" else "recusado"
    frase = f"Seu pedido para pegar {p['objeto']} foi {palavra} por {p['dono']}."
    emprestimo_id, papel = None, QUEM_PEDIU
    if palavra == "aprovado" and p["emprestimo_id"] is not None:
        emprestimo_id, papel = p["emprestimo_id"], QUEM_PEGOU
        inicio = "hoje" if p["data_emprestimo"] == hoje else f"em {fmt(p['data_emprestimo'])}"
        linhas = [
            f"{frase} O empréstimo começa {inicio}: devolver até {fmt(p['data_limite'])}.",
            f"Veja: {fila.link(f'/peguei-emprestado/{p["emprestimo_id"]}', p['comunidade_id'])}",
        ]
    else:
        linhas = [frase, f"Veja: {fila.link('/comunidade', p['comunidade_id'])}"]
    _enviar(cur, p["quem_telefone"] if p["quem_avisos"] else None, _texto(*linhas), f"pedido_{palavra}",
            emprestimo_id, papel)
