"""Objetos: HU02 (cadastrar), HU03 (consultar), HU04 (editar), HU05 (excluir), HU14 (histórico)."""

import unicodedata
from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile, status
from psycopg2 import sql
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel

from app.db import get_conexao
from app.nucleo.imagens import TAMANHO_MAXIMO_FOTO, tratar_foto
from app.nucleo.datas import Situacao, fmt, hoje_brasilia, houve_atraso, situacao, tempo_emprestado
from app.nucleo.validacoes import CATEGORIAS, texto, validar_objeto
from app.seguranca import Acesso, exigir_permissao
from app.servicos import (
    CONTATO_REMOVIDO,
    SQL_OBJETOS_COM_STATUS,
    consulta,
    ErroRegra,
    confs_das_contas,
    datas_de,
    momento_atual,
    objeto_com_status,
    recusar_se,
    situacoes_de_objeto,
    textos_livres,
)

router = APIRouter(prefix="/objetos", tags=["objetos"])

MSG_NAO_ENCONTRADO = "Objeto não encontrado"  # LACUNA: a espec não define (outra conta = inexistente, RN03)
MSG_EMPRESTADO = "Este objeto está emprestado e não pode ser excluído"  # RN09, HU05
MSG_HISTORICO_VAZIO = "Este objeto ainda não foi emprestado"  # HU14
MSG_SEM_FOTO = "Foto não encontrada"  # LACUNA (RN79): a espec não define; GET da foto de objeto sem foto
# LACUNA (HU03): mensagens de lista vazia e de busca sem resultado não definidas (textos do protótipo).
MSG_LISTA_VAZIA = "Nenhum objeto cadastrado"
MSG_BUSCA_VAZIA = "Nenhum objeto encontrado para a busca e o filtro escolhidos"

Agora = Annotated[datetime, Depends(momento_atual)]
Banco = Annotated[Conexao, Depends(get_conexao)]


class DadosObjeto(BaseModel):
    """Campos livres na entrada: as regras (RN06–RN08) são conferidas com as mensagens da espec."""

    nome: Any = None
    categoria: Any = None
    estado_conservacao: Any = None
    observacao: Any = None  # detalhes técnicos, opcional (até 500)


def _normalizar(t: str) -> str:
    """Para a busca: minúsculas e sem acentos."""
    return "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")


def _buscar(cur, objeto_id: UUID, acesso: Acesso) -> dict:
    """Objeto ao alcance de quem pede; de outra conta ou de outra comunidade = inexistente (RN03, RN99)."""
    cur.execute(
        "SELECT id, conta_id, nome, categoria, estado_conservacao FROM objeto WHERE id = %s AND comunidade_id = %s",
        (objeto_id, acesso.comunidade.id),
    )
    linha = cur.fetchone()
    if linha is None or not acesso.pode_agir_na_conta(linha["conta_id"]):
        raise ErroRegra(MSG_NAO_ENCONTRADO, status.HTTP_404_NOT_FOUND)
    return linha


def _com_status(cur, objeto_id: UUID, hoje: date, acesso: Acesso) -> dict:
    cur.execute(consulta(SQL_OBJETOS_COM_STATUS, "o.id = %s AND o.comunidade_id = %s"), (objeto_id, acesso.comunidade.id))
    linha = cur.fetchone()
    conf = confs_das_contas(cur, [linha["conta_id"]], acesso.comunidade.id)[linha["conta_id"]]
    return objeto_com_status(linha, hoje, conf)


@router.get("")
def listar(
    acesso: Annotated[Acesso, Depends(exigir_permissao("objetos", "consultar"))],
    conexao: Banco,
    agora: Agora,
    categoria: Annotated[str | None, Query(description="Filtro por categoria (HU03)")] = None,
    busca: Annotated[str | None, Query(max_length=100, description="Busca por nome — FORA DA ESPEC")] = None,
    situacao: Annotated[list[str] | None, Query(description="Disponível, Emprestado ou Extraviado (repetível)")] = None,
) -> dict:
    """HU03 — lista com status calculado (RN10), filtro por categoria e busca por nome.

    FORA DA ESPEC: a busca por nome foi pedida pelo dono depois da espec. LACUNA: é "contém",
    sem diferenciar maiúsculas nem acentos, e combina com o filtro de categoria (como no protótipo).
    """
    hoje = hoje_brasilia(agora)
    situacoes = situacoes_de_objeto(situacao)
    condicao, params = acesso.filtro_conta("o.conta_id")
    filtros = [condicao]
    if categoria:
        filtros.append(sql.SQL("o.categoria::text = %s"))
        params = (*params, categoria)
    pedido = consulta(SQL_OBJETOS_COM_STATUS, sql.SQL(" AND ").join(filtros), " ORDER BY lower(o.nome), o.criado_em")
    with conexao.cursor() as cur:
        cur.execute(pedido, params)
        linhas = cur.fetchall()
        confs = confs_das_contas(cur, (linha["conta_id"] for linha in linhas), acesso.comunidade.id)
    itens = [objeto_com_status(linha, hoje, confs[linha["conta_id"]]) for linha in linhas]
    if situacoes:
        itens = [item for item in itens if item["status"] in situacoes]
    termo = _normalizar(texto(busca))
    if termo:
        itens = [item for item in itens if termo in _normalizar(item["nome"])]
    mensagem = None
    if not itens:
        mensagem = MSG_BUSCA_VAZIA if (termo or categoria or situacoes) else MSG_LISTA_VAZIA
    return {"itens": itens, "mensagem": mensagem, "categorias": CATEGORIAS}


