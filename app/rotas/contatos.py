"""Contatos: HU06 (cadastrar) e HU07 (editar e excluir), com RN11, RN12, RN20, RN54 e RN55."""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, status
from psycopg2 import sql
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel

from app.db import get_conexao
from app.nucleo.datas import Situacao, hoje_brasilia, situacao
from app.nucleo.validacoes import texto, validar_contato
from app.seguranca import Acesso, exigir_permissao
from app.servicos import TEXTOS_LIVRES, ErroRegra, confs_das_contas, datas_de, momento_atual, recusar_se

router = APIRouter(prefix="/contatos", tags=["contatos"])

MSG_NAO_ENCONTRADO = "Contato não encontrado"  # LACUNA: a espec não define (outra conta = inexistente, RN03)
MSG_EM_ABERTO = "Este contato tem empréstimo em aberto e não pode ser excluído"  # RN11, HU07
MSG_LISTA_VAZIA = "Nenhum contato cadastrado"  # LACUNA (HU06): mensagem não definida (texto do protótipo)

Agora = Annotated[datetime, Depends(momento_atual)]
Banco = Annotated[Conexao, Depends(get_conexao)]


class DadosContato(BaseModel):
    nome: Any = None
    telefone: Any = None
    email: Any = None
    observacao: Any = None


def _opcional(valor: Any) -> str | None:
    t = texto(valor)
    return t or None


def _aviso_exclusao(nome: str, encerrados: int) -> str:
    """HU07 / seção 10 (LGPD): a confirmação informa o que será apagado.

    LACUNA: texto exato não definido; é o do protótipo.
    """
    if encerrados:
        return (
            f'Excluir o contato "{nome}"? Os empréstimos encerrados dele continuam no histórico dos objetos '
            'como "Contato removido", e as observações, justificativas e motivos desses empréstimos serão apagados.'
        )
    return f'Excluir o contato "{nome}"?'


def _resumos(cur, contatos: list[dict], hoje) -> list[dict]:
    """Acrescenta a cada contato: empréstimos em aberto, encerrados e se está bloqueado (RN20)."""
    if not contatos:
        return []
    ids = [c["id"] for c in contatos]
    cur.execute(
        "SELECT contato_id, conta_id, data_emprestimo, data_limite, encerramento FROM emprestimo"
        " WHERE contato_id = ANY(%s)",
        (ids,),
    )
    emprestimos = cur.fetchall()
    confs = confs_das_contas(cur, (c["conta_id"] for c in contatos))
    resumo = {i: {"abertos": 0, "encerrados": 0, "atrasado": False} for i in ids}
    for e in emprestimos:
        r = resumo[e["contato_id"]]
        sit = situacao(datas_de(e), hoje, confs[e["conta_id"]])
        if sit in (Situacao.ATIVO, Situacao.ATRASADO):
            r["abertos"] += 1
            r["atrasado"] |= sit is Situacao.ATRASADO
        else:
            r["encerrados"] += 1
    saida = []
    for c in contatos:
        r = resumo[c["id"]]
        abertos = r["abertos"]
        saida.append(
            {
                **c,
                "emprestimos_em_aberto": abertos,
                "emprestimos_em_aberto_texto": (
                    "Nenhum empréstimo em aberto"
                    if abertos == 0
                    else "1 empréstimo em aberto" if abertos == 1 else f"{abertos} empréstimos em aberto"
                ),
                "emprestimos_encerrados": r["encerrados"],
                "tem_atraso": r["atrasado"],  # RN20: não pode receber novos empréstimos
                "aviso_exclusao": _aviso_exclusao(c["nome"], r["encerrados"]),
            }
        )
    return saida


def _buscar(cur, contato_id: UUID, acesso: Acesso) -> dict:
    cur.execute("SELECT id, conta_id, nome, telefone, email, observacao FROM contato WHERE id = %s", (contato_id,))
    linha = cur.fetchone()
    if linha is None or not acesso.pode_agir_na_conta(linha["conta_id"]):
        raise ErroRegra(MSG_NAO_ENCONTRADO, status.HTTP_404_NOT_FOUND)
    return linha


