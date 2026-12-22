"""Objetos da comunidade (vitrine) e pedidos "Quero pegar" — FORA DA ESPEC (pedido do dono).

A vitrine mostra os objetos dos membros com participação Aprovada na comunidade do X-Comunidade e
usa só `comunidade_atual` (não as permissões de módulo). Nunca expõe o nome do contato. Aprovar o
pedido já registra o empréstimo para quem pediu (revisão de 22/12, pedido do dono); o
`POST /pedidos/{id}/emprestimo` fica para pedido Aprovado sem empréstimo (antigo ou com o
empréstimo cancelado).
"""

from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID

import psycopg2
from fastapi import APIRouter, Depends, Query, Response, status
from psycopg2 import sql
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel, ConfigDict

from app.db import get_conexao
from app.nucleo.datas import hoje_brasilia
from app.nucleo.validacoes import CATEGORIAS, inteiro_minimo_1, texto
from app.rotas.emprestimos import NovoEmprestimo, gravar_emprestimo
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
    recusar_se,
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
MSG_INFORME_DIAS = "Informe por quantos dias quer usar"
MSG_DIAS_FAIXA = "O prazo deve ser de 1 a 365 dias"
MSG_RECADO_LONGO = "O recado deve ter até 200 caracteres"
MSG_SO_APROVADO_VIRA_EMPRESTIMO = "Só um pedido aprovado pode virar empréstimo"
MSG_JA_VIROU_EMPRESTIMO = "Este pedido já virou empréstimo"
MSG_SOLICITANTE_SAIU = "Quem pediu não participa mais da comunidade"
DIAS_MAXIMO = 365
RECADO_MAXIMO = 200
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
        "dias": linha["dias"],
        "recado": linha["recado"],
        "objeto": {"id": linha["objeto_id"], "nome": linha["objeto_nome"]},
        "emprestimo": _emprestimo_ligado(linha),
    }


def _emprestimo_ligado(linha: dict) -> dict | None:
    """{"id"} do empréstimo gerado pelo pedido; None sem empréstimo ou com o ligado cancelado."""
    emprestimo_id = linha.get("emprestimo_ativo")
    return {"id": emprestimo_id} if emprestimo_id is not None else None


# As leituras de pedido juntam o empréstimo ligado só se não foi cancelado (o cancelado não conta:
# o dono pode registrar de novo): LEFT JOIN emprestimo pe ON pe.id = p.emprestimo_id AND pe.cancelado_em IS NULL.


class DadosPedido(BaseModel):
    """Corpo do "Quero pegar" (RN112 revista): dias obrigatório (1 a 365) e recado opcional (até 200).
    Campos `Any` para validar aqui e devolver as mensagens da espec juntas (não o "Dados inválidos")."""

    dias: Any = None
    recado: Any = None


def _validar_pedido(dados: DadosPedido | None) -> tuple[list[str], int | None, str | None]:
    """Erros do formulário (na ordem da espec), dias e recado já tratados (recado vazio = None)."""
    erros: list[str] = []
    bruto = None if dados is None else dados.dias
    dias = None
    if bruto is None or (isinstance(bruto, str) and not bruto.strip()):
        erros.append(MSG_INFORME_DIAS)
    else:
        dias = inteiro_minimo_1(bruto)
        if dias is None or dias > DIAS_MAXIMO:
            erros.append(MSG_DIAS_FAIXA)
            dias = None
    recado = texto(None if dados is None else dados.recado) or None
    if recado is not None and len(recado) > RECADO_MAXIMO:
        erros.append(MSG_RECADO_LONGO)
    return erros, dias, recado


_PEDIDO_COM_OBJETO = (
    "SELECT p.id, p.objeto_id, p.conta_id, p.situacao::text AS situacao, p.pedido_em, p.respondido_em,"
    " p.dias, p.recado, pe.id AS emprestimo_ativo,"
    " o.nome AS objeto_nome, o.conta_id AS dono_id"
    " FROM pedido_emprestimo p JOIN objeto o ON o.id = p.objeto_id"
    " LEFT JOIN emprestimo pe ON pe.id = p.emprestimo_id AND pe.cancelado_em IS NULL"
    " WHERE p.id = %s AND p.comunidade_id = %s FOR UPDATE OF p"
)


