"""HU18 — Gerenciar contas (só o perfil Administrador): RN02, RN63, RN64, RN66, RN67, RN74.

As validações e a gravação também servem ao "Criar conta" do visitante (RN77, em auth.py)."""

import re
from datetime import datetime
from typing import Annotated
from uuid import UUID

import psycopg2
from fastapi import APIRouter, Depends, HTTPException, status
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel, Field

from app.db import get_conexao
from app.seguranca import (
    MSG_CONTA_NAO_ENCONTRADA,
    PERFIL_ADMIN,
    PERFIL_CONTATO,
    PERFIL_DONO,
    MSG_SENHA_LONGA,
    encerrar_sessoes,
    exigir_admin,
    gerar_hash_senha,
    senha_cabe_no_bcrypt,
)

router = APIRouter(prefix="/contas", tags=["contas"], dependencies=[Depends(exigir_admin)])

# Mensagens da espec
MSG_EMAIL_USADO = "Já existe uma conta com este e-mail"  # RN02
MSG_USERNAME_USADO = "Já existe uma conta com este nome de usuário"  # RN74
MSG_USERNAME_INVALIDO = (  # RN74
    "O nome de usuário deve ter de 3 a 30 caracteres: letras sem acento, números, ponto, hífen ou sublinhado"
)
MSG_SENHA_CURTA = "A senha deve ter pelo menos 8 caracteres"  # RN02
MSG_ULTIMO_ADMIN = "É preciso manter pelo menos um administrador ativo"  # RN67
MSG_SENHAS_DIFERENTES = "As senhas não conferem"  # RN77 (criar conta)
# LACUNA (RN02): a espec exige "e-mail válido" para a conta, mas só define o texto do erro para
# o e-mail do contato (RN12, HU06). Usa-se o mesmo texto.
MSG_EMAIL_INVALIDO = "E-mail inválido"
# LACUNA (RN63): a espec não define mensagem para perfil fora da lista; a tela só oferece os dois.
MSG_PERFIL_INVALIDO = "Escolha o perfil: Administrador ou Dono"

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")  # mesmo formato do CHECK em schema.sql
USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,30}$")  # RN74 (mesmo CHECK do schema.sql)
SENHA_MINIMA = 8  # RN02
PERFIS = (PERFIL_ADMIN, PERFIL_DONO, PERFIL_CONTATO)  # RN63 + Contato (quem pegou emprestado)

# Os limites de tamanho abaixo só barram abuso; as regras da espec são conferidas no código,
# para devolver as mensagens exatas.
Texto = Annotated[str, Field(max_length=254)]
Senha = Annotated[str, Field(max_length=128)]


class NovaConta(BaseModel):
    email: Texto
    username: Texto
    senha: Senha
    perfil: Texto


class AlteracaoConta(BaseModel):
    """Campos opcionais: só o que vier é alterado."""

    perfil: Texto | None = None
    ativa: bool | None = None
    senha: Senha | None = None  # redefinir a senha (RN64)


class Conta(BaseModel):
    id: UUID
    email: str
    username: str
    perfil: str
    ativa: bool
    criado_em: datetime


def _erro(codigo: int, mensagem: str) -> HTTPException:
    return HTTPException(codigo, mensagem)


def _validar_senha(senha: str) -> None:
    if len(senha) < SENHA_MINIMA:
        raise _erro(status.HTTP_422_UNPROCESSABLE_CONTENT, MSG_SENHA_CURTA)
    if not senha_cabe_no_bcrypt(senha):
        raise _erro(status.HTTP_422_UNPROCESSABLE_CONTENT, MSG_SENHA_LONGA)


def _validar_perfil(perfil: str) -> None:
    if perfil not in PERFIS:
        raise _erro(status.HTTP_422_UNPROCESSABLE_CONTENT, MSG_PERFIL_INVALIDO)


def erros_dos_dados_da_conta(email: str, username: str, senha: str) -> list[str]:
    """Todas as falhas de e-mail (RN02), nome de usuário (RN74) e senha (RN02), na ordem do formulário."""
    erros = []
    if not EMAIL_RE.match(email):
        erros.append(MSG_EMAIL_INVALIDO)
    if not USERNAME_RE.match(username):
        erros.append(MSG_USERNAME_INVALIDO)
    if len(senha) < SENHA_MINIMA:
        erros.append(MSG_SENHA_CURTA)
    elif not senha_cabe_no_bcrypt(senha):
        erros.append(MSG_SENHA_LONGA)
    return erros


