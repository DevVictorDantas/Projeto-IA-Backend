"""Lembretes automáticos pelo WhatsApp: prazo próximo e atraso (RN145–RN147).

`gerar_lembretes(conexao, agora)` percorre as comunidades ativas e, em cada uma, os empréstimos em
aberto (sem encerramento e sem cancelamento), e enfileira:
- prazo próximo (RN145): uma vez por data limite, quando `prazo_proximo` (RN45) é verdadeiro e o
  empréstimo não foi registrado hoje (quem registrou hoje já recebeu a data no aviso do registro);
- atraso (RN146): avisos 1, 2 e 3 nos dias 1, 4 e 7 de atraso (contados do vencimento efetivo);
  depois de um dia perdido, manda o aviso da vez só enquanto o dia está na faixa dele (aviso n nos
  dias 3n−2 a 3n; nunca um anterior) e nunca mais de 3 por data limite; passado o dia 9, nenhum.
Só entre 09:00 e 19:59 de Brasília (RN147). Cada lembrete gerado fica em aviso_prazo (fora do RLS),
gravado na mesma transação das mensagens: se o INSERT não entra (outra execução já gerou), nada é
enfileirado. Uma transação por empréstimo. Destinatários e consentimentos: os de app/whatsapp/avisos.py.

`ciclo_de_lembretes` roda no lifespan da API (app/main.py) só quando WHATSAPP_MODO não é "desligado".
Nos testes, chame `gerar_lembretes` com o instante desejado (a função nunca lê o relógio).
"""

import asyncio
import logging
from datetime import UTC, date, datetime
from uuid import UUID

from app import db
from app.nucleo.datas import (
    FUSO_BRASILIA,
    PontosFacultativos,
    Situacao,
    dias,
    dias_atraso_aberto,
    fmt,
    hoje_brasilia,
    prazo_proximo,
    situacao,
    texto_painel,
    vencimento_efetivo,
)
from app.servicos import confs_das_contas, datas_de
from app.whatsapp import fila
from app.whatsapp.avisos import DONO, QUEM_PEGOU, SQL_EMPRESTIMO, _dono, _enviar, _quem_pegou, _texto, _veja_quem_pegou

log = logging.getLogger("empresta_ai.whatsapp")

INTERVALO_SEGUNDOS = 600.0
HORA_INICIO = 9  # RN147: 09:00 a 19:59 de Brasília
HORA_FIM = 20
MAX_AVISOS_ATRASO = 3
DIAS_ENTRE_AVISOS_ATRASO = 3

PRAZO_PROXIMO = "prazo_proximo"
ATRASO = "atraso"

SQL_EM_ABERTO = (
    "SELECT id, conta_id, data_emprestimo, data_limite FROM emprestimo"
    " WHERE comunidade_id = %s AND encerramento IS NULL AND cancelado_em IS NULL ORDER BY data_limite, id"
)
SQL_DATAS = (
    "SELECT data_emprestimo, data_limite, encerramento, cancelado_em FROM emprestimo WHERE id = %s AND comunidade_id = %s"
)


def na_janela(agora: datetime) -> bool:
    """RN147: a hora de Brasília está entre 09:00 e 19:59?"""
    if agora.tzinfo is None:
        raise ValueError("O instante atual precisa ter fuso horário")
    return HORA_INICIO <= agora.astimezone(FUSO_BRASILIA).hour < HORA_FIM


def numero_do_atraso(dias_atraso: int) -> int | None:
    """RN146: o aviso de atraso da faixa do dia — dias 1–3 → 1, 4–6 → 2, 7–9 → 3 (3n−2 ≤ d ≤ 3n).
    Fora das faixas (d < 1 ou d > 9) → None: depois do dia 9 nenhum aviso de atraso é gerado, para
    que a limpeza de aviso_prazo antigo (retenção de 90 dias) não faça um atraso longo receber de novo."""
    if dias_atraso < 1:
        return None
    n = 1 + (dias_atraso - 1) // DIAS_ENTRE_AVISOS_ATRASO
    return n if n <= MAX_AVISOS_ATRASO else None


def _lembrete_devido(cur, emprestimo_id: UUID, linha: dict, hoje: date, conf: PontosFacultativos) -> tuple[str, int] | None:
    """(tipo, numero) do lembrete a gerar hoje, ou None (inclusive se já foi gerado)."""
    emp = datas_de(linha)
    sit = situacao(emp, hoje, conf)
    if sit is Situacao.ATRASADO:
        n = numero_do_atraso(dias_atraso_aberto(emp, hoje, conf))
        if n is None:
            return None
        cur.execute(
            "SELECT 1 FROM aviso_prazo WHERE emprestimo_id = %s AND tipo = %s AND data_limite = %s AND numero >= %s",
            (emprestimo_id, ATRASO, emp.data_limite, n),
        )
        return None if cur.fetchone() is not None else (ATRASO, n)
    if prazo_proximo(emp, hoje, conf) and emp.data_emprestimo < hoje:
        cur.execute(
            "SELECT 1 FROM aviso_prazo WHERE emprestimo_id = %s AND tipo = %s AND data_limite = %s AND numero = 1",
            (emprestimo_id, PRAZO_PROXIMO, emp.data_limite),
        )
        return None if cur.fetchone() is not None else (PRAZO_PROXIMO, 1)
    return None