@router.post("/comunidade/objetos/{objeto_id}/pedidos", status_code=status.HTTP_201_CREATED)
def pedir(
    objeto_id: UUID,
    comunidade: ComunidadeAtual,
    conta: ContaAtual,
    conexao: Banco,
    agora: Agora,
    dados: DadosPedido | None = None,
) -> dict:
    """Ordem: 403 e 404; depois os 422 do formulário e os da RN114 juntos; só sem 422, o 409."""
    if not comunidade.participa:  # a plataforma sem participação não pede
        raise ErroRegra(MSG_SEM_PERMISSAO, status.HTTP_403_FORBIDDEN)
    with conexao.cursor() as cur:
        objeto = _objeto_da_vitrine(cur, objeto_id, comunidade, hoje_brasilia(agora))
        erros, dias, recado = _validar_pedido(dados)
        if objeto["conta_id"] == conta["id"]:
            erros.append(MSG_PROPRIO)
        if objeto["status"] == "Extraviado":
            erros.append(MSG_EXTRAVIADO)
        recusar_se(erros)
        try:
            cur.execute("SAVEPOINT novo_pedido")
            cur.execute(
                "INSERT INTO pedido_emprestimo (objeto_id, conta_id, dias, recado) VALUES (%s, %s, %s, %s)"
                " RETURNING id, objeto_id, situacao::text AS situacao, pedido_em, respondido_em, dias, recado",
                (objeto_id, conta["id"], dias, recado),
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
            "SELECT p.id, p.objeto_id, p.situacao::text AS situacao, p.pedido_em, p.respondido_em, p.dias, p.recado,"
            " pe.id AS emprestimo_ativo FROM pedido_emprestimo p"
            " LEFT JOIN emprestimo pe ON pe.id = p.emprestimo_id AND pe.cancelado_em IS NULL"
            " WHERE p.conta_id = %s AND p.comunidade_id = %s ORDER BY p.pedido_em DESC, p.id",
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
                "dias": p["dias"],
                "recado": p["recado"],
                "objeto": _resumo_objeto(objeto),
                "dono": {"username": objeto["username"]},
                "emprestimo": _emprestimo_ligado(p),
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
            "SELECT p.id, p.objeto_id, p.situacao::text AS situacao, p.pedido_em, p.respondido_em, p.dias, p.recado,"
            " c.username, pe.id AS emprestimo_ativo"
            " FROM pedido_emprestimo p JOIN objeto o ON o.id = p.objeto_id JOIN conta c ON c.id = p.conta_id"
            " LEFT JOIN emprestimo pe ON pe.id = p.emprestimo_id AND pe.cancelado_em IS NULL"
            " WHERE "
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
            "dias": l["dias"],
            "recado": l["recado"],
            "solicitante": {"username": l["username"]},
            "objeto": _resumo_objeto(objetos[l["objeto_id"]]),
            "emprestimo": _emprestimo_ligado(l),
        }
        for l in linhas
    ]
    return {"itens": itens}


@router.post("/pedidos/{pedido_id}/recusa")
def recusar_pedido(
    pedido_id: UUID, acesso: Annotated[Acesso, Depends(exigir_permissao("objetos", "editar"))], conexao: Banco
) -> dict:
    """Só registra a recusa (não mexe nos outros pedidos)."""
    with conexao.cursor() as cur:
        linha = _pedido_pendente(cur, pedido_id, acesso)
        cur.execute(
            "UPDATE pedido_emprestimo SET situacao = 'Recusado', respondido_em = now() WHERE id = %s"
            " RETURNING situacao::text AS situacao, respondido_em",
            (pedido_id,),
        )
        respondido = cur.fetchone()
        avisos_whatsapp.pedido_respondido(cur, pedido_id)
        return _pedido_json({**linha, **respondido})