def gravar_conta(conexao: Conexao, email: str, username: str, senha: str, perfil: str) -> dict:
    """Grava a conta já validada (ativa, RN66). E-mail ou usuário repetido vira 409 com a mensagem da espec."""
    try:
        with conexao.cursor() as cur:
            cur.execute(
                "INSERT INTO conta (email, username, senha_hash, perfil) VALUES (%s, %s, %s, %s)"
                " RETURNING id, email, username, perfil, ativa, criado_em",
                (email, username, gerar_hash_senha(senha), perfil),
            )
            return cur.fetchone()
    except psycopg2.errors.UniqueViolation as erro:
        # O índice único do banco é a garantia final, inclusive com dois cadastros ao mesmo tempo.
        if erro.diag.constraint_name == "conta_username_unico":
            raise _erro(status.HTTP_409_CONFLICT, MSG_USERNAME_USADO) from None
        raise _erro(status.HTTP_409_CONFLICT, MSG_EMAIL_USADO) from None


@router.get("", response_model=list[Conta])
def listar(conexao: Annotated[Conexao, Depends(get_conexao)]) -> list[dict]:
    with conexao.cursor() as cur:
        cur.execute("SELECT id, email, username, perfil, ativa, criado_em FROM conta ORDER BY lower(username)")
        return cur.fetchall()


@router.get("/{conta_id}", response_model=Conta)
def detalhar(conta_id: UUID, conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict:
    with conexao.cursor() as cur:
        cur.execute("SELECT id, email, username, perfil, ativa, criado_em FROM conta WHERE id = %s", (conta_id,))
        conta = cur.fetchone()
    if conta is None:
        raise _erro(status.HTTP_404_NOT_FOUND, MSG_CONTA_NAO_ENCONTRADA)
    return conta


@router.post("", response_model=Conta, status_code=status.HTTP_201_CREATED)
def cadastrar(dados: NovaConta, conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict:
    """RN02, RN63, RN64, RN74. A conta começa ativa (RN66)."""
    email = dados.email.strip()
    username = dados.username.strip()
    if not EMAIL_RE.match(email):
        raise _erro(status.HTTP_422_UNPROCESSABLE_CONTENT, MSG_EMAIL_INVALIDO)
    if not USERNAME_RE.match(username):
        raise _erro(status.HTTP_422_UNPROCESSABLE_CONTENT, MSG_USERNAME_INVALIDO)
    _validar_senha(dados.senha)
    _validar_perfil(dados.perfil)
    return gravar_conta(conexao, email, username, dados.senha, dados.perfil)


@router.patch("/{conta_id}", response_model=Conta)
def alterar(conta_id: UUID, dados: AlteracaoConta, conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict:
    """Altera perfil (RN63), ativa/desativa (RN66) ou redefine a senha (RN64), respeitando a RN67."""
    if dados.perfil is not None:
        _validar_perfil(dados.perfil)
    if dados.senha is not None:
        _validar_senha(dados.senha)

    with conexao.cursor() as cur:
        # RN67: trava as contas de administrador ativas para que duas alterações simultâneas
        # não deixem o sistema sem nenhum administrador.
        cur.execute("SELECT id FROM conta WHERE perfil = %s AND ativa ORDER BY id FOR UPDATE", (PERFIL_ADMIN,))
        admins_ativos = {linha["id"] for linha in cur.fetchall()}
        cur.execute("SELECT perfil, ativa FROM conta WHERE id = %s FOR UPDATE", (conta_id,))
        atual = cur.fetchone()
        if atual is None:
            raise _erro(status.HTTP_404_NOT_FOUND, MSG_CONTA_NAO_ENCONTRADA)

        perfil = dados.perfil if dados.perfil is not None else atual["perfil"]
        ativa = dados.ativa if dados.ativa is not None else atual["ativa"]
        deixa_de_ser_admin_ativo = conta_id in admins_ativos and not (perfil == PERFIL_ADMIN and ativa)
        if deixa_de_ser_admin_ativo and len(admins_ativos) == 1:
            raise _erro(status.HTTP_409_CONFLICT, MSG_ULTIMO_ADMIN)

        senha_hash = gerar_hash_senha(dados.senha) if dados.senha is not None else None
        cur.execute(
            "UPDATE conta SET perfil = %s, ativa = %s, senha_hash = COALESCE(%s, senha_hash) WHERE id = %s"
            " RETURNING id, email, username, perfil, ativa, criado_em",
            (perfil, ativa, senha_hash, conta_id),
        )
        alterada = cur.fetchone()
        if senha_hash is not None:
            # Senha redefinida: quem estava conectado com a senha antiga precisa entrar de novo.
            encerrar_sessoes(cur, conta_id)
        return alterada
