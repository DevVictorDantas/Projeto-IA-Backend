"""Comunidades da plataforma (HU27): listar, criar, renomear, ativar/desativar e indicar
administradores. Só o administrador da plataforma (exigir_plataforma; os outros: 403).

comunidade, participacao e conta ficam fora do RLS (tabelas de plataforma): as consultas aqui
filtram no código. A busca pública (GET /comunidades/busca) fica em participacoes.py; este router
não tem GET /comunidades/{id}, para não disputar esse caminho.
"""

from typing import Annotated
from uuid import UUID

import psycopg2
from fastapi import APIRouter, Depends, HTTPException, status
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel, ConfigDict, Field

from app.db import get_conexao
from app.rotas.participacoes import SQL_ITEM, Item
from app.seguranca import (
    MSG_CONTA_NAO_ENCONTRADA,
    PAPEL_ADMIN,
    ContaAtual,
    buscar_conta_para_login,
    exigir_plataforma,
)
from app.servicos import ErroRegra, consulta

router = APIRouter(prefix="/comunidades", tags=["comunidades"], dependencies=[Depends(exigir_plataforma)])

MSG_NOME_VAZIO = "Informe o nome da comunidade"  # HU27
MSG_NOME_USADO = "Já existe uma comunidade com este nome"  # HU27 (sem diferenciar maiúsculas)
# LACUNA: a espec não define mensagem para comunidade inexistente.
MSG_COMUNIDADE_NAO_ENCONTRADA = "Comunidade não encontrada"
MSG_PESSOAL_SEM_RENOMEAR = "O uso pessoal não pode ser renomeado"
# LACUNA: a espec não define; o uso pessoal tem uma só conta, a dona.
MSG_PESSOAL_SEM_ADMIN = "O uso pessoal não aceita outros administradores"

# Limite só contra abuso; o vazio é conferido na rota, com a mensagem exata.
Nome = Annotated[str, Field(max_length=100)]


class Comunidade(BaseModel):
    id: UUID
    nome: str
    ativa: bool
    pessoal: bool  # uso pessoal de uma conta (nome "Uso pessoal de <usuário>")


class ComunidadeNaLista(Comunidade):
    membros: int  # participações Aprovadas e Suspensas (os da tela Membros)
    pendentes: int  # cadastros aguardando aprovação