def _pedido_pendente(cur, pedido_id: UUID, *acessos: Acesso) -> dict:
    """Pedido travado (FOR UPDATE), ao alcance de todos os acessos e ainda Pendente: 404 → 409."""
    cur.execute(_PEDIDO_COM_OBJETO, (pedido_id, acessos[0].comunidade.id))
    linha = cur.fetchone()
    if linha is None or not all(a.pode_agir_na_conta(linha["dono_id"]) for a in acessos):
        raise ErroRegra(MSG_PEDIDO_NAO_ENCONTRADO, status.HTTP_404_NOT_FOUND)
    if linha["situacao"] != "Pendente":
        raise ErroRegra(MSG_JA_RESPONDIDO, status.HTTP_409_CONFLICT)
    return linha


# ---------- pedido → empréstimo (FORA DA ESPEC: facilidade de uso, 22/12; revisão: aprovar já empresta) ----------


class EmprestimoDoPedido(BaseModel):
    """Corpo (opcional) da aprovação e do `POST /pedidos/{id}/emprestimo`: o do `POST /emprestimos`
    sem objeto e sem contato (vêm do pedido). Campos `Any` para as mensagens da espec; campo
    desconhecido = "Dados inválidos"."""

    model_config = ConfigDict(extra="forbid")

    prazo_dias: Any = None  # ausente ou nulo = os dias do pedido
    data_emprestimo: Any = None  # RN15: vazio = hoje
    observacao: Any = None


def _emprestar_a_quem_pediu(
    cur, pedido: dict, dados: EmprestimoDoPedido, acesso: Acesso, hoje: date, avisar_quem_pegou: bool
) -> tuple[dict, bool]:
    """Miolo comum da aprovação e do registrar: confere se quem pediu ainda participa (409), usa o
    contato do dono já ligado à conta de quem pediu ou cria um (nome = apelido efetivo, sem telefone e
    sem e-mail, D82), grava o empréstimo com `gravar_emprestimo` (422 com as regras do
    `POST /emprestimos`) e liga o empréstimo ao pedido. Devolve (empréstimo, contato_criado).
    Qualquer recusa desfaz tudo pelo rollback do get_conexao, inclusive o contato criado."""
    comunidade_id = acesso.comunidade.id
    participa = sql.SQL("SELECT {} AS ok FROM pedido_emprestimo p WHERE p.id = %s").format(_aprovada("p.conta_id"))
    cur.execute(participa, (comunidade_id, pedido["id"]))
    if not cur.fetchone()["ok"]:
        raise ErroRegra(MSG_SOLICITANTE_SAIU, status.HTTP_409_CONFLICT)
    dono_id, quem_pediu = pedido["dono_id"], pedido["conta_id"]
    cur.execute(  # no máximo um, pelo índice contato_ligacao_unica_comunidade
        "SELECT id FROM contato WHERE comunidade_id = %s AND conta_id = %s AND conta_ligada_id = %s",
        (comunidade_id, dono_id, quem_pediu),
    )
    contato = cur.fetchone()
    contato_criado = contato is None
    if contato_criado:
        # Só o nome (apelido efetivo; sem nome completo, o username): dados da conta não passam ao
        # dono (D82). O gatilho espelhar_ligacao dá a quem pediu o acesso a "Peguei emprestado".
        # RN152: avisar_whatsapp desmarcado (contato ligado: os avisos vão para a conta, se ela quiser).
        cur.execute(
            "INSERT INTO contato (conta_id, nome, conta_ligada_id, avisar_whatsapp)"
            " SELECT %s, left(coalesce(apelido_efetivo(c.id), c.username), 100), c.id, false FROM conta c WHERE c.id = %s"
            " RETURNING id",
            (dono_id, quem_pediu),
        )
        contato = cur.fetchone()
    novo = NovoEmprestimo(
        objeto_id=pedido["objeto_id"],
        contato_id=contato["id"],
        data_emprestimo=dados.data_emprestimo,
        prazo_dias=pedido["dias"] if dados.prazo_dias is None else dados.prazo_dias,
        observacao=dados.observacao,
    )
    emprestimo = gravar_emprestimo(cur, novo, acesso, hoje, avisar_quem_pegou)
    cur.execute("UPDATE pedido_emprestimo SET emprestimo_id = %s WHERE id = %s", (emprestimo["id"], pedido["id"]))
    return emprestimo, contato_criado


