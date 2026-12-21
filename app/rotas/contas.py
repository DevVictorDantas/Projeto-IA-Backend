"""HU18 — Gerenciar contas (só o administrador da plataforma): RN02, RN63, RN64, RN66, RN67, RN74.

A conta nasce com uma comunidade e um papel iniciais (participação já Aprovada), no lugar do
antigo perfil. O PATCH ativa/desativa a conta, redefine a senha e dá ou tira
administrador_plataforma, sem deixar a plataforma sem nenhum administrador ativo (RN67, no nível
da plataforma). O administrador da comunidade nunca mexe na conta (só na participação).

As validações de e-mail, nome de usuário e senha também servem ao "Criar conta" do visitante
(RN77, em auth.py); a gravação fica em servicos.gravar_conta / gravar_participacao.
"""

import re
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel, ConfigDict, Field

from app.db import get_conexao
from app.seguranca import (
    MSG_CONTA_NAO_ENCONTRADA,
    MSG_SENHA_LONGA,
    PAPEL_ADMIN,
    PAPEL_MEMBRO,
    encerrar_sessoes,
    exigir_plataforma,
    gerar_hash_senha,
    senha_cabe_no_bcrypt,
)
from app.servicos import gravar_conta, gravar_participacao

router = APIRouter(prefix="/contas", tags=["contas"], dependencies=[Depends(exigir_plataforma)])

# Mensagens da espec
MSG_USERNAME_INVALIDO = (  # RN74
    "O nome de usuário deve ter de 3 a 30 caracteres: letras sem acento, números, ponto, hífen ou sublinhado"
)
MSG_SENHA_CURTA = "A senha deve ter pelo menos 8 caracteres"  # RN02
MSG_ULTIMO_ADMIN_PLATAFORMA = "É preciso manter pelo menos um administrador da plataforma ativo"  # RN67
MSG_SENHAS_DIFERENTES = "As senhas não conferem"  # RN77 (criar conta)
# LACUNA (RN02): a espec exige "e-mail válido" para a conta, mas só define o texto do erro para
# o e-mail do contato (RN12, HU06). Usa-se o mesmo texto.
MSG_EMAIL_INVALIDO = "E-mail inválido"
# LACUNA (RN63): a espec não define mensagem para papel fora da lista; a tela só oferece os dois.
MSG_PAPEL_INVALIDO = "Escolha o papel: Administrador ou Membro"

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")  # mesmo formato do CHECK em schema.sql
USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,30}$")  # RN74 (mesmo CHECK do schema.sql)
SENHA_MINIMA = 8  # RN02
PAPEIS = (PAPEL_ADMIN, PAPEL_MEMBRO)

# Os limites de tamanho abaixo só barram abuso; as regras da espec são conferidas no código,
# para devolver as mensagens exatas.
Texto = Annotated[str, Field(max_length=254)]
Senha = Annotated[str, Field(max_length=128)]


class NovaConta(BaseModel):
    model_config = ConfigDict(extra="forbid")  # o antigo `perfil` vira 422 "Dados inválidos"

    email: Texto
    username: Texto
    senha: Senha
    # Texto (não UUID) para que vazio ou inválido vire "Escolha a comunidade".
    comunidade_id: Annotated[str, Field(max_length=64)]
    papel: Texto


class AlteracaoConta(BaseModel):
    """Campos opcionais: só o que vier é alterado."""

    model_config = ConfigDict(extra="forbid")

    ativa: bool | None = None
    senha: Senha | None = None  # redefinir a senha (RN64)
    administrador_plataforma: bool | None = None


class Conta(BaseModel):
    id: UUID
    email: str
    username: str
    ativa: bool
    administrador_plataforma: bool
    criado_em: datetime



def _erro(codigo: int, mensagem: str) -> HTTPException:
    return HTTPException(codigo, mensagem)


def _validar_senha(senha: str) -> None:
    if len(senha) < SENHA_MINIMA:
        raise _erro(status.HTTP_422_UNPROCESSABLE_CONTENT, MSG_SENHA_CURTA)
    if not senha_cabe_no_bcrypt(senha):
        raise _erro(status.HTTP_422_UNPROCESSABLE_CONTENT, MSG_SENHA_LONGA)


def erros_dos_dados_da_conta(email: str, username: str, senha: str, depois_do_usuario: list[str] | None = None) -> list[str]:
    """Todas as falhas de e-mail (RN02), nome de usuário (RN74) e senha (RN02), na ordem do formulário.

    depois_do_usuario: erros de campos que, no formulário, ficam entre o nome de usuário e a senha
    (no criar conta do visitante: nome completo, apelido e CPF, RN141, RN143)."""
    erros = []
    if not EMAIL_RE.match(email):
        erros.append(MSG_EMAIL_INVALIDO)
    if not USERNAME_RE.match(username):
        erros.append(MSG_USERNAME_INVALIDO)
    erros += depois_do_usuario or []
    if len(senha) < SENHA_MINIMA:
        erros.append(MSG_SENHA_CURTA)
    elif not senha_cabe_no_bcrypt(senha):
        erros.append(MSG_SENHA_LONGA)
    return erros


