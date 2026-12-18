"""Objetos da comunidade (vitrine) e pedidos "Quero pegar" — FORA DA ESPEC (pedido do dono).

A vitrine mostra os objetos dos membros com participação Aprovada na comunidade do X-Comunidade e
usa só `comunidade_atual` (não as permissões de módulo). Nunca expõe o nome do contato. O pedido
só registra o interesse: aprovar não cria empréstimo, o dono registra o empréstimo ao entregar.
"""

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

import psycopg2
from fastapi import APIRouter, Depends, Query, Response, status
from psycopg2 import sql
from psycopg2.extensions import connection as Conexao

from app.db import get_conexao
from app.nucleo.datas import hoje_brasilia
from app.nucleo.validacoes import CATEGORIAS, texto
from app.rotas.objetos import MSG_NAO_ENCONTRADO, MSG_SEM_FOTO, _normalizar
from app.seguranca import (
    MSG_SEM_PERMISSAO,
    Acesso,
    Comunidade,
    ContaAtual,
    ComunidadeAtual,
    exigir_permissao,
)
from app.whatsapp import avisos as avisos_whatsapp
from app.servicos import (
    SQL_OBJETOS_COM_STATUS,
    ErroRegra,
    confs_das_contas,
    consulta,
    momento_atual,
    objeto_com_status,
    situacoes_de_objeto,
)

router = APIRouter(tags=["vitrine e pedidos"])

MSG_VITRINE_VAZIA = "Nenhum objeto na comunidade"
MSG_VITRINE_BUSCA_VAZIA = "Nenhum objeto encontrado para a busca e os filtros escolhidos"
MSG_PROPRIO = "Você não pode pedir o seu próprio objeto"
MSG_EXTRAVIADO = "Objeto extraviado não pode ser pedido"
MSG_PEDIDO_ABERTO = "Você já tem um pedido em aberto para este objeto"
MSG_PEDIDO_NAO_ENCONTRADO = "Pedido não encontrado"
MSG_SO_PENDENTE_CANCELA = "Só um pedido pendente pode ser cancelado"
MSG_JA_RESPONDIDO = "Este pedido já foi respondido"
SITUACOES_PEDIDO = ("Pendente", "Aprovado", "Recusado", "Cancelado")

Banco = Annotated[Conexao, Depends(get_conexao)]
Agora = Annotated[datetime, Depends(momento_atual)]

# Contas com participação Aprovada na comunidade (suspensa ou pendente some da vitrine e dos pedidos).
_APROVADA = (
    "EXISTS (SELECT 1 FROM participacao pa WHERE pa.conta_id = {conta} AND pa.comunidade_id = %s"
    " AND pa.situacao = 'Aprovada')"
)


def _aprovada(coluna: str) -> sql.Composable:
    return sql.SQL(_APROVADA).format(conta=sql.Identifier(*coluna.split(".")))


def _objetos_da_vitrine(cur, comunidade: Comunidade, hoje: date, filtro_extra: sql.Composable | None = None, params_extra: tuple = ()) -> list[dict]:
    """Objetos de contas aprovadas, com status, volta_ate e atrasado; sem nada do contato."""
    filtros = [sql.SQL("o.comunidade_id = %s"), _aprovada("o.conta_id")]
    params: tuple = (comunidade.id, comunidade.id)
    if filtro_extra is not None:
        filtros.append(filtro_extra)
        params += params_extra
    cur.execute(
        consulta(SQL_OBJETOS_COM_STATUS, sql.SQL(" AND ").join(filtros), " ORDER BY lower(o.nome), o.criado_em"), params
    )
    linhas = cur.fetchall()
    confs = confs_das_contas(cur, (linha["conta_id"] for linha in linhas), comunidade.id)
    usernames = _usernames(cur, {linha["conta_id"] for linha in linhas})
    itens = []
    for linha in linhas:
        item = objeto_com_status(linha, hoje, confs[linha["conta_id"]])
        item["volta_ate"] = linha["data_limite"] if item["status"] == "Emprestado" else None
        item["username"] = usernames[linha["conta_id"]]
        itens.append(item)
    return itens


def _usernames(cur, conta_ids: set[UUID]) -> dict[UUID, str]:
    if not conta_ids:
        return {}
    cur.execute("SELECT id, username FROM conta WHERE id = ANY(%s)", (list(conta_ids),))
    return {linha["id"]: linha["username"] for linha in cur.fetchall()}


def _objeto_da_vitrine(cur, objeto_id: UUID, comunidade: Comunidade, hoje: date) -> dict:
    itens = _objetos_da_vitrine(cur, comunidade, hoje, sql.SQL("o.id = %s"), (objeto_id,))
    if not itens:
        raise ErroRegra(MSG_NAO_ENCONTRADO, status.HTTP_404_NOT_FOUND)
    return itens[0]