@router.post("", status_code=status.HTTP_201_CREATED)
def cadastrar(
    dados: DadosObjeto,
    acesso: Annotated[Acesso, Depends(exigir_permissao("objetos", "cadastrar"))],
    conexao: Banco,
    agora: Agora,
) -> dict:
    """HU02 — RN06, RN07, RN08. Começa "Disponível"."""
    recusar_se(validar_objeto(dados.nome, dados.categoria, dados.estado_conservacao, dados.observacao))
    with conexao.cursor() as cur:
        cur.execute(
            "INSERT INTO objeto (conta_id, nome, categoria, estado_conservacao, observacao)"
            " VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (acesso.conta_alvo, texto(dados.nome), dados.categoria, dados.estado_conservacao, texto(dados.observacao) or None),
        )
        return _com_status(cur, cur.fetchone()["id"], hoje_brasilia(agora), acesso)


@router.get("/{objeto_id}")
def detalhar(
    objeto_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("objetos", "consultar"))],
    conexao: Banco,
    agora: Agora,
) -> dict:
    with conexao.cursor() as cur:
        _buscar(cur, objeto_id, acesso)
        return _com_status(cur, objeto_id, hoje_brasilia(agora), acesso)


@router.put("/{objeto_id}")
def editar(
    objeto_id: UUID,
    dados: DadosObjeto,
    acesso: Annotated[Acesso, Depends(exigir_permissao("objetos", "editar"))],
    conexao: Banco,
    agora: Agora,
) -> dict:
    """HU04 — mesmas regras do cadastro. O estado de saída gravado nos empréstimos não muda (RN19)."""
    with conexao.cursor() as cur:
        _buscar(cur, objeto_id, acesso)
        recusar_se(validar_objeto(dados.nome, dados.categoria, dados.estado_conservacao, dados.observacao))
        cur.execute(
            "UPDATE objeto SET nome = %s, categoria = %s, estado_conservacao = %s, observacao = %s, atualizado_em = now()"
            " WHERE id = %s",
            (texto(dados.nome), dados.categoria, dados.estado_conservacao, texto(dados.observacao) or None, objeto_id),
        )
        return _com_status(cur, objeto_id, hoje_brasilia(agora), acesso)


@router.delete("/{objeto_id}", status_code=status.HTTP_204_NO_CONTENT)
def excluir(
    objeto_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("objetos", "excluir"))],
    conexao: Banco,
) -> None:
    """HU05 — bloqueada com empréstimo em aberto (RN09); o histórico sai junto (RN56).

    LACUNA (HU05): o texto da confirmação fica na tela; o protótipo usa
    'Excluir o objeto "<nome>"? O histórico de empréstimos dele também será excluído.'
    """
    with conexao.cursor() as cur:
        _buscar(cur, objeto_id, acesso)
        cur.execute("SELECT id FROM objeto WHERE id = %s FOR UPDATE", (objeto_id,))
        cur.execute("SELECT 1 FROM emprestimo WHERE objeto_id = %s AND encerramento IS NULL AND cancelado_em IS NULL", (objeto_id,))
        if cur.fetchone():
            raise ErroRegra(MSG_EMPRESTADO, status.HTTP_409_CONFLICT)
        cur.execute("DELETE FROM objeto WHERE id = %s", (objeto_id,))


# ---------- RN79: foto do objeto ----------


@router.put("/{objeto_id}/foto")
def enviar_foto(
    objeto_id: UUID,
    foto: Annotated[UploadFile, File(description="JPEG, PNG ou WebP, até 5 MB")],
    acesso: Annotated[Acesso, Depends(exigir_permissao("objetos", "editar"))],
    conexao: Banco,
    agora: Agora,
) -> dict:
    """RN79 — grava (ou troca) a foto do objeto, já tratada: WebP, até 1024 px, sem metadados."""
    with conexao.cursor() as cur:
        _buscar(cur, objeto_id, acesso)
        tratada = tratar_foto(foto.file.read(TAMANHO_MAXIMO_FOTO + 1))  # lê só o necessário para recusar
        cur.execute(
            "INSERT INTO objeto_foto (objeto_id, conteudo, largura, altura) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (objeto_id) DO UPDATE SET conteudo = EXCLUDED.conteudo, largura = EXCLUDED.largura,"
            " altura = EXCLUDED.altura, atualizada_em = clock_timestamp()",
            (objeto_id, tratada.conteudo, tratada.largura, tratada.altura),
        )
        return _com_status(cur, objeto_id, hoje_brasilia(agora), acesso)


