"""WhatsApp: webhook do WAHA e simulador local (sem login).

- POST /whatsapp/webhook — só para o WAHA. Confere o HMAC (cabeçalho X-Webhook-Hmac: SHA-512 em
  hexadecimal do corpo bruto, com a chave WHATSAPP_WEBHOOK_SEGREDO; sem chave configurada ou
  assinatura errada → 401). Aceita só o evento "message" de conversa individual em texto: ignora
  as próprias (fromMe), grupos (@g.us), status/canais, mídia e corpo vazio. Remetente "@lid": pede
  o número ao WAHA (GET /api/{sessao}/lids/{lid}); sem número → ignorado. O resto vai para o
  tratador do menu (app/whatsapp/menu.py). Sempre 200 {respostas} quando a assinatura confere,
  para o WAHA não repetir mensagens ignoradas. Mensagem com `payload.id` já tratado (o WAHA reenviou)
  é ignorada (RN153: ids em whatsapp_entrada_vista). Evento "session.status" grava o status da
  sessão em whatsapp_canal.
- GET /whatsapp/situacao (logado) — modo e situação do canal, para a tela avisar quando o WhatsApp
  está fora ou pausado.
- /simulador-whatsapp/... — só com WHATSAPP_MODO=simulador (senão 404 "Não encontrado"):
  telefones cadastrados, conversa de um telefone (entradas e saídas Pendentes ou Enviadas) e envio
  de uma mensagem como se viesse daquele telefone (mesmo tratador do webhook).
  Ferramenta de demonstração local: sem login (decisão do construtor).
"""

import hashlib
import hmac
import json
import logging
import os
from typing import Annotated

from fastapi.concurrency import run_in_threadpool
from fastapi import APIRouter, Depends, HTTPException, Request, status
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel, Field

from app.db import get_conexao
from app.seguranca import ContaAtual
from app.whatsapp import fila, menu
from app.whatsapp.envio import gravar_situacao
from app.whatsapp.telefone import normalizar, variantes
from app.whatsapp.transporte import SESSAO_PADRAO, SITUACAO_OK, WAHA_URL_PADRAO, TransporteWaha

log = logging.getLogger("empresta_ai.whatsapp")

router = APIRouter(tags=["whatsapp"])
Banco = Annotated[Conexao, Depends(get_conexao)]

CABECALHO_HMAC = "X-Webhook-Hmac"
MSG_ASSINATURA = "Assinatura inválida"
MSG_NAO_ENCONTRADO = "Não encontrado"


# ---------- webhook do WAHA ----------


def assinatura_valida(corpo: bytes, assinatura: str | None) -> bool:
    segredo = os.getenv("WHATSAPP_WEBHOOK_SEGREDO", "").strip()
    if not segredo or not assinatura:
        return False
    esperada = hmac.new(segredo.encode(), corpo, hashlib.sha512).hexdigest()
    return hmac.compare_digest(esperada, assinatura.strip().lower())


def numero_do_lid(lid: str) -> str | None:
    """Número de um remetente @lid, perguntado ao WAHA (substituível nos testes)."""
    transporte = TransporteWaha(
        os.getenv("WAHA_URL", "").strip() or WAHA_URL_PADRAO,
        os.getenv("WAHA_API_KEY", "").strip(),
        os.getenv("WAHA_SESSAO", "").strip() or SESSAO_PADRAO,
    )
    try:
        return transporte.numero_do_lid(lid)
    finally:
        transporte.cliente.close()


def remetente(dados: dict) -> tuple[str, str] | None:
    """(telefone, texto) de um evento "message" que deve ir ao menu, ou None para ignorar."""
    if dados.get("event") != "message":
        return None
    payload = dados.get("payload")
    if not isinstance(payload, dict) or payload.get("fromMe") or payload.get("hasMedia"):
        return None
    texto = payload.get("body")
    origem = payload.get("from")
    if not isinstance(texto, str) or not texto.strip() or not isinstance(origem, str) or "@" not in origem:
        return None
    usuario, dominio = origem.split("@", 1)
    if dominio in ("c.us", "s.whatsapp.net"):
        numero = normalizar(usuario)
    elif dominio == "lid":
        numero = numero_do_lid(origem)
    else:  # g.us (grupo), broadcast (status), newsletter (canal)...
        return None
    return (numero, texto) if numero else None


@router.post("/whatsapp/webhook")
async def webhook(request: Request, conexao: Banco) -> dict:
    corpo = await request.body()
    if not assinatura_valida(corpo, request.headers.get(CABECALHO_HMAC)):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, MSG_ASSINATURA)
    try:
        dados = json.loads(corpo)
    except ValueError:
        return {"respostas": 0}
    if not isinstance(dados, dict):
        return {"respostas": 0}
    # remetente (pode perguntar o @lid ao WAHA) e o menu (banco) são bloqueantes: fora do laço de eventos
    return {"respostas": await run_in_threadpool(_processar, dados, conexao)}