def _resumo_objeto(item: dict) -> dict:
    return {
        "id": item["id"],
        "nome": item["nome"],
        "categoria": item["categoria"],
        "foto_atualizada_em": item["foto_atualizada_em"],
        "status": item["status"],
        "volta_ate": item["volta_ate"],
    }


# ---------- vitrine ----------


@router.get("/comunidade/objetos")
def listar_vitrine(
    comunidade: ComunidadeAtual,
    conta: ContaAtual,
    conexao: Banco,
    agora: Agora,
    situacao: Annotated[list[str] | None, Query(description="Disponível, Emprestado ou Extraviado (repetível)")] = None,
    categoria: Annotated[str | None, Query()] = None,
    busca: Annotated[str | None, Query(max_length=100)] = None,
) -> dict:
    """Objetos de todos os membros aprovados da comunidade, com quem pede = a conta da sessão."""
    situacoes = situacoes_de_objeto(situacao)
    hoje = hoje_brasilia(agora)
    with conexao.cursor() as cur:
        if categoria:
            itens = _objetos_da_vitrine(cur, comunidade, hoje, sql.SQL("o.categoria::text = %s"), (categoria,))
        else:
            itens = _objetos_da_vitrine(cur, comunidade, hoje)
        ids = [item["id"] for item in itens]
        meus = _meus_pedidos_por_objeto(cur, conta["id"], ids)
    termo = _normalizar(texto(busca))
    resultado = []
    for item in itens:
        if situacoes and item["status"] not in situacoes:
            continue
        if termo and termo not in _normalizar(item["nome"]):
            continue
        seu = comunidade.participa and item["conta_id"] == conta["id"]
        pedido = meus.get(item["id"])
        pendente = pedido is not None and pedido["situacao"] == "Pendente"
        resultado.append(
            {
                "id": item["id"],
                "nome": item["nome"],
                "categoria": item["categoria"],
                "estado_conservacao": item["estado_conservacao"],
                "observacao": item["observacao"],
                "foto_atualizada_em": item["foto_atualizada_em"],
                "dono": {"conta_id": item["conta_id"], "username": item["username"]},
                "seu": seu,
                "status": item["status"],
                "volta_ate": item["volta_ate"],
                "atrasado": item["atrasado"],
                "meu_pedido": pedido,
                "pode_pedir": comunidade.participa and not seu and item["status"] != "Extraviado" and not pendente,
            }
        )
    mensagem = None
    if not resultado:
        mensagem = MSG_VITRINE_BUSCA_VAZIA if (termo or categoria or situacoes) else MSG_VITRINE_VAZIA
    return {"itens": resultado, "mensagem": mensagem, "categorias": CATEGORIAS}


def _meus_pedidos_por_objeto(cur, conta_id: UUID, objeto_ids: list[UUID]) -> dict[UUID, dict]:
    """O pedido mais recente da conta para cada objeto: {id, situacao, pedido_em}."""
    if not objeto_ids:
        return {}
    cur.execute(
        "SELECT DISTINCT ON (objeto_id) objeto_id, id, situacao::text AS situacao, pedido_em"
        " FROM pedido_emprestimo WHERE conta_id = %s AND objeto_id = ANY(%s)"
        " ORDER BY objeto_id, pedido_em DESC, id",
        (conta_id, objeto_ids),
    )
    return {l["objeto_id"]: {"id": l["id"], "situacao": l["situacao"], "pedido_em": l["pedido_em"]} for l in cur.fetchall()}


@router.get("/comunidade/objetos/{objeto_id}/foto", response_class=Response)
def foto_da_vitrine(objeto_id: UUID, comunidade: ComunidadeAtual, conexao: Banco, agora: Agora) -> Response:
    with conexao.cursor() as cur:
        _objeto_da_vitrine(cur, objeto_id, comunidade, hoje_brasilia(agora))
        cur.execute("SELECT conteudo FROM objeto_foto WHERE objeto_id = %s", (objeto_id,))
        linha = cur.fetchone()
    if linha is None:
        raise ErroRegra(MSG_SEM_FOTO, status.HTTP_404_NOT_FOUND)
    return Response(bytes(linha["conteudo"]), media_type="image/webp", headers={"Cache-Control": "private, no-store"})


# ---------- pedidos ----------


def _pedido_json(linha: dict) -> dict:
    return {
        "id": linha["id"],
        "situacao": linha["situacao"],
        "pedido_em": linha["pedido_em"],
        "respondido_em": linha["respondido_em"],
        "objeto": {"id": linha["objeto_id"], "nome": linha["objeto_nome"]},
    }