@router.get("")
def listar(
    acesso: Annotated[Acesso, Depends(exigir_permissao("contatos", "consultar"))], conexao: Banco, agora: Agora
) -> dict:
    condicao, params = acesso.filtro_conta("conta_id")
    with conexao.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT id, conta_id, nome, telefone, email, observacao FROM contato WHERE {}"
                    " ORDER BY lower(nome), id").format(condicao),
            params,
        )
        itens = _resumos(cur, cur.fetchall(), hoje_brasilia(agora))
    return {"itens": itens, "mensagem": None if itens else MSG_LISTA_VAZIA}


@router.post("", status_code=status.HTTP_201_CREATED)
def cadastrar(
    dados: DadosContato,
    acesso: Annotated[Acesso, Depends(exigir_permissao("contatos", "cadastrar"))],
    conexao: Banco,
    agora: Agora,
) -> dict:
    """HU06 — RN12. LACUNA (RN12): nomes repetidos são permitidos (a espec não trata)."""
    recusar_se(validar_contato(dados.nome, dados.telefone, dados.email, dados.observacao))
    with conexao.cursor() as cur:
        cur.execute(
            "INSERT INTO contato (conta_id, nome, telefone, email, observacao) VALUES (%s, %s, %s, %s, %s)"
            " RETURNING id, conta_id, nome, telefone, email, observacao",
            (acesso.conta_alvo, texto(dados.nome), _opcional(dados.telefone), _opcional(dados.email),
             _opcional(dados.observacao)),
        )
        return _resumos(cur, [cur.fetchone()], hoje_brasilia(agora))[0]


@router.get("/{contato_id}")
def detalhar(
    contato_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("contatos", "consultar"))],
    conexao: Banco,
    agora: Agora,
) -> dict:
    with conexao.cursor() as cur:
        return _resumos(cur, [_buscar(cur, contato_id, acesso)], hoje_brasilia(agora))[0]


@router.put("/{contato_id}")
def editar(
    contato_id: UUID,
    dados: DadosContato,
    acesso: Annotated[Acesso, Depends(exigir_permissao("contatos", "editar"))],
    conexao: Banco,
    agora: Agora,
) -> dict:
    """HU07 — mesmas regras do cadastro (RN12)."""
    with conexao.cursor() as cur:
        _buscar(cur, contato_id, acesso)
        recusar_se(validar_contato(dados.nome, dados.telefone, dados.email, dados.observacao))
        cur.execute(
            "UPDATE contato SET nome = %s, telefone = %s, email = %s, observacao = %s WHERE id = %s"
            " RETURNING id, conta_id, nome, telefone, email, observacao",
            (texto(dados.nome), _opcional(dados.telefone), _opcional(dados.email), _opcional(dados.observacao),
             contato_id),
        )
        return _resumos(cur, [cur.fetchone()], hoje_brasilia(agora))[0]


@router.delete("/{contato_id}", status_code=status.HTTP_204_NO_CONTENT)
def excluir(
    contato_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("contatos", "excluir"))],
    conexao: Banco,
) -> None:
    """HU07 — bloqueada com empréstimo em aberto (RN11).

    Os empréstimos encerrados ficam no histórico como "Contato removido" (RN54, pela FK com
    ON DELETE SET NULL) e os textos livres deles são apagados (RN55, D15).
    """
    with conexao.cursor() as cur:
        _buscar(cur, contato_id, acesso)
        cur.execute("SELECT id FROM contato WHERE id = %s FOR UPDATE", (contato_id,))
        cur.execute("SELECT 1 FROM emprestimo WHERE contato_id = %s AND encerramento IS NULL", (contato_id,))
        if cur.fetchone():
            raise ErroRegra(MSG_EM_ABERTO, status.HTTP_409_CONFLICT)
        # RN55. LACUNA: só os campos que tinham texto passam a exibir "Texto removido junto com o contato".
        cur.execute(
            """
            UPDATE emprestimo SET
                textos_removidos = ARRAY(
                    SELECT campo FROM unnest(%s::text[]) AS campo
                    WHERE (campo = 'observacao' AND observacao IS NOT NULL)
                       OR (campo = 'justificativa_devolucao' AND justificativa_devolucao IS NOT NULL)
                       OR (campo = 'motivo_nao_devolucao' AND motivo_nao_devolucao IS NOT NULL)
                       OR campo = ANY(textos_removidos)
                ),
                observacao = NULL, justificativa_devolucao = NULL, motivo_nao_devolucao = NULL
            WHERE contato_id = %s
            """,
            (list(TEXTOS_LIVRES), contato_id),
        )
        cur.execute("DELETE FROM contato WHERE id = %s", (contato_id,))
