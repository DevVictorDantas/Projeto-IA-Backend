"""Tela de permissões por papel e comunidade — FORA DA ESPEC no código (a espec descreve a regra em
RN68–RN70).

Administrador da comunidade do X-Comunidade, ou da plataforma (exigir_admin_comunidade). Para cada
papel (Administrador, Membro) e módulo, cinco marcas: cadastrar, consultar, editar, excluir e
exclusivo_dono (marcado = também vê e opera nos dados das outras contas da comunidade). As marcas
são da comunidade do pedido (tabela permissao_papel, sob RLS: a variável já vem definida por
comunidade_atual, e toda consulta filtra também por comunidade_id). As mudanças só valem quando o
papel é salvo inteiro (botão "Salvar perfil"): o PUT recebe todos os módulos e grava tudo numa
única transação. Gerenciar participações e permissões continua sempre com o administrador, sem
depender dessas marcas.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel, ConfigDict

from app.db import get_conexao
from app.seguranca import PAPEL_ADMIN, PAPEL_MEMBRO, Comunidade, exigir_admin_comunidade

router = APIRouter(prefix="/permissoes", tags=["permissões"])

# LACUNA: mensagem para papel inexistente (a espec não tem esta tela).
MSG_PERFIL_INEXISTENTE = "Perfil não encontrado"
PAPEIS = (PAPEL_ADMIN, PAPEL_MEMBRO)

AdminDaComunidade = Annotated[Comunidade, Depends(exigir_admin_comunidade)]


class MarcasModulo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cadastrar: bool
    consultar: bool
    editar: bool
    excluir: bool
    exclusivo_dono: bool


class PermissoesPerfil(BaseModel):
    """Todas as marcas de um papel. Todos os módulos são obrigatórios no salvar."""

    model_config = ConfigDict(extra="forbid")

    objetos: MarcasModulo
    contatos: MarcasModulo
    emprestimos: MarcasModulo
    pontos_facultativos: MarcasModulo
    peguei_emprestado: MarcasModulo


def _ler_papel(conexao: Conexao, comunidade: Comunidade, papel: str) -> PermissoesPerfil:
    with conexao.cursor() as cur:
        cur.execute(
            "SELECT modulo::text AS modulo, cadastrar, consultar, editar, excluir, exclusivo_dono"
            " FROM permissao_papel WHERE comunidade_id = %s AND papel = %s",
            (comunidade.id, papel),
        )
        return PermissoesPerfil(**{linha.pop("modulo"): linha for linha in cur.fetchall()})


def _validar_papel(papel: str) -> None:
    if papel not in PAPEIS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, MSG_PERFIL_INEXISTENTE)


@router.get("", response_model=dict[str, PermissoesPerfil])
def listar(comunidade: AdminDaComunidade, conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict[str, PermissoesPerfil]:
    """Marcas dos dois papéis na comunidade do pedido, para montar a tela."""
    return {papel: _ler_papel(conexao, comunidade, papel) for papel in PAPEIS}


@router.get("/{papel}", response_model=PermissoesPerfil)
def detalhar(papel: str, comunidade: AdminDaComunidade, conexao: Annotated[Conexao, Depends(get_conexao)]) -> PermissoesPerfil:
    _validar_papel(papel)
    return _ler_papel(conexao, comunidade, papel)


@router.put("/{papel}", response_model=PermissoesPerfil)
def salvar_papel(
    papel: str,
    marcas: PermissoesPerfil,
    comunidade: AdminDaComunidade,
    conexao: Annotated[Conexao, Depends(get_conexao)],
) -> PermissoesPerfil:
    """Botão "Salvar perfil": grava todos os módulos do papel na comunidade do pedido, de uma vez
    (tudo ou nada).

    Vale na hora para todas as contas com esse papel na comunidade, inclusive as conectadas: as
    permissões são relidas do banco a cada pedido. As outras comunidades não mudam.
    """
    _validar_papel(papel)
    with conexao.cursor() as cur:
        for modulo, valores in marcas.model_dump().items():
            cur.execute(
                "UPDATE permissao_papel SET cadastrar = %s, consultar = %s, editar = %s, excluir = %s,"
                " exclusivo_dono = %s WHERE comunidade_id = %s AND papel = %s AND modulo = %s",
                (
                    valores["cadastrar"],
                    valores["consultar"],
                    valores["editar"],
                    valores["excluir"],
                    valores["exclusivo_dono"],
                    comunidade.id,
                    papel,
                    modulo,
                ),
            )
    return _ler_papel(conexao, comunidade, papel)
