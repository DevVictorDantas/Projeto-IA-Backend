"""Envio em segundo plano das mensagens pendentes da fila, com as travas do WhatsApp real.

`enviar_pendentes` entrega as mensagens de saída Pendentes **uma por vez**, em ordem de criação,
só as que já podem sair (`proxima_tentativa_em <= now()`), uma por transação (FOR UPDATE SKIP
LOCKED: duas execuções ao mesmo tempo não pegam a mesma). Sucesso → Enviada.

Travas (RN138 revista, RN148) — valem só para o transporte real (WAHA); o simulador não sai da máquina:
- canal pausado (`whatsapp_canal.pausado_ate` no futuro) → nada sai;
- sessão do WAHA diferente de WORKING → nada sai nem gasta tentativa (grava em whatsapp_canal);
- destino fora de WHATSAPP_DESTINOS_PERMITIDOS → Falhou na hora;
- mais de LIMITE_POR_HORA Enviadas para o número (qualquer forma) na última hora → espera 10 min;
- INTERVALO_MINIMO (5 s) entre dois envios reais, mais o "digitando" do transporte;
- erro temporário → espera 30 s (1ª) e 2 min (2ª); a 3ª → Falhou. Definitivo → Falhou na hora;
- bloqueio do WhatsApp (429, 463, 475) → canal pausado 30 min, a mensagem volta a Pendente sem
  gastar tentativa.

Erros do WAHA nunca chegam a quem usa as telas (ficam em mensagem_whatsapp.erro, sem telefone).

`ciclo_de_envio` roda no lifespan da API (app/main.py) só quando WHATSAPP_MODO não é "desligado" e,
uma vez por hora, apaga o que passou do prazo de guarda (`limpar_antigos`, RN151).
Nos testes, chame `enviar_pendentes(transporte, dormir=..., relogio=...)` direto.
"""

import asyncio
import logging
import os
import time
from collections.abc import Callable

from app import db
from app.whatsapp.telefone import normalizar, variantes
from app.whatsapp.transporte import SITUACAO_OK, ErroBloqueio, ErroEnvio, Transporte, transporte_do_modo

log = logging.getLogger("empresta_ai.whatsapp")

MAX_TENTATIVAS = 3
INTERVALO_SEGUNDOS = 3.0  # de quanto em quanto tempo o ciclo olha a fila
INTERVALO_MINIMO = 5.0  # segundos entre dois envios reais
LIMITE_POR_HORA = 10  # mensagens Enviadas para o mesmo número na última hora
ESPERA_LIMITE = "10 minutes"  # passou do limite por número: tenta de novo depois disso
ESPERAS = {1: "30 seconds", 2: "2 minutes"}  # depois da 1ª e da 2ª falha temporária
PAUSA_BLOQUEIO = "30 minutes"  # bloqueio do WhatsApp (429/463/475)
LIMPEZA_SEGUNDOS = 3600.0  # retenção: uma vez por hora
MSG_FORA_DA_LISTA = "destino fora da lista de permitidos"
VARIAVEL_PERMITIDOS = "WHATSAPP_DESTINOS_PERMITIDOS"


def destinos_permitidos() -> set[str] | None:
    """Números liberados para o transporte real, lidos de WHATSAPP_DESTINOS_PERMITIDOS a cada envio:
    lista separada por vírgula, cada número em qualquer formato, guardado com e sem o 9º dígito.
    "*" = todos (devolve None). Vazia ou ausente = nenhum (conjunto vazio)."""
    itens = [i.strip() for i in os.getenv(VARIAVEL_PERMITIDOS, "").split(",") if i.strip()]
    if "*" in itens:
        return None
    permitidos: set[str] = set()
    for item in itens:
        numero = normalizar(item)
        if numero:
            permitidos.update(variantes(numero))
    return permitidos


def _permitido(numero: str, permitidos: set[str] | None) -> bool:
    return permitidos is None or any(forma in permitidos for forma in variantes(numero))


def canal_pausado(cur) -> bool:
    cur.execute("SELECT 1 FROM whatsapp_canal WHERE id = 1 AND pausado_ate > now()")
    return cur.fetchone() is not None


