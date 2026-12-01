"""Tela de permissões por perfil — FORA DA ESPEC (pedido do dono; substitui RN68–RN70).

Só o perfil Administrador. Para cada perfil e módulo, cinco marcas: cadastrar, consultar,
editar, excluir e exclusivo_dono (marcado = também vê e opera nos dados das outras contas).
As mudanças só valem quando o perfil é salvo inteiro (botão "Salvar perfil"): o PUT recebe
todos os módulos e grava tudo numa única transação. Gerenciar contas e permissões continua
sempre com o administrador, sem depender dessas marcas.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel, ConfigDict

from app.db import get_conexao
from app.seguranca import PERFIL_ADMIN, PERFIL_CONTATO, PERFIL_DONO, exigir_admin

router = APIRouter(prefix="/permissoes", tags=["permissões"], dependencies=[Depends(exigir_admin)])

# LACUNA: mensagem para perfil inexistente (a espec não tem esta tela).
MSG_PERFIL_INEXISTENTE = "Perfil não encontrado"
PERFIS = (PERFIL_ADMIN, PERFIL_DONO, PERFIL_CONTATO)


class MarcasModulo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cadastrar: bool
    consultar: bool
    editar: bool
    excluir: bool
    exclusivo_dono: bool


class PermissoesPerfil(BaseModel):
    """Todas as marcas de um perfil. Todos os módulos são obrigatórios no salvar."""

    model_config = ConfigDict(extra="forbid")

    objetos: MarcasModulo
    contatos: MarcasModulo
    emprestimos: MarcasModulo
    pontos_facultativos: MarcasModulo
    peguei_emprestado: MarcasModulo


def _ler_perfil(conexao: Conexao, perfil: str) -> PermissoesPerfil:
    with conexao.cursor() as cur:
        cur.execute(
            "SELECT modulo, cadastrar, consultar, editar, excluir, exclusivo_dono"
            " FROM permissao_perfil WHERE perfil = %s",
            (perfil,),
        )
        return PermissoesPerfil(**{linha.pop("modulo"): linha for linha in cur.fetchall()})


def _validar_perfil(perfil: str) -> None:
    if perfil not in PERFIS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, MSG_PERFIL_INEXISTENTE)


@router.get("", response_model=dict[str, PermissoesPerfil])
def listar(conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict[str, PermissoesPerfil]:
    """Marcas de todos os perfis, para montar a tela."""
    return {perfil: _ler_perfil(conexao, perfil) for perfil in PERFIS}


@router.get("/{perfil}", response_model=PermissoesPerfil)
def detalhar(perfil: str, conexao: Annotated[Conexao, Depends(get_conexao)]) -> PermissoesPerfil:
    _validar_perfil(perfil)
    return _ler_perfil(conexao, perfil)


@router.put("/{perfil}", response_model=PermissoesPerfil)
def salvar_perfil(
    perfil: str, marcas: PermissoesPerfil, conexao: Annotated[Conexao, Depends(get_conexao)]
) -> PermissoesPerfil:
    """Botão "Salvar perfil": grava todos os módulos do perfil de uma vez (tudo ou nada).

    Vale na hora para todas as contas do perfil, inclusive as conectadas: as permissões são
    relidas do banco a cada pedido.
    """
    _validar_perfil(perfil)
    with conexao.cursor() as cur:
        for modulo, valores in marcas.model_dump().items():
            cur.execute(
                "UPDATE permissao_perfil SET cadastrar = %s, consultar = %s, editar = %s, excluir = %s,"
                " exclusivo_dono = %s WHERE perfil = %s AND modulo = %s",
                (
                    valores["cadastrar"],
                    valores["consultar"],
                    valores["editar"],
                    valores["excluir"],
                    valores["exclusivo_dono"],
                    perfil,
                    modulo,
                ),
            )
    return _ler_perfil(conexao, perfil)