def _processar(dados: dict, conexao: Conexao) -> int:
    evento = dados.get("event")
    payload = dados.get("payload")
    if evento == "session.status":
        situacao = payload.get("status") if isinstance(payload, dict) else None
        if isinstance(situacao, str) and situacao.strip():
            with conexao.cursor() as cur:
                gravar_situacao(cur, situacao.strip().upper()[:40])
        return 0
    if evento == "message" and isinstance(payload, dict) and isinstance(payload.get("id"), str) and payload["id"]:
        # RN153: o id entra na mesma transação do menu (se o menu falhar, o reenvio do WAHA é tratado)
        with conexao.cursor() as cur:
            cur.execute(
                "INSERT INTO whatsapp_entrada_vista (id) VALUES (%s) ON CONFLICT DO NOTHING RETURNING id",
                (payload["id"][:200],),
            )
            if cur.fetchone() is None:
                return 0
    entrada = remetente(dados)
    return menu.tratar_entrada(conexao, *entrada) if entrada else 0


# ---------- situação do canal ----------


@router.get("/whatsapp/situacao")
def situacao(_: ContaAtual, conexao: Banco) -> dict:
    """{modo, canal, desde}: canal "desligado" (modo desligado), "ok" (simulador; ou WAHA com a
    sessão WORKING ou ainda não consultada), "pausado" (bloqueio do WhatsApp, até pausado_ate) ou
    "fora" (sessão em outro status). desde = quando o canal ficou pausado ou fora; null nos demais."""
    atual = fila.modo()
    if atual == "desligado":
        return {"modo": atual, "canal": "desligado", "desde": None}
    if atual == "simulador":
        return {"modo": atual, "canal": "ok", "desde": None}
    with conexao.cursor() as cur:
        cur.execute(
            "SELECT situacao, atualizado_em, coalesce(pausado_ate > now(), false) AS pausado"
            " FROM whatsapp_canal WHERE id = 1"
        )
        linha = cur.fetchone()
    if linha is None:
        return {"modo": atual, "canal": "ok", "desde": None}
    if linha["pausado"]:
        return {"modo": atual, "canal": "pausado", "desde": linha["atualizado_em"]}
    if linha["situacao"] in (SITUACAO_OK, "desconhecida"):
        return {"modo": atual, "canal": "ok", "desde": None}
    return {"modo": atual, "canal": "fora", "desde": linha["atualizado_em"]}


# ---------- simulador ----------


def simulador_ligado() -> None:
    if fila.modo() != "simulador":
        raise HTTPException(status.HTTP_404_NOT_FOUND, MSG_NAO_ENCONTRADO)


simulador = APIRouter(prefix="/simulador-whatsapp", tags=["whatsapp"], dependencies=[Depends(simulador_ligado)])


class MensagemSimulada(BaseModel):
    telefone: str = Field(max_length=40)
    texto: str = Field(max_length=1000)


@simulador.get("/telefones")
def telefones(conexao: Banco) -> dict:
    with conexao.cursor() as cur:
        return {"itens": fila.listar_telefones(cur)}


@simulador.get("/conversas/{telefone}")
def conversa(telefone: str, conexao: Banco) -> dict:
    """Mensagens do número (com e sem o 9º dígito), em ordem de criação: entradas e saídas
    Pendentes ou Enviadas (não depende do ciclo de envio já ter passado)."""
    numero = normalizar(telefone)
    if not numero:
        return {"telefone": telefone, "nome": None, "mensagens": []}
    formas = variantes(numero)
    with conexao.cursor() as cur:
        conta = fila.buscar_conta_por_telefone(cur, numero)
        if conta is not None:
            nome = conta["username"]
        else:
            contatos = fila.buscar_contatos_por_telefone(cur, numero)
            nome = contatos[0]["nome"] if contatos else None
        cur.execute(
            "SELECT id, direcao, texto, criada_em FROM mensagem_whatsapp WHERE telefone = ANY(%s)"
            " AND (direcao = 'entrada' OR situacao IN ('Pendente', 'Enviada')) ORDER BY criada_em, id",
            (formas,),
        )
        mensagens = cur.fetchall()
    return {"telefone": numero, "nome": nome, "mensagens": mensagens}


@simulador.post("/mensagens")
def enviar(mensagem: MensagemSimulada, conexao: Banco) -> dict:
    return {"respostas": menu.tratar_entrada(conexao, mensagem.telefone, mensagem.texto)}