_PEDIDO_COM_OBJETO = (
    "SELECT p.id, p.objeto_id, p.conta_id, p.situacao::text AS situacao, p.pedido_em, p.respondido_em,"
    " o.nome AS objeto_nome, o.conta_id AS dono_id"
    " FROM pedido_emprestimo p JOIN objeto o ON o.id = p.objeto_id"
    " WHERE p.id = %s AND p.comunidade_id = %s FOR UPDATE OF p"
)


@router.post("/comunidade/objetos/{objeto_id}/pedidos", status_code=status.HTTP_201_CREATED)
def pedir(objeto_id: UUID, comunidade: ComunidadeAtual, conta: ContaAtual, conexao: Banco, agora: Agora) -> dict:
    if not comunidade.participa:  # a plataforma sem participação não pede
        raise ErroRegra(MSG_SEM_PERMISSAO, status.HTTP_403_FORBIDDEN)
    with conexao.cursor() as cur:
        objeto = _objeto_da_vitrine(cur, objeto_id, comunidade, hoje_brasilia(agora))
        if objeto["conta_id"] == conta["id"]:
            raise ErroRegra(MSG_PROPRIO)
        if objeto["status"] == "Extraviado":
            raise ErroRegra(MSG_EXTRAVIADO)
        try:
            cur.execute("SAVEPOINT novo_pedido")
            cur.execute(
                "INSERT INTO pedido_emprestimo (objeto_id, conta_id) VALUES (%s, %s)"
                " RETURNING id, objeto_id, situacao::text AS situacao, pedido_em, respondido_em",
                (objeto_id, conta["id"]),
            )
        except psycopg2.errors.UniqueViolation:  # índice único de pendente: garantia final, mesmo com pedidos simultâneos
            cur.execute("ROLLBACK TO SAVEPOINT novo_pedido")
            raise ErroRegra(MSG_PEDIDO_ABERTO, status.HTTP_409_CONFLICT) from None
        linha = cur.fetchone()
        avisos_whatsapp.pedido_criado(cur, linha["id"])
    return _pedido_json({**linha, "objeto_nome": objeto["nome"]})


@router.get("/pedidos/meus")
def meus_pedidos(comunidade: ComunidadeAtual, conta: ContaAtual, conexao: Banco, agora: Agora) -> dict:
    hoje = hoje_brasilia(agora)
    with conexao.cursor() as cur:
        cur.execute(
            "SELECT id, objeto_id, situacao::text AS situacao, pedido_em, respondido_em FROM pedido_emprestimo"
            " WHERE conta_id = %s AND comunidade_id = %s ORDER BY pedido_em DESC, id",
            (conta["id"], comunidade.id),
        )
        pedidos = cur.fetchall()
        objetos = _objetos_por_id(cur, comunidade, hoje, {p["objeto_id"] for p in pedidos})
    itens = []
    for p in pedidos:
        objeto = objetos[p["objeto_id"]]
        itens.append(
            {
                "id": p["id"],
                "situacao": p["situacao"],
                "pedido_em": p["pedido_em"],
                "respondido_em": p["respondido_em"],
                "objeto": _resumo_objeto(objeto),
                "dono": {"username": objeto["username"]},
            }
        )
    return {"itens": itens}


def _objetos_por_id(cur, comunidade: Comunidade, hoje: date, ids: set[UUID]) -> dict[UUID, dict]:
    """Objetos (qualquer conta da comunidade, aprovada ou não: o pedido já existe) com status e dono."""
    if not ids:
        return {}
    cur.execute(
        consulta(SQL_OBJETOS_COM_STATUS, "o.comunidade_id = %s AND o.id = ANY(%s)"), (comunidade.id, list(ids))
    )
    linhas = cur.fetchall()
    confs = confs_das_contas(cur, (l["conta_id"] for l in linhas), comunidade.id)
    usernames = _usernames(cur, {l["conta_id"] for l in linhas})
    resultado = {}
    for linha in linhas:
        item = objeto_com_status(linha, hoje, confs[linha["conta_id"]])
        item["volta_ate"] = linha["data_limite"] if item["status"] == "Emprestado" else None
        item["username"] = usernames[linha["conta_id"]]
        resultado[item["id"]] = item
    return resultado