class NovaComunidade(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nome: Nome


class AlteracaoComunidade(BaseModel):
    """Campos opcionais: só o que vier é alterado."""

    model_config = ConfigDict(extra="forbid")

    nome: Nome | None = None
    ativa: bool | None = None


class Indicacao(BaseModel):
    model_config = ConfigDict(extra="forbid")

    login: Annotated[str, Field(max_length=254)]  # e-mail ou nome de usuário


def _nome_valido(nome: str) -> str:
    nome = nome.strip()
    if not nome:
        raise ErroRegra(MSG_NOME_VAZIO)
    return nome


def _recusar_nome_usado(cur, nome: str, comunidade_id: UUID | None = None) -> None:
    """Nome repetido (sem diferenciar maiúsculas) em outra comunidade: 409. O índice único
    comunidade_nome_unico é a garantia final (ver _gravar)."""
    cur.execute(
        "SELECT 1 FROM comunidade WHERE lower(nome) = lower(%s) AND id IS DISTINCT FROM %s",
        (nome, comunidade_id),
    )
    if cur.fetchone() is not None:
        raise ErroRegra(MSG_NOME_USADO, status.HTTP_409_CONFLICT)


def _gravar(cur, comando: str, parametros: tuple) -> dict | None:
    """Executa o INSERT/UPDATE da comunidade; dois pedidos ao mesmo tempo com o mesmo nome
    esbarram no índice único e viram o mesmo 409."""
    try:
        cur.execute(comando, parametros)
    except psycopg2.errors.UniqueViolation:
        raise ErroRegra(MSG_NOME_USADO, status.HTTP_409_CONFLICT) from None
    return cur.fetchone()


@router.get("", response_model=list[ComunidadeNaLista])
def listar(conexao: Annotated[Conexao, Depends(get_conexao)]) -> list[dict]:
    """Todas as comunidades (ativas e desativadas), por nome, com o número de membros e de pendentes."""
    with conexao.cursor() as cur:
        cur.execute(
            "SELECT c.id, c.nome, c.ativa, c.pessoal,"
            " count(p.id) FILTER (WHERE p.situacao <> 'Pendente') AS membros,"
            " count(p.id) FILTER (WHERE p.situacao = 'Pendente') AS pendentes"
            " FROM comunidade c LEFT JOIN participacao p ON p.comunidade_id = c.id"
            " GROUP BY c.id ORDER BY lower(c.nome), c.nome"
        )
        return cur.fetchall()


@router.post("", response_model=Comunidade, status_code=status.HTTP_201_CREATED)
def criar(dados: NovaComunidade, conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict:
    """Cria a comunidade ativa, já com as permissões padrão dos papéis (criar_permissoes_padrao)."""
    nome = _nome_valido(dados.nome)
    with conexao.cursor() as cur:
        _recusar_nome_usado(cur, nome)
        criada = _gravar(cur, "INSERT INTO comunidade (nome) VALUES (%s) RETURNING id, nome, ativa, pessoal", (nome,))
        cur.execute("SELECT criar_permissoes_padrao(%s)", (criada["id"],))
    return criada


@router.patch("/{comunidade_id}", response_model=Comunidade)
def alterar(comunidade_id: UUID, dados: AlteracaoComunidade, conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict:
    """Renomear e ativar/desativar. Desativada, a comunidade some da busca e da sessão, e os
    pedidos com o X-Comunidade dela recebem 403 (comunidade_atual só aceita comunidade ativa)."""
    nome = _nome_valido(dados.nome) if dados.nome is not None else None
    with conexao.cursor() as cur:
        if nome is not None:
            cur.execute("SELECT 1 FROM comunidade WHERE id = %s AND pessoal", (comunidade_id,))
            if cur.fetchone() is not None:
                raise ErroRegra(MSG_PESSOAL_SEM_RENOMEAR)
            _recusar_nome_usado(cur, nome, comunidade_id)
        alterada = _gravar(
            cur,
            "UPDATE comunidade SET nome = COALESCE(%s, nome), ativa = COALESCE(%s, ativa) WHERE id = %s"
            " RETURNING id, nome, ativa, pessoal",
            (nome, dados.ativa, comunidade_id),
        )
    if alterada is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, MSG_COMUNIDADE_NAO_ENCONTRADA)
    return alterada


@router.post("/{comunidade_id}/administradores", response_model=Item)
def indicar_administrador(
    comunidade_id: UUID,
    dados: Indicacao,
    conta: ContaAtual,
    conexao: Annotated[Conexao, Depends(get_conexao)],
) -> dict:
    """Indicar administrador (e-mail ou nome de usuário, sem diferenciar maiúsculas, como no login):
    conta sem participação na comunidade ganha participação Aprovada como Administrador; com
    participação (Pendente, Aprovada ou Suspensa), ela passa a Aprovada como Administrador.
    Não mexe nas outras comunidades da conta."""
    with conexao.cursor() as cur:
        cur.execute("SELECT pessoal FROM comunidade WHERE id = %s", (comunidade_id,))
        existente = cur.fetchone()
        if existente is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, MSG_COMUNIDADE_NAO_ENCONTRADA)
        if existente["pessoal"]:
            raise ErroRegra(MSG_PESSOAL_SEM_ADMIN)
        indicada = buscar_conta_para_login(conexao, dados.login.strip())
        if indicada is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, MSG_CONTA_NAO_ENCONTRADA)
        cur.execute(
            "INSERT INTO participacao (conta_id, comunidade_id, papel, situacao, decidido_em, decidido_por)"
            " VALUES (%s, %s, %s, 'Aprovada', now(), %s)"
            " ON CONFLICT (conta_id, comunidade_id) DO UPDATE SET papel = EXCLUDED.papel, situacao = 'Aprovada',"
            " decidido_em = now(), decidido_por = EXCLUDED.decidido_por"
            " RETURNING id",
            (indicada["id"], comunidade_id, PAPEL_ADMIN, conta["id"]),
        )
        participacao_id = cur.fetchone()["id"]
        cur.execute(consulta(SQL_ITEM, "p.id = %s AND p.comunidade_id = %s"), (participacao_id, comunidade_id))
        return cur.fetchone()