@router.delete("/{objeto_id}/foto", status_code=status.HTTP_204_NO_CONTENT)
def remover_foto(
    objeto_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("objetos", "editar"))],
    conexao: Banco,
) -> None:
    """RN79 — remove a foto; sem foto, não é erro."""
    with conexao.cursor() as cur:
        _buscar(cur, objeto_id, acesso)
        cur.execute("DELETE FROM objeto_foto WHERE objeto_id = %s", (objeto_id,))


@router.get("/{objeto_id}/foto", response_class=Response)
def ver_foto(
    objeto_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("objetos", "consultar"))],
    conexao: Banco,
) -> Response:
    """RN79 — a foto em WebP, só para quem vê o objeto (a separação por conta vem do objeto)."""
    with conexao.cursor() as cur:
        _buscar(cur, objeto_id, acesso)
        cur.execute("SELECT conteudo FROM objeto_foto WHERE objeto_id = %s", (objeto_id,))
        linha = cur.fetchone()
    if linha is None:
        raise ErroRegra(MSG_SEM_FOTO, status.HTTP_404_NOT_FOUND)
    # no-store: a URL não muda com a versão, e o navegador não separa o cache por login. O frontend
    # guarda a foto na memória da sessão (util/fotos.ts), por id + foto_atualizada_em.
    return Response(bytes(linha["conteudo"]), media_type="image/webp", headers={"Cache-Control": "private, no-store"})


@router.get("/{objeto_id}/historico")
def historico(
    objeto_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("objetos", "consultar"))],
    conexao: Banco,
    agora: Agora,
) -> dict:
    """HU14 — RN50 a RN55: todos os empréstimos do objeto, do mais recente para o mais antigo."""
    hoje = hoje_brasilia(agora)
    with conexao.cursor() as cur:
        objeto = _buscar(cur, objeto_id, acesso)
        conf = confs_das_contas(cur, [objeto["conta_id"]], acesso.comunidade.id)[objeto["conta_id"]]
        cur.execute(
            "SELECT e.*, nome_exibido_contato(c.nome, c.conta_ligada_id) AS contato_nome,"  # RN142
            " EXISTS (SELECT 1 FROM emprestimo_foto_devolucao fd WHERE fd.emprestimo_id = e.id) AS tem_foto_devolucao"
            " FROM emprestimo e LEFT JOIN contato c ON c.id = e.contato_id"
            " WHERE e.objeto_id = %s ORDER BY e.data_emprestimo DESC, e.criado_em DESC",
            (objeto_id,),
        )
        emprestimos = cur.fetchall()
        cur.execute(
            "SELECT r.* FROM renovacao r JOIN emprestimo e ON e.id = r.emprestimo_id"
            " WHERE e.objeto_id = %s ORDER BY r.data_renovacao, r.id",
            (objeto_id,),
        )
        renovacoes: dict[UUID, list[dict]] = {}
        for r in cur.fetchall():
            renovacoes.setdefault(r["emprestimo_id"], []).append(r)

    itens = []
    for linha in emprestimos:
        emp = datas_de(linha)
        sit = situacao(emp, hoje, conf)
        # LACUNA (RN51): "data de encerramento" de não devolvido não definida; usa-se a data em que
        # deveria ter sido devolvido (RN52), como no protótipo.
        encerramento = linha["data_devolucao"] or linha["data_prevista_devolucao"]
        itens.append(
            {
                "id": linha["id"],
                "contato": linha["contato_nome"] or CONTATO_REMOVIDO,  # RN54
                "data_emprestimo": linha["data_emprestimo"],
                "data_limite": linha["data_limite"],  # data limite final (com renovações)
                "data_encerramento": encerramento,
                "cancelado_em": linha["cancelado_em"],
                "situacao": sit.value,
                "tempo_emprestado": tempo_emprestado(emp, hoje),  # RN52, em dias
                "houve_atraso": houve_atraso(emp, hoje, conf),  # RN53
                "estado_saida": linha["estado_conservacao_saida"],
                "estado_retorno": linha["estado_conservacao_retorno"],
                "solicitada_pelo_dono": linha["solicitada_pelo_dono"],
                "renovacoes": [
                    {
                        "data_renovacao": r["data_renovacao"],
                        "dias_adicionais": r["dias_adicionais"],
                        "data_limite_anterior": r["data_limite_anterior"],
                        "data_limite_nova": r["data_limite_nova"],
                        "texto": f"{fmt(r['data_renovacao'])}: +{r['dias_adicionais']} "
                        f"({fmt(r['data_limite_anterior'])} → {fmt(r['data_limite_nova'])})",
                    }
                    for r in renovacoes.get(linha["id"], [])
                ],
                **textos_livres(linha),  # RN55
                "aberto": sit in (Situacao.ATIVO, Situacao.ATRASADO),
                "tem_foto_devolucao": linha["tem_foto_devolucao"],
            }
        )
    return {
        "objeto": {"id": objeto["id"], "nome": objeto["nome"]},
        "itens": itens,
        "mensagem": None if itens else MSG_HISTORICO_VAZIO,
    }