@router.post("/pedidos/{pedido_id}/aprovacao")
def aprovar_pedido(
    pedido_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("emprestimos", "cadastrar"))],
    acesso_objetos: Annotated[Acesso, Depends(exigir_permissao("objetos", "editar"))],
    conexao: Banco,
    agora: Agora,
    dados: EmprestimoDoPedido | None = None,
) -> dict:
    """Aprova e já registra o empréstimo para quem pediu, na mesma transação (revisão de 22/12).

    Permissões: as duas marcas, `objetos.editar` (responder pedidos, como a recusa) e
    `emprestimos.cadastrar` (o empréstimo criado). São duas dependências; o FastAPI reaproveita
    conta, comunidade e conexão entre elas. O empréstimo é gravado com o acesso de `emprestimos`, e o
    pedido precisa estar ao alcance dos dois acessos (senão 404, como pedido de outra conta).
    Ordem: 403 → 404 → 409 "Este pedido já foi respondido" → 409 quem pediu saiu → 422 do
    empréstimo. Em qualquer recusa o pedido continua Pendente e nada fica gravado. Não mexe nos
    outros pedidos Pendentes do objeto (não dá para aprová-los enquanto ele estiver emprestado)."""
    dados = dados or EmprestimoDoPedido()
    hoje = hoje_brasilia(agora)
    with conexao.cursor() as cur:
        pedido = _pedido_pendente(cur, pedido_id, acesso, acesso_objetos)
        emprestimo, contato_criado = _emprestar_a_quem_pediu(cur, pedido, dados, acesso, hoje, avisar_quem_pegou=False)
        cur.execute(
            "UPDATE pedido_emprestimo SET situacao = 'Aprovado', respondido_em = now() WHERE id = %s"
            " RETURNING situacao::text AS situacao, respondido_em",
            (pedido_id,),
        )
        respondido = cur.fetchone()
        avisos_whatsapp.pedido_respondido(cur, pedido_id, hoje)
    return {**_pedido_json({**pedido, **respondido, "emprestimo_ativo": emprestimo["id"]}), "contato_criado": contato_criado}


@router.post("/pedidos/{pedido_id}/emprestimo", status_code=status.HTTP_201_CREATED)
def registrar_emprestimo_do_pedido(
    pedido_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("emprestimos", "cadastrar"))],
    conexao: Banco,
    agora: Agora,
    dados: EmprestimoDoPedido | None = None,
) -> dict:
    """Registra o empréstimo de um pedido Aprovado sem empréstimo (não cancelado): pedidos aprovados
    antes de a aprovação criar o empréstimo, ou com o empréstimo cancelado. Mesmo miolo da aprovação
    (`_emprestar_a_quem_pediu`). Ordem: 404 → 409 (não aprovado, já virou empréstimo, quem pediu saiu)
    → 422 do empréstimo."""
    dados = dados or EmprestimoDoPedido()
    hoje = hoje_brasilia(agora)
    with conexao.cursor() as cur:
        cur.execute(_PEDIDO_COM_OBJETO, (pedido_id, acesso.comunidade.id))  # trava o pedido: um registro por vez
        pedido = cur.fetchone()
        if pedido is None or not acesso.pode_agir_na_conta(pedido["dono_id"]):
            raise ErroRegra(MSG_PEDIDO_NAO_ENCONTRADO, status.HTTP_404_NOT_FOUND)
        if pedido["situacao"] != "Aprovado":
            raise ErroRegra(MSG_SO_APROVADO_VIRA_EMPRESTIMO, status.HTTP_409_CONFLICT)
        if pedido["emprestimo_ativo"] is not None:
            raise ErroRegra(MSG_JA_VIROU_EMPRESTIMO, status.HTTP_409_CONFLICT)
        emprestimo, contato_criado = _emprestar_a_quem_pediu(cur, pedido, dados, acesso, hoje, avisar_quem_pegou=True)
    return {"emprestimo": emprestimo, "contato_criado": contato_criado}
