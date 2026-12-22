"""Ponto de entrada da API do Empresta Aí."""

import asyncio
import contextlib
import logging
import os
from contextlib import asynccontextmanager
from typing import Annotated

import psycopg2
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from psycopg2.extensions import connection as Conexao

from app.db import get_conexao
from app.rotas import (
    auth,
    comunidades,
    configuracoes,
    contas,
    contatos,
    convites,
    emprestimos,
    objetos,
    painel,
    participacoes,
    peguei_emprestado,
    permissoes,
    vitrine,
    whatsapp,
)
from app.seguranca import CABECALHO_EXPIRA_EM, CABECALHO_TOKEN
from app.nucleo.imagens import MSG_TAMANHO_FOTO, TAMANHO_MAXIMO_FOTO
from app.servicos import ErroRegra
from app.whatsapp import fila as fila_whatsapp
from app.whatsapp.envio import ciclo_de_envio
from app.whatsapp.lembretes import ciclo_de_lembretes
from db.criar_banco import preparar_banco

log = logging.getLogger("empresta_ai")


@asynccontextmanager
async def ciclo_de_vida(_: FastAPI):
    # Cria as tabelas que faltarem (o banco DB_NAME já precisa existir). Se o PostgreSQL estiver fora do ar, a API sobe
    # mesmo assim e responde 503 até o banco voltar.
    try:
        preparar_banco()
    except psycopg2.Error as erro:
        log.error("Não foi possível preparar o banco: %s", erro)
    # Avisos pelo WhatsApp: entrega da fila e lembretes de prazo e atraso (RN145–RN147) em segundo
    # plano, só com WHATSAPP_MODO simulador ou waha.
    tarefas = []
    if fila_whatsapp.modo() != "desligado":
        tarefas = [asyncio.create_task(ciclo_de_envio()), asyncio.create_task(ciclo_de_lembretes())]
    yield
    for tarefa in tarefas:
        tarefa.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await tarefa


# Documentação interativa (/docs, /redoc, /openapi.json): ligada por padrão; em produção,
# API_DOCS=0 desliga, para não expor a lista de rotas.
DOCS_LIGADA = os.getenv("API_DOCS", "1").strip().lower() not in ("0", "false", "nao", "não")
app = FastAPI(
    title="Empresta Aí API",
    version="0.1.0",
    lifespan=ciclo_de_vida,
    docs_url="/docs" if DOCS_LIGADA else None,
    redoc_url="/redoc" if DOCS_LIGADA else None,
    openapi_url="/openapi.json" if DOCS_LIGADA else None,
)

@app.middleware("http")
async def renovar_sessao(request: Request, call_next):
    # RN76: todo pedido autenticado (aceito ou recusado) recomeça os 60 minutos. conta_atual
    # deixa o token novo em request.state; aqui ele vai para os cabeçalhos da resposta final,
    # inclusive das respostas montadas pelos tratadores de erro.
    resposta = await call_next(request)
    renovado = getattr(request.state, "token_renovado", None)
    if renovado is not None:
        token, expira_em = renovado
        resposta.headers[CABECALHO_TOKEN] = token
        resposta.headers[CABECALHO_EXPIRA_EM] = expira_em.isoformat()
    return resposta


# RN79: o envio da foto chega inteiro antes da rota rodar. Pedido declarado bem maior que o limite
# (folga para os cabeçalhos do multipart) é recusado logo, sem receber o arquivo.
LIMITE_PEDIDO_FOTO = TAMANHO_MAXIMO_FOTO + 64 * 1024


@app.middleware("http")
async def limitar_envio_de_foto(request: Request, call_next):
    envio_de_foto = (request.method == "PUT" and request.url.path.endswith("/foto")) or (
        request.method == "POST" and request.url.path.endswith("/devolucao")
    )
    if envio_de_foto:
        tamanho = request.headers.get("content-length", "")
        if tamanho.isdigit() and int(tamanho) > LIMITE_PEDIDO_FOTO:
            return JSONResponse(status_code=422, content={"detail": MSG_TAMANHO_FOTO, "erros": [MSG_TAMANHO_FOTO]})
    return await call_next(request)


# Frontend (React + Vite) em outro endereço: libera a origem e expõe os cabeçalhos com o token
# renovado a cada pedido (RN76), para o navegador deixar o frontend lê-los.
ORIGENS_FRONTEND = [o.strip() for o in os.getenv("FRONTEND_ORIGENS", "http://localhost:5173").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=ORIGENS_FRONTEND,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Comunidade"],
    expose_headers=[CABECALHO_TOKEN, CABECALHO_EXPIRA_EM],
)
app.include_router(auth.router)
app.include_router(participacoes.router)  # antes de comunidades: GET /comunidades/busca (pública)
app.include_router(comunidades.router)
app.include_router(contas.router)
app.include_router(permissoes.router)
app.include_router(painel.router)
app.include_router(objetos.router)
app.include_router(contatos.router)
app.include_router(emprestimos.router)
app.include_router(configuracoes.router)
app.include_router(peguei_emprestado.router)
app.include_router(vitrine.router)
app.include_router(convites.router)
app.include_router(whatsapp.router)  # webhook do WAHA (HMAC)
app.include_router(whatsapp.simulador)  # simulador: só com WHATSAPP_MODO=simulador (senão 404)


@app.exception_handler(ErroRegra)
async def regra_recusada(_: Request, erro: ErroRegra) -> JSONResponse:
    # Regra da espec: a primeira mensagem em "detail" e todas em "erros" (formulários com vários campos).
    return JSONResponse(status_code=erro.status_code, content={"detail": erro.erros[0], "erros": erro.erros})


@app.exception_handler(RequestValidationError)
async def dados_invalidos(_: Request, erro: RequestValidationError) -> JSONResponse:
    # Pedido fora do formato (campo faltando, tipo errado, texto grande demais). As regras da
    # espec são conferidas nas rotas, com as mensagens exatas; aqui fica um texto genérico em
    # português, com a lista de campos para o frontend. LACUNA: a espec não define este texto.
    campos = sorted({".".join(str(p) for p in e["loc"][1:]) for e in erro.errors() if len(e["loc"]) > 1})
    return JSONResponse(status_code=422, content={"detail": "Dados inválidos", "campos": campos})


@app.exception_handler(psycopg2.OperationalError)
async def banco_indisponivel(_: Request, __: Exception) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": "Banco de dados indisponível"})


@app.exception_handler(psycopg2.Error)
async def erro_de_banco(_: Request, erro: psycopg2.Error) -> JSONResponse:
    # Qualquer outro erro do banco: registra no log e devolve uma mensagem genérica. O texto do
    # erro (SQL, nomes de tabela, constraints) nunca vai para o cliente, para não dar pistas a
    # quem tenta injetar SQL.
    log.error("Erro de banco (%s): %s", erro.pgcode, erro)
    return JSONResponse(status_code=500, content={"detail": "Erro interno"})


@app.get("/saude", tags=["infra"])
def saude(conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict[str, str]:
    """Confirma que a API está no ar e que o banco responde."""
    with conexao.cursor() as cur:
        cur.execute("SELECT 1")
    return {"api": "ok", "banco": "ok"}