def gravar_situacao(cur, situacao: str) -> None:
    """Grava o status da sessão do WAHA em whatsapp_canal (atualizado_em muda só quando o status muda)."""
    cur.execute(
        "INSERT INTO whatsapp_canal (id, situacao, atualizado_em) VALUES (1, %s, now())"
        " ON CONFLICT (id) DO UPDATE SET situacao = EXCLUDED.situacao,"
        " atualizado_em = CASE WHEN whatsapp_canal.situacao = EXCLUDED.situacao"
        " THEN whatsapp_canal.atualizado_em ELSE now() END",
        (situacao,),
    )


def _pausar_canal(cur) -> None:
    cur.execute(
        "INSERT INTO whatsapp_canal (id, pausado_ate, atualizado_em) VALUES (1, now() + %s::interval, now())"
        " ON CONFLICT (id) DO UPDATE SET pausado_ate = EXCLUDED.pausado_ate, atualizado_em = now()",
        (PAUSA_BLOQUEIO,),
    )


def _ha_pendentes(cur) -> bool:
    cur.execute(
        "SELECT 1 FROM mensagem_whatsapp WHERE situacao = 'Pendente' AND direcao = 'saida'"
        " AND proxima_tentativa_em <= now() LIMIT 1"
    )
    return cur.fetchone() is not None


def _enviadas_na_ultima_hora(cur, numero: str) -> int:
    cur.execute(
        "SELECT count(*) AS n FROM mensagem_whatsapp WHERE direcao = 'saida' AND situacao = 'Enviada'"
        " AND telefone = ANY(%s) AND enviada_em > now() - interval '1 hour'",
        (variantes(numero),),
    )
    return cur.fetchone()["n"]


def enviar_pendentes(
    transporte: Transporte | None = None,
    limite: int = 50,
    dormir: Callable[[float], None] = time.sleep,
    relogio: Callable[[], float] = time.monotonic,
) -> int:
    """Entrega até `limite` mensagens pendentes. Devolve quantas foram marcadas Enviada.
    Sem transporte (modo desligado) não faz nada. `dormir` e `relogio` são injetáveis (testes)."""
    transporte = transporte if transporte is not None else transporte_do_modo()
    if transporte is None:
        return 0
    real = getattr(transporte, "real", False)
    enviadas = 0
    conexao = db.conectar()
    try:
        with conexao, conexao.cursor() as cur:
            if not _ha_pendentes(cur):
                return 0
            if real:
                if canal_pausado(cur):
                    return 0
                situacao = transporte.situacao_da_sessao()
                gravar_situacao(cur, situacao)
                if situacao != SITUACAO_OK:
                    return 0
        permitidos = destinos_permitidos() if real else None
        for _ in range(limite):
            with conexao, conexao.cursor() as cur:
                cur.execute(
                    "SELECT id, telefone, texto, tentativas FROM mensagem_whatsapp"
                    " WHERE situacao = 'Pendente' AND direcao = 'saida' AND proxima_tentativa_em <= now()"
                    " ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED"
                )
                msg = cur.fetchone()
                if msg is None:
                    break
                if real and not _permitido(msg["telefone"], permitidos):
                    cur.execute(
                        "UPDATE mensagem_whatsapp SET erro = %s, situacao = 'Falhou' WHERE id = %s",
                        (MSG_FORA_DA_LISTA, msg["id"]),
                    )
                    continue
                if real and _enviadas_na_ultima_hora(cur, msg["telefone"]) >= LIMITE_POR_HORA:
                    cur.execute(
                        "UPDATE mensagem_whatsapp SET proxima_tentativa_em = now() + %s::interval WHERE id = %s",
                        (ESPERA_LIMITE, msg["id"]),
                    )
                    continue
                if real:
                    _esperar_intervalo(transporte, dormir, relogio)
                tentativas = msg["tentativas"] + 1
                try:
                    transporte.enviar(msg["telefone"], msg["texto"])
                except ErroBloqueio as erro:
                    if real:
                        transporte.ultimo_envio = relogio()
                    cur.execute("UPDATE mensagem_whatsapp SET erro = %s WHERE id = %s", (str(erro), msg["id"]))
                    _pausar_canal(cur)
                    log.warning("WhatsApp limitou o envio (%s): fila pausada por %s", erro, PAUSA_BLOQUEIO)
                    break
                except ErroEnvio as erro:
                    if real:
                        transporte.ultimo_envio = relogio()
                    if erro.definitivo or tentativas >= MAX_TENTATIVAS:
                        cur.execute(
                            "UPDATE mensagem_whatsapp SET tentativas = %s, erro = %s, situacao = 'Falhou' WHERE id = %s",
                            (tentativas, str(erro), msg["id"]),
                        )
                        continue
                    cur.execute(
                        "UPDATE mensagem_whatsapp SET tentativas = %s, erro = %s,"
                        " proxima_tentativa_em = now() + %s::interval WHERE id = %s",
                        (tentativas, str(erro), ESPERAS[tentativas], msg["id"]),
                    )
                    break  # tenta de novo depois da espera, sem martelar o WAHA agora
                if real:
                    transporte.ultimo_envio = relogio()
                cur.execute(
                    "UPDATE mensagem_whatsapp SET tentativas = %s, erro = NULL, situacao = 'Enviada', enviada_em = now()"
                    " WHERE id = %s",
                    (tentativas, msg["id"]),
                )
                enviadas += 1
    finally:
        conexao.close()
    return enviadas


