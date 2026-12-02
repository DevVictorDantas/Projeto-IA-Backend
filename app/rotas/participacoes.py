"""Comunidades e participações do ponto de vista de quem participa (HU28, HU29).

- GET /comunidades/busca (pública): busca de comunidades ativas para criar conta e pedir
  participação (RN96).
- POST /participacoes (logado, sem X-Comunidade): pedir para participar de uma comunidade (RN103).
- GET/PATCH/DELETE /participacoes (administrador da comunidade do X-Comunidade, ou plataforma):
  cadastros pendentes, membros, aprovar, recusar, suspender, reativar e mudar o papel (RN100, RN101).

participacao, conta e comunidade ficam fora do RLS (são lidas antes de saber a comunidade): toda
consulta aqui filtra pela comunidade no código. O administrador só vê as participações da
comunidade do pedido, nunca as outras comunidades de um membro (RN98).
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel, ConfigDict, Field

from app.db import get_conexao, padrao_like
from app.rotas.auth import MSG_ESCOLHA_COMUNIDADE, ComunidadeResumo, comunidade_escolhida
from app.seguranca import PAPEL_ADMIN, PAPEL_MEMBRO, Comunidade, ContaAtual, exigir_admin_comunidade
from app.servicos import ErroRegra, consulta

router = APIRouter(tags=["participações"])

MSG_SUSPENSA = "Sua participação nesta comunidade está suspensa. Fale com o administrador da comunidade"  # RN101
MSG_ULTIMO_ADMIN = "É preciso manter pelo menos um administrador na comunidade"  # RN101
MSG_SO_PENDENTES = "Só é possível recusar cadastros pendentes"  # RN100
# LACUNA: a espec não define as mensagens abaixo (participação de outra comunidade = inexistente;
# papel de participação não aprovada, que a tela não oferece).
MSG_NAO_ENCONTRADA = "Participação não encontrada"
MSG_PAPEL_SO_APROVADA = "Só é possível mudar o papel de participações aprovadas"
MSG_SUSPENDER_SO_APROVADA = "Só é possível suspender participações aprovadas"  # cadastro pendente: aprovar ou recusar

BUSCA_MINIMO = 3  # RN96: a partir de 3 letras
BUSCA_MAXIMO = 10

AdminDaComunidade = Annotated[Comunidade, Depends(exigir_admin_comunidade)]


# ---------- busca pública (RN96) ----------


@router.get("/comunidades/busca", response_model=list[ComunidadeResumo])
def buscar_comunidades(
    conexao: Annotated[Conexao, Depends(get_conexao)],
    q: Annotated[str, Query(max_length=100, description="Parte do nome (a partir de 3 letras)")] = "",
) -> list[dict]:
    """Só id e nome das comunidades ativas cujo nome contém o texto, sem diferenciar maiúsculas,
    por nome, no máximo 10 (o uso pessoal nunca aparece). Menos de 3 letras (depois do trim): lista vazia."""
    texto = q.strip()
    if len(texto) < BUSCA_MINIMO:
        return []
    with conexao.cursor() as cur:
        cur.execute(
            "SELECT id, nome FROM comunidade WHERE ativa AND NOT pessoal AND nome ILIKE %s ORDER BY lower(nome), nome LIMIT %s",
            (padrao_like(texto), BUSCA_MAXIMO),
        )
        return cur.fetchall()


# ---------- pedir participação (RN103) ----------


class PedidoParticipacao(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Texto (não UUID) para que vazio ou inválido vire "Escolha a comunidade".
    comunidade_id: str | None = Field(default=None, max_length=64)


class RespostaPedido(BaseModel):
    comunidade: ComunidadeResumo
    situacao: Literal["Pendente", "Aprovada"]


@router.post("/participacoes", response_model=RespostaPedido, status_code=status.HTTP_201_CREATED)
def pedir_participacao(
    pedido: PedidoParticipacao,
    conta: ContaAtual,
    conexao: Annotated[Conexao, Depends(get_conexao)],
    resposta: Response,
) -> dict:
    """Nasce Pendente, papel Membro (201). Já Pendente ou Aprovada: nada de novo (200, situação
    atual). Suspensa: 409. Depois de recusada (participação apagada), pode pedir de novo."""
    comunidade = comunidade_escolhida(conexao, pedido.comunidade_id)
    if comunidade is None:
        raise ErroRegra(MSG_ESCOLHA_COMUNIDADE)
    with conexao.cursor() as cur:
        # ON CONFLICT: dois pedidos ao mesmo tempo (duplo clique) não batem no índice único; o
        # segundo só lê a participação que o primeiro gravou.
        cur.execute(
            "INSERT INTO participacao (conta_id, comunidade_id, papel, situacao) VALUES (%s, %s, %s, 'Pendente')"
            " ON CONFLICT (conta_id, comunidade_id) DO NOTHING RETURNING id",
            (conta["id"], comunidade["id"], PAPEL_MEMBRO),
        )
        if cur.fetchone() is not None:
            return {"comunidade": comunidade, "situacao": "Pendente"}
        cur.execute(
            "SELECT situacao::text AS situacao FROM participacao WHERE conta_id = %s AND comunidade_id = %s",
            (conta["id"], comunidade["id"]),
        )
        atual = cur.fetchone()
    if atual["situacao"] == "Suspensa":
        raise ErroRegra(MSG_SUSPENSA, status.HTTP_409_CONFLICT)
    resposta.status_code = status.HTTP_200_OK
    return {"comunidade": comunidade, "situacao": atual["situacao"]}


# ---------- gestão pelo administrador da comunidade (RN100, RN101) ----------


class Item(BaseModel):
    id: UUID
    conta_id: UUID
    username: str
    email: str
    papel: Literal["Administrador", "Membro"]
    situacao: Literal["Pendente", "Aprovada", "Suspensa"]
    pedido_em: datetime


class Participacoes(BaseModel):
    pendentes: list[Item]
    membros: list[Item]  # Aprovadas e Suspensas


SQL_ITEM = (
    "SELECT p.id, p.conta_id, c.username, c.email, p.papel::text AS papel, p.situacao::text AS situacao, p.pedido_em"
    " FROM participacao p JOIN conta c ON c.id = p.conta_id WHERE {filtro}"
)


@router.get("/participacoes", response_model=Participacoes)
def listar(comunidade: AdminDaComunidade, conexao: Annotated[Conexao, Depends(get_conexao)]) -> dict:
    """Cadastros pendentes (por data do pedido) e membros (Aprovados e Suspensos, por nome de usuário)
    da comunidade do pedido — só dela."""
    with conexao.cursor() as cur:
        cur.execute(
            consulta(SQL_ITEM, "p.comunidade_id = %s AND p.situacao = 'Pendente'", " ORDER BY p.pedido_em, lower(c.username)"),
            (comunidade.id,),
        )
        pendentes = cur.fetchall()
        cur.execute(
            consulta(SQL_ITEM, "p.comunidade_id = %s AND p.situacao <> 'Pendente'", " ORDER BY lower(c.username)"),
            (comunidade.id,),
        )
        membros = cur.fetchall()
    return {"pendentes": pendentes, "membros": membros}


def _participacao_da_comunidade(cur, participacao_id: UUID, comunidade_id: UUID) -> dict:
    """Participação da comunidade do pedido, travada até o fim da transação; de outra = 404."""
    cur.execute(
        "SELECT id, papel::text AS papel, situacao::text AS situacao FROM participacao"
        " WHERE id = %s AND comunidade_id = %s FOR UPDATE",
        (participacao_id, comunidade_id),
    )
    linha = cur.fetchone()
    if linha is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, MSG_NAO_ENCONTRADA)
    return linha


class Alteracao(BaseModel):
    model_config = ConfigDict(extra="forbid")

    situacao: Literal["Aprovada", "Suspensa"] | None = None
    papel: Literal["Administrador", "Membro"] | None = None


@router.patch("/participacoes/{participacao_id}", response_model=Item)
def alterar(
    participacao_id: UUID,
    dados: Alteracao,
    conta: ContaAtual,
    comunidade: AdminDaComunidade,
    conexao: Annotated[Conexao, Depends(get_conexao)],
) -> dict:
    """Aprovar, suspender, reativar e mudar o papel. O papel só muda em participação Aprovada (ou
    junto da aprovação). Não deixa a comunidade sem administrador aprovado (RN101)."""
    with conexao.cursor() as cur:
        atual = _participacao_da_comunidade(cur, participacao_id, comunidade.id)
        situacao = dados.situacao or atual["situacao"]
        if situacao == "Suspensa" and atual["situacao"] == "Pendente":
            raise ErroRegra(MSG_SUSPENDER_SO_APROVADA, status.HTTP_409_CONFLICT)
        papel = dados.papel or atual["papel"]
        era_admin = atual["situacao"] == "Aprovada" and atual["papel"] == PAPEL_ADMIN
        continua_admin = situacao == "Aprovada" and papel == PAPEL_ADMIN
        if era_admin and not continua_admin:
            # Trava os administradores aprovados da comunidade: dois pedidos ao mesmo tempo não
            # conseguem tirar, cada um, um dos dois últimos.
            cur.execute(
                "SELECT id FROM participacao WHERE comunidade_id = %s AND situacao = 'Aprovada' AND papel = %s"
                " AND id <> %s FOR UPDATE",
                (comunidade.id, PAPEL_ADMIN, participacao_id),
            )
            if not cur.fetchall():
                raise ErroRegra(MSG_ULTIMO_ADMIN, status.HTTP_409_CONFLICT)
        if papel != atual["papel"] and situacao != "Aprovada":
            raise ErroRegra(MSG_PAPEL_SO_APROVADA, status.HTTP_409_CONFLICT)
        if situacao != atual["situacao"] or papel != atual["papel"]:
            cur.execute(
                "UPDATE participacao SET situacao = %s, papel = %s, decidido_em = now(), decidido_por = %s"
                " WHERE id = %s AND comunidade_id = %s",
                (situacao, papel, conta["id"], participacao_id, comunidade.id),
            )
        cur.execute(consulta(SQL_ITEM, "p.id = %s AND p.comunidade_id = %s"), (participacao_id, comunidade.id))
        return cur.fetchone()


@router.delete("/participacoes/{participacao_id}", status_code=status.HTTP_204_NO_CONTENT)
def recusar(participacao_id: UUID, comunidade: AdminDaComunidade, conexao: Annotated[Conexao, Depends(get_conexao)]) -> None:
    """Recusar um cadastro pendente: a participação é apagada e a pessoa pode pedir de novo (RN100)."""
    with conexao.cursor() as cur:
        atual = _participacao_da_comunidade(cur, participacao_id, comunidade.id)
        if atual["situacao"] != "Pendente":
            raise ErroRegra(MSG_SO_PENDENTES, status.HTTP_409_CONFLICT)
        cur.execute("DELETE FROM participacao WHERE id = %s AND comunidade_id = %s", (participacao_id, comunidade.id))
