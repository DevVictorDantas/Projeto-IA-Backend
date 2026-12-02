"""Entrada no sistema (HU01): criar conta escolhendo a comunidade (RN77), login com e-mail ou nome
de usuário, token de 60 minutos e a conta da sessão com as comunidades (RN97, RN102)."""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel, ConfigDict, Field

from app.db import get_conexao
from app.rotas.contas import MSG_SENHAS_DIFERENTES, erros_dos_dados_da_conta
from app.seguranca import (
    MSG_CONTA_DESATIVADA,
    MSG_LOGIN_INVALIDO,
    PAPEL_ADMIN,
    PAPEL_MEMBRO,
    ContaAtual,
    buscar_conta_para_login,
    criar_token,
    encerrar_sessoes,
    modulos_do_papel,
    senha_confere_e_atualiza,
)
from app.servicos import (
    MSG_EMAIL_USADO,
    MSG_USERNAME_USADO,
    gravar_conta,
    gravar_participacao,
    recusar_se,
)

router = APIRouter(prefix="/auth", tags=["autenticação"])

MSG_AGUARDANDO_APROVACAO = "Seu cadastro ainda está aguardando aprovação"  # RN77, RN100
MSG_ESCOLHA_COMUNIDADE = "Escolha a comunidade"  # RN77, RN103


# ---------- comunidade escolhida (criar conta e pedir participação) ----------


def comunidade_escolhida(conexao: Conexao, texto: str | None) -> dict | None:
    """Comunidade ativa com o id informado, ou None (vazio, texto que não é uuid, inexistente ou
    desativada: todos viram "Escolha a comunidade", sem revelar qual foi o caso)."""
    try:
        comunidade_id = UUID((texto or "").strip())
    except ValueError:
        return None
    with conexao.cursor() as cur:
        cur.execute("SELECT id, nome FROM comunidade WHERE id = %s AND ativa", (comunidade_id,))
        return cur.fetchone()


# ---------- conta da sessão ----------


class ComunidadeResumo(BaseModel):
    id: UUID
    nome: str


class ComunidadeDaSessao(ComunidadeResumo):
    papel: Literal["Administrador", "Membro"]
    # Módulos que o papel pode consultar nesta comunidade (o frontend monta o menu com eles).
    modulos: list[str]


class ContaDaSessao(BaseModel):
    id: UUID
    email: str
    username: str
    administrador_plataforma: bool
    comunidades: list[ComunidadeDaSessao]
    pendentes: list[ComunidadeResumo]


def resumo_da_sessao(conexao: Conexao, conta: dict) -> dict:
    """Conta da sessão (contrato): comunidades em que trabalha e pedidos pendentes, por nome.

    comunidades = participações Aprovadas em comunidades ativas; para a plataforma, todas as
    comunidades ativas, sempre com papel Administrador (RN98, RN105). pendentes = participações
    Pendentes em comunidades ativas. Nunca traz nada das outras contas.
    """
    plataforma = bool(conta["administrador_plataforma"])
    with conexao.cursor() as cur:
        if plataforma:
            cur.execute("SELECT id, nome, %s AS papel FROM comunidade WHERE ativa ORDER BY lower(nome), nome", (PAPEL_ADMIN,))
        else:
            cur.execute(
                "SELECT c.id, c.nome, p.papel::text AS papel FROM participacao p JOIN comunidade c ON c.id = p.comunidade_id"
                " WHERE p.conta_id = %s AND p.situacao = 'Aprovada' AND c.ativa ORDER BY lower(c.nome), c.nome",
                (conta["id"],),
            )
        aprovadas = cur.fetchall()
        cur.execute(
            "SELECT c.id, c.nome FROM participacao p JOIN comunidade c ON c.id = p.comunidade_id"
            " WHERE p.conta_id = %s AND p.situacao = 'Pendente' AND c.ativa ORDER BY lower(c.nome), c.nome",
            (conta["id"],),
        )
        pendentes = cur.fetchall()
    comunidades = [
        {"id": c["id"], "nome": c["nome"], "papel": c["papel"], "modulos": modulos_do_papel(conexao, c["id"], c["papel"])}
        for c in aprovadas
    ]
    return {
        "id": conta["id"],
        "email": conta["email"],
        "username": conta["username"],
        "administrador_plataforma": plataforma,
        "comunidades": comunidades,
        "pendentes": [{"id": c["id"], "nome": c["nome"]} for c in pendentes],
    }


# ---------- entrar ----------


class PedidoEntrar(BaseModel):
    login: str = Field(min_length=1, max_length=254, description="E-mail ou nome de usuário (RN75)")
    senha: str = Field(min_length=1, max_length=128)