def _enfileirar_lembrete(cur, e: dict, tipo: str, hoje: date, conf: PontosFacultativos) -> int:
    """Monta e enfileira as mensagens (quem pegou e dono). Devolve quantas entraram na fila."""
    emp = datas_de(e)
    link_dono = f"Veja: {fila.link(f'/emprestimos/{e["id"]}', e['comunidade_id'])}"
    if tipo == PRAZO_PROXIMO:
        if hoje > emp.data_limite:  # tolerância (RN28): o prazo venceu, mas ainda dá para devolver sem atraso
            prazo = (f"venceu em {fmt(emp.data_limite)}; dá para devolver sem atraso até "
                     f"{fmt(vencimento_efetivo(emp.data_limite, conf))}")
        else:
            prazo = f"{texto_painel(emp, hoje, conf)} ({fmt(emp.data_limite)})"
        evento = "lembrete_prazo"
        para_quem_pegou = _texto(f"Lembrete: {e['objeto']}, que {e['dono']} te emprestou, {prazo}.", *_veja_quem_pegou(e))
        para_dono = _texto(f"Lembrete: o empréstimo de {e['objeto']} para {e['contato']} {prazo}.", link_dono)
    else:
        atraso = dias(dias_atraso_aberto(emp, hoje, conf))
        evento = "lembrete_atraso"
        para_quem_pegou = _texto(
            f"{e['objeto']}, que {e['dono']} te emprestou, está atrasado há {atraso}. Combine a devolução com {e['dono']}.",
            *_veja_quem_pegou(e),
        )
        para_dono = _texto(f"{e['objeto']} com {e['contato']} está atrasado há {atraso}.", link_dono)
    enviadas = _enviar(cur, _quem_pegou(e), para_quem_pegou, evento, e["id"], QUEM_PEGOU)
    enviadas += _enviar(cur, _dono(e), para_dono, evento, e["id"], DONO)
    return int(enviadas)


def _lembrar_emprestimo(conexao, comunidade_id: UUID, emprestimo_id: UUID, hoje: date, conf: PontosFacultativos) -> int:
    """Uma transação: relê o empréstimo, decide o lembrete, grava aviso_prazo e enfileira."""
    with conexao, conexao.cursor() as cur:
        db.definir_comunidade(conexao, comunidade_id)
        cur.execute(SQL_DATAS, (emprestimo_id, comunidade_id))
        linha = cur.fetchone()
        if linha is None or linha["encerramento"] is not None or linha["cancelado_em"] is not None:
            return 0
        devido = _lembrete_devido(cur, emprestimo_id, linha, hoje, conf)
        if devido is None:
            return 0
        tipo, numero = devido
        cur.execute(
            "INSERT INTO aviso_prazo (emprestimo_id, tipo, data_limite, numero) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT DO NOTHING RETURNING numero",
            (emprestimo_id, tipo, linha["data_limite"], numero),
        )
        if cur.fetchone() is None:  # outra execução gerou este mesmo lembrete
            return 0
        cur.execute(SQL_EMPRESTIMO, (emprestimo_id,))
        e = cur.fetchone()
        return _enfileirar_lembrete(cur, e, tipo, hoje, conf)


def gerar_lembretes(conexao, agora: datetime) -> int:
    """Gera os lembretes devidos em `agora` (com fuso). Devolve quantas mensagens enfileirou."""
    if fila.modo() == "desligado" or not na_janela(agora):
        return 0
    hoje = hoje_brasilia(agora)
    with conexao, conexao.cursor() as cur:
        cur.execute("SELECT id FROM comunidade WHERE ativa ORDER BY id")
        comunidades = [linha["id"] for linha in cur.fetchall()]
    total = 0
    for comunidade_id in comunidades:
        with conexao, conexao.cursor() as cur:
            db.definir_comunidade(conexao, comunidade_id)
            cur.execute(SQL_EM_ABERTO, (comunidade_id,))
            emprestimos = cur.fetchall()
            confs = confs_das_contas(cur, [e["conta_id"] for e in emprestimos], comunidade_id)
        for e in emprestimos:
            total += _lembrar_emprestimo(conexao, comunidade_id, e["id"], hoje, confs[e["conta_id"]])
    return total


def _rodar_uma_vez() -> int:
    conexao = db.conectar()
    try:
        return gerar_lembretes(conexao, datetime.now(UTC))
    finally:
        conexao.close()


async def ciclo_de_lembretes(intervalo: float = INTERVALO_SEGUNDOS) -> None:
    """Laço do lifespan: a cada `intervalo` segundos, gera os lembretes devidos (numa thread, para
    não travar a API). Qualquer erro vai para o log e o laço continua."""
    if fila.modo() == "desligado":
        return
    while True:
        try:
            await asyncio.to_thread(_rodar_uma_vez)
        except Exception:  # noqa: BLE001 — os lembretes nunca derrubam a API
            log.exception("Falha ao gerar os lembretes do WhatsApp")
        await asyncio.sleep(intervalo)
