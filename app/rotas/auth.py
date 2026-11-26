"""Entrada no sistema (HU01): login com e-mail ou nome de usuário e token de 60 minutos."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel, Field

from app.db import get_conexao
from app.seguranca import (
    MSG_CONTA_DESATIVADA,
    MSG_LOGIN_INVALIDO,
    ContaAtual,
    encerrar_sessoes,
    buscar_conta_para_login,
    criar_token,
    senha_confere_e_atualiza,
)

router = APIRouter(prefix="/auth", tags=["autenticação"])


class PedidoEntrar(BaseModel):
    login: str = Field(min_length=1, max_length=254, description="E-mail ou nome de usuário (RN75)")
    senha: str = Field(min_length=1, max_length=128)


class ContaResumo(BaseModel):
    id: UUID
    email: str
    username: str
    perfil: str


class RespostaEntrar(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expira_em: datetime  # RN76: o frontend volta para a tela de entrar nesse momento
    conta: ContaResumo


@router.post("/entrar", response_model=RespostaEntrar)
def entrar(pedido: PedidoEntrar, conexao: Annotated[Conexao, Depends(get_conexao)]) -> RespostaEntrar:
    conta = buscar_conta_para_login(conexao, pedido.login.strip())
    confere, hash_novo = senha_confere_e_atualiza(pedido.senha, conta["senha_hash"] if conta else None)
    if not confere:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, MSG_LOGIN_INVALIDO)  # RN04
    if hash_novo is not None:  # senha antiga (argon2): passa a ser guardada em bcrypt
        with conexao.cursor() as cur:
            cur.execute("UPDATE conta SET senha_hash = %s WHERE id = %s", (hash_novo, conta["id"]))
    if not conta["ativa"]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, MSG_CONTA_DESATIVADA)  # RN66
    token, expira_em = criar_token(conta["id"], datetime.now(UTC))
    return RespostaEntrar(access_token=token, expira_em=expira_em, conta=ContaResumo(**conta))


@router.get("/eu", response_model=ContaResumo)
def eu(conta: ContaAtual) -> ContaResumo:
    """Conta da sessão atual. Serve para o frontend confirmar que a sessão continua válida."""
    return ContaResumo(**conta)


@router.post("/sair", status_code=status.HTTP_204_NO_CONTENT)
def sair(conta: ContaAtual, conexao: Annotated[Conexao, Depends(get_conexao)], request: Request) -> None:
    """HU01 "Sair": invalida no servidor todos os tokens já emitidos para a conta.

    Sem isso, uma cópia do token continuaria valendo até vencer. O frontend também apaga o token
    guardado e volta para a tela de entrar.
    """
    with conexao.cursor() as cur:
        encerrar_sessoes(cur, conta["id"])
    request.state.token_renovado = None  # a resposta do "Sair" não leva token novo

