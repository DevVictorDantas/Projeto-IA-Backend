"""Envio em segundo plano das mensagens pendentes da fila.

`enviar_pendentes` pega as mensagens de saída Pendentes (ordem de criação) e chama o transporte,
uma por transação (FOR UPDATE SKIP LOCKED: duas execuções ao mesmo tempo não pegam a mesma).
Sucesso → Enviada. Erro → tentativas + 1 e o erro gravado; na 3ª tentativa (ou erro definitivo,
ex.: "destino é o número conectado") → Falhou. Erros do WAHA nunca chegam a quem usa as telas.

`ciclo_de_envio` roda no lifespan da API (app/main.py) só quando WHATSAPP_MODO não é "desligado".
Nos testes, chame `enviar_pendentes(transporte)` direto.
"""

import asyncio
import logging

from app import db
from app.whatsapp.transporte import ErroEnvio, Transporte, transporte_do_modo

log = logging.getLogger("empresta_ai.whatsapp")

MAX_TENTATIVAS = 3
INTERVALO_SEGUNDOS = 3.0


def enviar_pendentes(transporte: Transporte | None = None, limite: int = 50) -> int:
    """Entrega até `limite` mensagens pendentes. Devolve quantas foram marcadas Enviada.
    Sem transporte (modo desligado) não faz nada."""
    transporte = transporte if transporte is not None else transporte_do_modo()
    if transporte is None:
        return 0
    enviadas = 0
    conexao = db.conectar()
    try:
        for _ in range(limite):
            with conexao, conexao.cursor() as cur:
                cur.execute(
                    "SELECT id, telefone, texto, tentativas FROM mensagem_whatsapp"
                    " WHERE situacao = 'Pendente' AND direcao = 'saida' ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED"
                )
                msg = cur.fetchone()
                if msg is None:
                    break
                tentativas = msg["tentativas"] + 1
                try:
                    transporte.enviar(msg["telefone"], msg["texto"])
                except ErroEnvio as erro:
                    situacao = "Falhou" if erro.definitivo or tentativas >= MAX_TENTATIVAS else "Pendente"
                    cur.execute(
                        "UPDATE mensagem_whatsapp SET tentativas = %s, erro = %s, situacao = %s WHERE id = %s",
                        (tentativas, str(erro), situacao, msg["id"]),
                    )
                    if situacao == "Pendente":
                        break  # tenta de novo no próximo ciclo, sem martelar o WAHA agora
                    continue
                cur.execute(
                    "UPDATE mensagem_whatsapp SET tentativas = %s, erro = NULL, situacao = 'Enviada', enviada_em = now()"
                    " WHERE id = %s",
                    (tentativas, msg["id"]),
                )
                enviadas += 1
    finally:
        conexao.close()
    return enviadas


async def ciclo_de_envio(intervalo: float = INTERVALO_SEGUNDOS) -> None:
    """Laço do lifespan: a cada `intervalo` segundos, entrega as pendentes (numa thread, para não
    travar a API). Qualquer erro vai para o log e o laço continua."""
    transporte = transporte_do_modo()
    if transporte is None:
        return
    while True:
        try:
            await asyncio.to_thread(enviar_pendentes, transporte)
        except Exception:  # noqa: BLE001 — o envio nunca derruba a API
            log.exception("Falha no envio das mensagens do WhatsApp")
        await asyncio.sleep(intervalo)