@router.post("/pedidos/{pedido_id}/cancelamento")
def cancelar_pedido(pedido_id: UUID, comunidade: ComunidadeAtual, conta: ContaAtual, conexao: Banco) -> dict:
    with conexao.cursor() as cur:
        cur.execute(_PEDIDO_COM_OBJETO, (pedido_id, comunidade.id))
        linha = cur.fetchone()
        if linha is None or linha["conta_id"] != conta["id"]:
            raise ErroRegra(MSG_PEDIDO_NAO_ENCONTRADO, status.HTTP_404_NOT_FOUND)
        if linha["situacao"] != "Pendente":
            raise ErroRegra(MSG_SO_PENDENTE_CANCELA, status.HTTP_409_CONFLICT)
        cur.execute(
            "UPDATE pedido_emprestimo SET situacao = 'Cancelado', respondido_em = now() WHERE id = %s"
            " RETURNING situacao::text AS situacao, respondido_em",
            (pedido_id,),
        )
        return _pedido_json({**linha, **cur.fetchone()})


@router.get("/pedidos/recebidos")
def pedidos_recebidos(
    acesso: Annotated[Acesso, Depends(exigir_permissao("objetos", "consultar"))],
    conexao: Banco,
    agora: Agora,
    situacao: Annotated[str | None, Query()] = None,
    objeto: Annotated[UUID | None, Query()] = None,
) -> dict:
    """Pedidos dos objetos da conta (ou da conta escolhida), em ordem de chegada."""
    if situacao and situacao not in SITUACOES_PEDIDO:
        raise ErroRegra("Situação inválida: use Pendente, Aprovado, Recusado ou Cancelado")
    hoje = hoje_brasilia(agora)
    condicao, params = acesso.filtro_conta("o.conta_id")
    filtros = [condicao, _aprovada("p.conta_id")]
    params = (*params, acesso.comunidade.id)
    if situacao:
        filtros.append(sql.SQL("p.situacao::text = %s"))
        params = (*params, situacao)
    if objeto:
        filtros.append(sql.SQL("p.objeto_id = %s"))
        params = (*params, objeto)
    pedido = (
        sql.SQL(
            "SELECT p.id, p.objeto_id, p.situacao::text AS situacao, p.pedido_em, p.respondido_em, c.username"
            " FROM pedido_emprestimo p JOIN objeto o ON o.id = p.objeto_id JOIN conta c ON c.id = p.conta_id WHERE "
        )
        + sql.SQL(" AND ").join(filtros)
        + sql.SQL(" ORDER BY p.pedido_em, p.id")
    )
    with conexao.cursor() as cur:
        cur.execute(pedido, params)
        linhas = cur.fetchall()
        objetos = _objetos_por_id(cur, acesso.comunidade, hoje, {l["objeto_id"] for l in linhas})
    itens = [
        {
            "id": l["id"],
            "situacao": l["situacao"],
            "pedido_em": l["pedido_em"],
            "respondido_em": l["respondido_em"],
            "solicitante": {"username": l["username"]},
            "objeto": _resumo_objeto(objetos[l["objeto_id"]]),
        }
        for l in linhas
    ]
    return {"itens": itens}


def _responder(pedido_id: UUID, nova: str, acesso: Acesso, conexao: Conexao) -> dict:
    with conexao.cursor() as cur:
        cur.execute(_PEDIDO_COM_OBJETO, (pedido_id, acesso.comunidade.id))
        linha = cur.fetchone()
        if linha is None or not acesso.pode_agir_na_conta(linha["dono_id"]):
            raise ErroRegra(MSG_PEDIDO_NAO_ENCONTRADO, status.HTTP_404_NOT_FOUND)
        if linha["situacao"] != "Pendente":
            raise ErroRegra(MSG_JA_RESPONDIDO, status.HTTP_409_CONFLICT)
        cur.execute(
            "UPDATE pedido_emprestimo SET situacao = %s, respondido_em = now() WHERE id = %s"
            " RETURNING situacao::text AS situacao, respondido_em",
            (nova, pedido_id),
        )
        respondido = cur.fetchone()
        avisos_whatsapp.pedido_respondido(cur, pedido_id)
        return _pedido_json({**linha, **respondido})


@router.post("/pedidos/{pedido_id}/aprovacao")
def aprovar_pedido(
    pedido_id: UUID, acesso: Annotated[Acesso, Depends(exigir_permissao("objetos", "editar"))], conexao: Banco
) -> dict:
    """Só registra a aprovação: não cria empréstimo e não recusa os outros pedidos."""
    return _responder(pedido_id, "Aprovado", acesso, conexao)


@router.post("/pedidos/{pedido_id}/recusa")
def recusar_pedido(
    pedido_id: UUID, acesso: Annotated[Acesso, Depends(exigir_permissao("objetos", "editar"))], conexao: Banco
) -> dict:
    return _responder(pedido_id, "Recusado", acesso, conexao)
