"""Entrada no sistema (HU01): criar conta (RN77), login com e-mail ou nome de usuário e token de 60 minutos."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel, ConfigDict, Field

from app.db import get_conexao
from app.rotas.contas import (
    MSG_EMAIL_USADO,
    MSG_SENHAS_DIFERENTES,
    MSG_USERNAME_USADO,
    erros_dos_dados_da_conta,
    gravar_conta,
)
from app.seguranca import (
    MSG_CONTA_DESATIVADA,
    MSG_LOGIN_INVALIDO,
    PERFIL_DONO,
    ContaAtual,
    encerrar_sessoes,
    buscar_conta_para_login,
    criar_token,
    senha_confere_e_atualiza,
)
from app.servicos import recusar_se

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


class PedidoCriarConta(BaseModel):
    """RN77: o visitante escolhe e-mail, nome de usuário e senha; o perfil é sempre Dono (não vem no pedido)."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=254)
    username: str = Field(max_length=254)
    senha: str = Field(max_length=128)
    confirmacao_senha: str = Field(max_length=128)


@router.post("/criar-conta", response_model=ContaResumo, status_code=status.HTTP_201_CREATED)
def criar_conta(pedido: PedidoCriarConta, conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict:
    """HU01 "Criar conta" (RN02, RN74, RN77). Não entra no sistema: a pessoa volta para a tela de entrar."""
    email = pedido.email.strip()
    username = pedido.username.strip()
    erros = erros_dos_dados_da_conta(email, username, pedido.senha)
    if pedido.senha != pedido.confirmacao_senha:
        erros.append(MSG_SENHAS_DIFERENTES)
    recusar_se(erros)
    with conexao.cursor() as cur:
        # Confere os dois antes de gravar para mostrar os dois erros juntos; o índice único segue como garantia final.
        cur.execute(
            "SELECT bool_or(lower(email) = lower(%s)) AS email_usado, bool_or(lower(username) = lower(%s)) AS username_usado"
            " FROM conta WHERE lower(email) = lower(%s) OR lower(username) = lower(%s)",
            (email, username, email, username),
        )
        usados = cur.fetchone()
    recusar_se(
        [m for usado, m in ((usados["email_usado"], MSG_EMAIL_USADO), (usados["username_usado"], MSG_USERNAME_USADO)) if usado],
        status.HTTP_409_CONFLICT,
    )
    return gravar_conta(conexao, email, username, pedido.senha, PERFIL_DONO)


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