@router.get("", response_model=list[Conta])
def listar(conexao: Annotated[Conexao, Depends(get_conexao)]) -> list[dict]:
    with conexao.cursor() as cur:
        cur.execute("SELECT id, email, username, ativa, administrador_plataforma, criado_em FROM conta ORDER BY lower(username)")
        return cur.fetchall()


@router.get("/{conta_id}", response_model=Conta)
def detalhar(conta_id: UUID, conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict:
    with conexao.cursor() as cur:
        cur.execute(
            "SELECT id, email, username, ativa, administrador_plataforma, criado_em FROM conta WHERE id = %s", (conta_id,)
        )
        conta = cur.fetchone()
    if conta is None:
        raise _erro(status.HTTP_404_NOT_FOUND, MSG_CONTA_NAO_ENCONTRADA)
    return conta


@router.post("", response_model=Conta, status_code=status.HTTP_201_CREATED)
def cadastrar(dados: NovaConta, conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict:
    """RN02, RN63, RN64, RN74. A conta começa ativa (RN66), com participação Aprovada na comunidade
    escolhida (ativa), no papel escolhido."""
    # auth.py importa este módulo: a importação de lá fica aqui, na hora do uso.
    from app.rotas.auth import MSG_ESCOLHA_COMUNIDADE, comunidade_escolhida

    email = dados.email.strip()
    username = dados.username.strip()
    erros = erros_dos_dados_da_conta(email, username, dados.senha)
    if erros:
        raise _erro(status.HTTP_422_UNPROCESSABLE_CONTENT, erros[0])
    comunidade = comunidade_escolhida(conexao, dados.comunidade_id)
    if comunidade is None:
        raise _erro(status.HTTP_422_UNPROCESSABLE_CONTENT, MSG_ESCOLHA_COMUNIDADE)
    if dados.papel not in PAPEIS:
        raise _erro(status.HTTP_422_UNPROCESSABLE_CONTENT, MSG_PAPEL_INVALIDO)
    conta = gravar_conta(conexao, email, username, dados.senha)
    gravar_participacao(conexao, conta["id"], comunidade["id"], dados.papel, "Aprovada")
    return conta


@router.patch("/{conta_id}", response_model=Conta)
def alterar(conta_id: UUID, dados: AlteracaoConta, conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict:
    """Ativa/desativa (RN66), redefine a senha (RN64) e dá ou tira administrador_plataforma, sem
    desativar nem rebaixar o último administrador da plataforma ativo (RN67)."""
    if dados.senha is not None:
        _validar_senha(dados.senha)

    with conexao.cursor() as cur:
        # RN67: trava as contas de administrador da plataforma ativas para que duas alterações
        # simultâneas não deixem a plataforma sem nenhum administrador.
        cur.execute("SELECT id FROM conta WHERE administrador_plataforma AND ativa ORDER BY id FOR UPDATE")
        admins_ativos = {linha["id"] for linha in cur.fetchall()}
        cur.execute("SELECT administrador_plataforma, ativa FROM conta WHERE id = %s FOR UPDATE", (conta_id,))
        atual = cur.fetchone()
        if atual is None:
            raise _erro(status.HTTP_404_NOT_FOUND, MSG_CONTA_NAO_ENCONTRADA)

        plataforma = (
            dados.administrador_plataforma
            if dados.administrador_plataforma is not None
            else atual["administrador_plataforma"]
        )
        ativa = dados.ativa if dados.ativa is not None else atual["ativa"]
        deixa_de_ser_admin_ativo = conta_id in admins_ativos and not (plataforma and ativa)
        if deixa_de_ser_admin_ativo and len(admins_ativos) == 1:
            raise _erro(status.HTTP_409_CONFLICT, MSG_ULTIMO_ADMIN_PLATAFORMA)

        senha_hash = gerar_hash_senha(dados.senha) if dados.senha is not None else None
        cur.execute(
            "UPDATE conta SET administrador_plataforma = %s, ativa = %s, senha_hash = COALESCE(%s, senha_hash)"
            " WHERE id = %s RETURNING id, email, username, ativa, administrador_plataforma, criado_em",
            (plataforma, ativa, senha_hash, conta_id),
        )
        alterada = cur.fetchone()
        if senha_hash is not None:
            # Senha redefinida: quem estava conectado com a senha antiga precisa entrar de novo.
            encerrar_sessoes(cur, conta_id)
        return alterada