def _esperar_intervalo(transporte, dormir: Callable[[float], None], relogio: Callable[[], float]) -> None:
    """Garante INTERVALO_MINIMO segundos desde o último envio real deste transporte."""
    ultimo = getattr(transporte, "ultimo_envio", None)
    if ultimo is None:
        return
    falta = INTERVALO_MINIMO - (relogio() - ultimo)
    if falta > 0:
        dormir(falta)


def limpar_antigos() -> dict[str, int]:
    """Retenção (RN151): apaga mensagens com mais de 90 dias (menos as Pendentes), ids de mensagens
    recebidas com mais de 7 dias e lembretes gerados (aviso_prazo) com mais de 90 dias. Devolve
    quantas linhas saíram de cada tabela."""
    apagadas: dict[str, int] = {}
    conexao = db.conectar()
    try:
        with conexao, conexao.cursor() as cur:
            cur.execute(
                "DELETE FROM mensagem_whatsapp WHERE situacao <> 'Pendente' AND criada_em < now() - interval '90 days'"
            )
            apagadas["mensagem_whatsapp"] = cur.rowcount
            cur.execute("DELETE FROM whatsapp_entrada_vista WHERE em < now() - interval '7 days'")
            apagadas["whatsapp_entrada_vista"] = cur.rowcount
            cur.execute("SELECT to_regclass('aviso_prazo') IS NOT NULL AS existe")
            if cur.fetchone()["existe"]:
                cur.execute("DELETE FROM aviso_prazo WHERE gerado_em < now() - interval '90 days'")
                apagadas["aviso_prazo"] = cur.rowcount
    finally:
        conexao.close()
    return apagadas


async def ciclo_de_envio(intervalo: float = INTERVALO_SEGUNDOS, relogio: Callable[[], float] = time.monotonic) -> None:
    """Laço do lifespan: a cada `intervalo` segundos, entrega as pendentes (numa thread, para não
    travar a API) e, uma vez por hora, apaga o que passou do prazo de guarda. Qualquer erro vai
    para o log e o laço continua."""
    transporte = transporte_do_modo()
    if transporte is None:
        return
    ultima_limpeza: float | None = None
    while True:
        agora = relogio()
        if ultima_limpeza is None or agora - ultima_limpeza >= LIMPEZA_SEGUNDOS:
            ultima_limpeza = agora
            try:
                await asyncio.to_thread(limpar_antigos)
            except Exception:  # noqa: BLE001 — a limpeza nunca derruba a API
                log.exception("Falha na limpeza das mensagens antigas do WhatsApp")
        try:
            await asyncio.to_thread(enviar_pendentes, transporte)
        except Exception:  # noqa: BLE001 — o envio nunca derruba a API
            log.exception("Falha no envio das mensagens do WhatsApp")
        await asyncio.sleep(intervalo)