class RespostaEntrar(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expira_em: datetime  # RN76: o frontend volta para a tela de entrar nesse momento
    conta: ContaDaSessao


@router.post("/entrar", response_model=RespostaEntrar)
def entrar(pedido: PedidoEntrar, conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict:
    """HU01 "Entrar" (RN04, RN66, RN75, RN77, RN102, RN103)."""
    conta = buscar_conta_para_login(conexao, pedido.login.strip())
    confere, hash_novo = senha_confere_e_atualiza(pedido.senha, conta["senha_hash"] if conta else None)
    if not confere:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, MSG_LOGIN_INVALIDO)  # RN04
    if hash_novo is not None:  # senha antiga (argon2): passa a ser guardada em bcrypt
        with conexao.cursor() as cur:
            cur.execute("UPDATE conta SET senha_hash = %s WHERE id = %s", (hash_novo, conta["id"]))
    if not conta["ativa"]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, MSG_CONTA_DESATIVADA)  # RN66 (403, como antes das comunidades)
    with conexao.cursor() as cur:
        cur.execute("SELECT administrador_plataforma FROM conta WHERE id = %s", (conta["id"],))
        conta = {**conta, **cur.fetchone()}
    sessao = resumo_da_sessao(conexao, conta)
    if not sessao["comunidades"] and sessao["pendentes"] and not sessao["administrador_plataforma"]:
        # Só com cadastros pendentes: não entra. Sem nenhuma participação ativa nem pendente, entra
        # só na tela "Participar de uma comunidade" (comunidades: [], RN103).
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, MSG_AGUARDANDO_APROVACAO)
    token, expira_em = criar_token(conta["id"], datetime.now(UTC))
    return {"access_token": token, "expira_em": expira_em, "conta": sessao}


@router.get("/eu", response_model=ContaDaSessao)
def eu(conta: ContaAtual, conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict:
    """Conta da sessão atual. Serve para o frontend confirmar que a sessão continua válida e
    atualizar as comunidades (participação aprovada, suspensa, comunidade desativada)."""
    return resumo_da_sessao(conexao, conta)


# ---------- criar conta (RN77) ----------


class PedidoCriarConta(BaseModel):
    """RN77: e-mail, nome de usuário, senha, confirmação e comunidade. Os campos antigos (tipo,
    codigo_convite, perfil) não existem: enviá-los dá 422 "Dados inválidos" (extra="forbid")."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=254)
    username: str = Field(max_length=254)
    senha: str = Field(max_length=128)
    confirmacao_senha: str = Field(max_length=128)
    # Texto (não UUID) para que vazio ou inválido vire "Escolha a comunidade", junto dos outros erros.
    comunidade_id: str | None = Field(default=None, max_length=64)


class ContaCriada(BaseModel):
    id: UUID
    email: str
    username: str
    comunidade: ComunidadeResumo


@router.post("/criar-conta", response_model=ContaCriada, status_code=status.HTTP_201_CREATED)
def criar_conta(pedido: PedidoCriarConta, conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict:
    """HU01 "Criar conta" (RN02, RN74, RN77). A conta nasce ativa, com participação Pendente e papel
    Membro na comunidade escolhida. Não entra no sistema: espera a aprovação (RN100)."""
    email = pedido.email.strip()
    username = pedido.username.strip()
    erros = erros_dos_dados_da_conta(email, username, pedido.senha)
    if pedido.senha != pedido.confirmacao_senha:
        erros.append(MSG_SENHAS_DIFERENTES)
    comunidade = comunidade_escolhida(conexao, pedido.comunidade_id)
    if comunidade is None:
        erros.append(MSG_ESCOLHA_COMUNIDADE)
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
    conta = gravar_conta(conexao, email, username, pedido.senha)
    gravar_participacao(conexao, conta["id"], comunidade["id"], PAPEL_MEMBRO, "Pendente")  # mesma transação
    return {**conta, "comunidade": comunidade}


# ---------- sair ----------


@router.post("/sair", status_code=status.HTTP_204_NO_CONTENT)
def sair(conta: ContaAtual, conexao: Annotated[Conexao, Depends(get_conexao)], request: Request) -> None:
    """HU01 "Sair": invalida no servidor todos os tokens já emitidos para a conta.

    Sem isso, uma cópia do token continuaria valendo até vencer. O frontend também apaga o token
    guardado e volta para a tela de entrar.
    """
    with conexao.cursor() as cur:
        encerrar_sessoes(cur, conta["id"])
    request.state.token_renovado = None  # a resposta do "Sair" não leva token novo
