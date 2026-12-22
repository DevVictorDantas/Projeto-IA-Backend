"""Empréstimos: HU08 (registrar), HU09 (renovar), HU10 (devolução), HU11 (não devolução),
HU12 (listar e filtrar) e HU17 (cancelar registro feito por engano)."""

from datetime import date, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

import psycopg2
from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from psycopg2 import sql
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel, ValidationError

from app.db import get_conexao
from app.nucleo.imagens import TAMANHO_MAXIMO_FOTO, tratar_foto
from app.nucleo.datas import (
    DatasEmprestimo,
    PontosFacultativos,
    Situacao,
    SituacaoFiltro,
    dias_atraso_devolucao,
    fmt,
    hoje_brasilia,
    situacao,
    situacao_filtro,
    texto_prazo,
    vencimento_efetivo,
)
from app.nucleo.validacoes import (
    ContextoEmprestimo,
    cabe_no_calendario,
    inteiro_minimo_1,
    ler_data,
    texto,
    validar_devolucao,
    validar_emprestimo,
    validar_nao_devolucao,
    validar_observacao,
    validar_renovacao,
)
from app.seguranca import Acesso, exigir_permissao
from app.whatsapp import avisos as avisos_whatsapp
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
    texto_prazo_lista,
    textos_livres,
)

router = APIRouter(prefix="/emprestimos", tags=["empréstimos"])

# LACUNAs: mensagens que a espec não define (textos do protótipo quando ele tem).
MSG_NAO_ENCONTRADO = "Empréstimo não encontrado"
MSG_OBJETO_NAO_ENCONTRADO = "Objeto não encontrado"
MSG_CONTATO_NAO_ENCONTRADO = "Contato não encontrado"
MSG_CONTAS_DIFERENTES = "O objeto e o contato precisam ser da mesma conta"  # RN73
MSG_DEVOLUCAO_ENCERRADO = "Só um empréstimo em aberto pode ter devolução registrada"  # RN32
MSG_NAO_DEVOLUCAO_ENCERRADO = "Só um empréstimo em aberto pode ser registrado como não devolvido"  # RN38
MSG_OBSERVACAO_ENCERRADO = "Só é possível editar a observação de um empréstimo em aberto"  # RN21
MSG_FILTRO_INVALIDO = "Situação inválida: use Vigente, Atrasado, Encerrado ou Cancelado"
MSG_JA_CANCELADO = "Este empréstimo já foi cancelado"
MSG_LISTA_VAZIA = "Nenhum empréstimo encontrado para os filtros selecionados"  # RN43, seção 9

Agora = Annotated[datetime, Depends(momento_atual)]
Banco = Annotated[Conexao, Depends(get_conexao)]

SQL_EMPRESTIMOS = """
    SELECT e.*, o.nome AS objeto_nome, o.categoria AS objeto_categoria, o.observacao AS objeto_observacao,
           fo.atualizada_em AS foto_atualizada_em,
           nome_exibido_contato(c.nome, c.conta_ligada_id) AS contato_nome,  -- RN142
           c.nome AS contato_nome_cadastrado, nome_completo_ligado(c.conta_ligada_id) AS contato_nome_completo,
           av.data_devolucao AS aviso_data, av.comentario AS aviso_comentario, av.informado_em AS aviso_informado_em,
           av.recusado_em AS aviso_recusado_em, ai.username AS aviso_username,
           fd.emprestimo_id IS NOT NULL AS tem_foto_devolucao
    FROM emprestimo e
    JOIN objeto o ON o.id = e.objeto_id
    LEFT JOIN objeto_foto fo ON fo.objeto_id = o.id
    LEFT JOIN aviso_devolucao av ON av.emprestimo_id = e.id
    LEFT JOIN conta ai ON ai.id = av.informado_por
    LEFT JOIN emprestimo_foto_devolucao fd ON fd.emprestimo_id = e.id
    LEFT JOIN contato c ON c.id = e.contato_id
    WHERE {filtro}
"""


# ---------- entrada (campos livres: as regras são conferidas com as mensagens da espec) ----------


class NovoEmprestimo(BaseModel):
    objeto_id: Any = None
    contato_id: Any = None
    data_emprestimo: Any = None  # RN15: vazio = hoje
    prazo_dias: Any = None
    observacao: Any = None


class AlteracaoEmprestimo(BaseModel):
    observacao: Any = None  # RN21


class Renovacao(BaseModel):
    dias_adicionais: Any = None


class Devolucao(BaseModel):
    data_devolucao: Any = None  # RN34: vazio = hoje
    estado_conservacao_retorno: Any = None
    solicitada_pelo_dono: bool = False
    justificativa: Any = None


async def _entrada_devolucao(request: Request) -> tuple[Devolucao, bytes | None]:
    """Corpo da devolução: JSON (como sempre) ou multipart com os mesmos campos e a foto opcional
    da devolução (amigo que não usa o sistema). Formato errado vira 422 "Dados inválidos"."""
    foto = None
    if request.headers.get("content-type", "").startswith("multipart/form-data"):
        form = await request.form()
        arquivo = form.get("foto")
        if arquivo is not None and not isinstance(arquivo, str):
            foto = await arquivo.read(TAMANHO_MAXIMO_FOTO + 1)  # lê só o necessário para recusar
        dados: Any = {campo: form.get(campo) for campo in ("data_devolucao", "estado_conservacao_retorno", "justificativa")}
        dados["solicitada_pelo_dono"] = str(form.get("solicitada_pelo_dono") or "").lower() in ("true", "1", "on", "sim")
    else:
        try:
            dados = await request.json()
        except ValueError:
            dados = None
    try:
        return Devolucao.model_validate(dados), foto
    except ValidationError as erro:
        raise RequestValidationError([{**e, "loc": ("body", *e["loc"])} for e in erro.errors()]) from erro


class NaoDevolucao(BaseModel):
    data_prevista_devolucao: Any = None  # RN39: vazio = data limite atual
    motivo: Any = None


# ---------- saída ----------


def _item(linha: dict, hoje: date, conf: PontosFacultativos) -> dict:
    emp = datas_de(linha)
    sit = situacao(emp, hoje, conf)
    cancelado = sit is Situacao.CANCELADO
    aberto = sit in (Situacao.ATIVO, Situacao.ATRASADO)
    aviso_pendente = aberto and linha["aviso_data"] is not None and linha["aviso_recusado_em"] is None
    objeto, contato = linha["objeto_nome"], linha["contato_nome"] or CONTATO_REMOVIDO
    return {
        "id": linha["id"],
        "conta_id": linha["conta_id"],
        "objeto": {
            "id": linha["objeto_id"],
            "nome": objeto,
            "categoria": linha["objeto_categoria"],
            "foto_atualizada_em": linha["foto_atualizada_em"],  # RN79, RN80
        },
        # RN54, RN142: nome = o exibido; nome_cadastrado = o digitado pelo dono; nome_completo = o da conta ligada
        "contato": {
            "id": linha["contato_id"],
            "nome": contato,
            "nome_cadastrado": linha["contato_nome_cadastrado"],
            "nome_completo": linha["contato_nome_completo"],
        },
        "data_emprestimo": linha["data_emprestimo"],
        "prazo_dias": linha["prazo_dias"],
        "data_limite": linha["data_limite"],
        "vencimento_efetivo": vencimento_efetivo(emp.data_limite, conf) if aberto else None,  # RN26
        "situacao": sit.value,  # Ativo, Atrasado, Devolvido, Não devolvido, Cancelado
        "situacao_filtro": situacao_filtro(sit).value,  # RN42
        "texto_prazo": texto_prazo(emp, hoje, conf) if aberto else None,  # RN23, RN28
        "texto_lista": texto_prazo_lista(emp, hoje, conf, linha["cancelado_em"]),
        "cancelado_em": linha["cancelado_em"],
        "estado_saida": linha["estado_conservacao_saida"],  # RN19
        "estado_retorno": linha["estado_conservacao_retorno"],
        "data_devolucao": linha["data_devolucao"],
        "dias_atraso_devolucao": linha["dias_atraso_devolucao"],  # RN36
        "solicitada_pelo_dono": linha["solicitada_pelo_dono"],
        "data_prevista_devolucao": linha["data_prevista_devolucao"],
        **textos_livres(linha),  # RN55
        "acoes": {
            "renovar": sit is Situacao.ATIVO,  # RN29
            "registrar_devolucao": aberto,  # RN32
            "registrar_nao_devolucao": aberto,  # RN38
            "editar_observacao": aberto,  # RN21
            "confirmar_devolucao": aviso_pendente,  # devolução informada por quem pegou emprestado
            "recusar_aviso": aviso_pendente,
            "cancelar": not cancelado,  # pode cancelar em aberto ou encerrado
        },
        "aviso_devolucao": (
            {
                "data_devolucao": linha["aviso_data"],
                "comentario": linha["aviso_comentario"],
                "informado_em": linha["aviso_informado_em"],
                "username": linha["aviso_username"],
            }
            if aviso_pendente else None
        ),
        "tem_foto_devolucao": linha["tem_foto_devolucao"],
        "aviso_renovacao": "Empréstimos atrasados não podem ser renovados" if sit is Situacao.ATRASADO else None,
        "confirmacao_cancelamento": (
            f"Cancelar o empréstimo de {objeto} para {contato}? Ele continua no histórico do objeto, marcado como"
            " cancelado, e deixa de contar para o status do objeto, os prazos e o painel."
        ),
    }


def _uuid(valor: Any) -> UUID | None:
    if isinstance(valor, UUID):
        return valor
    try:
        return UUID(str(valor)) if valor not in (None, "") else None
    except ValueError:
        return None


def _conf(cur, conta_id: UUID, comunidade_id: UUID) -> PontosFacultativos:
    """Calendário da conta na comunidade do pedido (RN57, RN78, RN97)."""
    return confs_das_contas(cur, [conta_id], comunidade_id)[conta_id]


def _buscar(cur, emprestimo_id: UUID, acesso: Acesso, travar: bool = False) -> dict:
    """Empréstimo ao alcance de quem pede; outra conta ou outra comunidade = inexistente (RN03, RN99)."""
    cur.execute(
        consulta(SQL_EMPRESTIMOS, "e.id = %s AND e.comunidade_id = %s", " FOR UPDATE OF e" if travar else ""),
        (emprestimo_id, acesso.comunidade.id),
    )
    linha = cur.fetchone()
    if linha is None or not acesso.pode_agir_na_conta(linha["conta_id"]):
        raise ErroRegra(MSG_NAO_ENCONTRADO, status.HTTP_404_NOT_FOUND)
    return linha


def _recarregar(cur, emprestimo_id: UUID, hoje: date, comunidade_id: UUID) -> dict:
    cur.execute(consulta(SQL_EMPRESTIMOS, "e.id = %s AND e.comunidade_id = %s"), (emprestimo_id, comunidade_id))
    linha = cur.fetchone()
    return _item(linha, hoje, _conf(cur, linha["conta_id"], comunidade_id))


def _contato_tem_atraso(cur, contato_id: UUID, hoje: date, conf: PontosFacultativos) -> bool:
    """RN20 — algum empréstimo em aberto do contato está atrasado? (O contato é de uma comunidade só:
    o atraso com um contato de mesmo nome em outra comunidade não conta.)"""
    cur.execute(
        "SELECT data_emprestimo, data_limite, encerramento FROM emprestimo"
        " WHERE contato_id = %s AND encerramento IS NULL AND cancelado_em IS NULL",
        (contato_id,),
    )
    return any(situacao(datas_de(e), hoje, conf) is Situacao.ATRASADO for e in cur.fetchall())


# ---------- HU12 — listar e filtrar ----------


@router.get("")
def listar(
    acesso: Annotated[Acesso, Depends(exigir_permissao("emprestimos", "consultar"))],
    conexao: Banco,
    agora: Agora,
    situacao_: Annotated[
        list[str] | None,
        Query(alias="situacao", description="Vigente, Atrasado, Encerrado, Cancelado (sem filtro ou vazio: os três primeiros)"),
    ] = None,
) -> dict:
    """RN42, RN43 — abre com Vigente e Atrasado, ordenada pela data limite mais próxima."""
    # FORA DA ESPEC (decisão do dono, substitui a RN43 "abre filtrada por Vigente e Atrasado"): sem
    # filtro, ou com "?situacao=" vazio, a lista traz Vigente, Atrasado e Encerrado. Cancelado só
    # aparece quando o filtro "Cancelado" é pedido.
    validos = [s.value for s in SituacaoFiltro]
    padrao = [s for s in validos if s != SituacaoFiltro.CANCELADO.value]
    filtros = [f for f in (situacao_ or []) if f] or padrao
    if any(f not in validos for f in filtros):
        raise ErroRegra(MSG_FILTRO_INVALIDO)
    hoje = hoje_brasilia(agora)
    condicao, params = acesso.filtro_conta("e.conta_id")
    with conexao.cursor() as cur:
        cur.execute(consulta(SQL_EMPRESTIMOS, condicao, " ORDER BY e.data_limite, e.criado_em"), params)
        linhas = cur.fetchall()
        confs = confs_das_contas(cur, (linha["conta_id"] for linha in linhas), acesso.comunidade.id)
    itens = [_item(linha, hoje, confs[linha["conta_id"]]) for linha in linhas]
    itens = [i for i in itens if i["situacao_filtro"] in filtros]
    return {"filtros": filtros, "itens": itens, "mensagem": None if itens else MSG_LISTA_VAZIA}


# ---------- HU08 — registrar ----------


@router.get("/opcoes")
def opcoes(
    acesso: Annotated[Acesso, Depends(exigir_permissao("emprestimos", "cadastrar"))], conexao: Banco, agora: Agora
) -> dict:
    """Dados da tela de novo empréstimo: objetos disponíveis (RN14) e contatos, com o aviso da RN20.

    Objeto emprestado ou extraviado não aparece na lista (seção 9). O contato com atraso aparece,
    mas com a mensagem que impede salvar (HU08).
    """
    hoje = hoje_brasilia(agora)
    condicao_o, params_o = acesso.filtro_conta("o.conta_id")
    condicao_c, params_c = acesso.filtro_conta("conta_id")
    with conexao.cursor() as cur:
        cur.execute(consulta(SQL_OBJETOS_COM_STATUS, condicao_o, " ORDER BY lower(o.nome)"), params_o)
        linhas_o = cur.fetchall()
        cur.execute(  # RN142: nome exibido, e a ordem por ele
            sql.SQL(
                "SELECT id, conta_id, nome_exibido_contato(nome, conta_ligada_id) AS nome FROM contato WHERE {}"
                " ORDER BY lower(nome_exibido_contato(nome, conta_ligada_id)), id"
            ).format(condicao_c),
            params_c,
        )
        linhas_c = cur.fetchall()
        confs = confs_das_contas(
            cur, [*(o["conta_id"] for o in linhas_o), *(c["conta_id"] for c in linhas_c)], acesso.comunidade.id
        )
        objetos = [objeto_com_status(o, hoje, confs[o["conta_id"]]) for o in linhas_o]
        contatos = []
        for c in linhas_c:
            atrasado = _contato_tem_atraso(cur, c["id"], hoje, confs[c["conta_id"]])
            contatos.append(
                {
                    **c,
                    "bloqueado": atrasado,
                    "mensagem": f"{c['nome']} tem empréstimo atrasado e não pode receber novos empréstimos"
                    if atrasado
                    else None,
                }
            )
    disponiveis = [
        {"id": o["id"], "conta_id": o["conta_id"], "nome": o["nome"], "estado_conservacao": o["estado_conservacao"]}
        for o in objetos
        if o["status"] == "Disponível"
    ]
    return {
        "hoje": hoje,  # RN15: valor inicial da data do empréstimo
        "objetos": disponiveis,
        # LACUNA (HU08): texto do protótipo quando não há objeto disponível.
        "mensagem_objetos": None if disponiveis else "Nenhum objeto disponível para empréstimo.",
        "contatos": contatos,
    }


@router.get("/previa")
def previa(
    acesso: Annotated[Acesso, Depends(exigir_permissao("emprestimos", "cadastrar"))],
    conexao: Banco,
    agora: Agora,
    prazo_dias: str,
    data_emprestimo: str | None = None,
) -> dict:
    """RN23 — "Data limite: 17/11/2026 — faltam 15 dias", mostrada enquanto o prazo é digitado."""
    hoje = hoje_brasilia(agora)
    inicio = ler_data(data_emprestimo) if data_emprestimo else hoje
    prazo = inteiro_minimo_1(prazo_dias)
    if inicio is None or prazo is None or not cabe_no_calendario(inicio, prazo):
        return {"data_limite": None, "texto": None}
    limite = inicio + timedelta(days=prazo)  # RN18
    with conexao.cursor() as cur:
        conf = _conf(cur, acesso.conta_alvo, acesso.comunidade.id)
    emp = DatasEmprestimo(data_emprestimo=inicio, data_limite=limite)
    return {"data_limite": limite, "texto": f"Data limite: {fmt(limite)} — {texto_prazo(emp, hoje, conf)}"}


@router.post("", status_code=status.HTTP_201_CREATED)
def registrar(
    dados: NovoEmprestimo,
    acesso: Annotated[Acesso, Depends(exigir_permissao("emprestimos", "cadastrar"))],
    conexao: Banco,
    agora: Agora,
) -> dict:
    """HU08 — RN13 a RN21, RN73."""
    hoje = hoje_brasilia(agora)
    with conexao.cursor() as cur:
        return gravar_emprestimo(cur, dados, acesso, hoje)


def gravar_emprestimo(
    cur, dados: NovoEmprestimo, acesso: Acesso, hoje: date, avisar_quem_pegou: bool = True
) -> dict:
    """Miolo do registrar (HU08 — RN13 a RN21, RN73), usado também pela aprovação do pedido e pelo
    `POST /pedidos/{id}/emprestimo`: confere objeto e contato, valida, grava, enfileira o aviso do
    WhatsApp e devolve o empréstimo. `avisar_quem_pegou=False` (aprovação do pedido): quem pegou não
    recebe o "registrou no Empresta Aí que te emprestou", porque já recebe o aviso da aprovação.
    Recusa com ErroRegra; quem chama depende do rollback da conexão (get_conexao) para nada ficar gravado."""
    objeto_id, contato_id = _uuid(dados.objeto_id), _uuid(dados.contato_id)
    data_emprestimo = hoje if dados.data_emprestimo in (None, "") else dados.data_emprestimo  # RN15
    objeto = None
    if objeto_id is not None:
        # trava o objeto: dois registros ao mesmo tempo não passam da RN05
        cur.execute(
            consulta(SQL_OBJETOS_COM_STATUS, "o.id = %s AND o.comunidade_id = %s", " FOR UPDATE OF o"),
            (objeto_id, acesso.comunidade.id),
        )
        linha = cur.fetchone()
        if linha is None or not acesso.pode_agir_na_conta(linha["conta_id"]):
            raise ErroRegra(MSG_OBJETO_NAO_ENCONTRADO, status.HTTP_404_NOT_FOUND)
        conf = _conf(cur, linha["conta_id"], acesso.comunidade.id)
        objeto = objeto_com_status(linha, hoje, conf)
    contato = None
    if contato_id is not None:
        cur.execute(  # FOR UPDATE: RN20 sem corrida
            "SELECT id, conta_id, nome_exibido_contato(nome, conta_ligada_id) AS nome FROM contato"
            " WHERE id = %s AND comunidade_id = %s FOR UPDATE",
            (contato_id, acesso.comunidade.id),
        )
        contato = cur.fetchone()
        if contato is None or not acesso.pode_agir_na_conta(contato["conta_id"]):
            raise ErroRegra(MSG_CONTATO_NAO_ENCONTRADO, status.HTTP_404_NOT_FOUND)
    if objeto and contato and objeto["conta_id"] != contato["conta_id"]:
        raise ErroRegra(MSG_CONTAS_DIFERENTES)  # RN73
    ultima_devolucao = None
    contato_atrasado = False
    if objeto:
        cur.execute(
            "SELECT max(data_devolucao) AS d FROM emprestimo WHERE objeto_id = %s AND encerramento = 'Devolvido'"
            " AND cancelado_em IS NULL",
            (objeto_id,),
        )
        ultima_devolucao = cur.fetchone()["d"]  # RN16
    if contato:
        conf_contato = _conf(cur, contato["conta_id"], acesso.comunidade.id)
        contato_atrasado = _contato_tem_atraso(cur, contato_id, hoje, conf_contato)  # RN20
    ctx = ContextoEmprestimo(
        hoje=hoje,
        status_objeto=objeto["status"] if objeto else None,
        contato_informado=contato is not None,
        contato_atrasado=contato_atrasado,
        nome_contato=contato["nome"] if contato else "",
        ultima_devolucao=ultima_devolucao,
    )
    recusar_se(validar_emprestimo(data_emprestimo, dados.prazo_dias, dados.observacao, ctx))
    inicio = ler_data(data_emprestimo)
    prazo = inteiro_minimo_1(dados.prazo_dias)
    try:
        cur.execute(
            "INSERT INTO emprestimo (conta_id, objeto_id, contato_id, data_emprestimo, prazo_dias, data_limite,"
            " estado_conservacao_saida, observacao) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (
                objeto["conta_id"],
                objeto_id,
                contato_id,
                inicio,
                prazo,
                inicio + timedelta(days=prazo),  # RN18
                objeto["estado_conservacao"],  # RN19: cópia no momento da saída
                texto(dados.observacao) or None,
            ),
        )
    except psycopg2.errors.UniqueViolation:
        raise ErroRegra("Este objeto não está disponível para empréstimo") from None  # RN05
    novo = cur.fetchone()["id"]
    avisos_whatsapp.emprestimo_registrado(cur, novo, avisar_quem_pegou)  # na mesma transação
    return _recarregar(cur, novo, hoje, acesso.comunidade.id)


# ---------- detalhe, observação e cancelamento ----------


@router.get("/{emprestimo_id}")
def detalhar(
    emprestimo_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("emprestimos", "consultar"))],
    conexao: Banco,
    agora: Agora,
) -> dict:
    hoje = hoje_brasilia(agora)
    with conexao.cursor() as cur:
        linha = _buscar(cur, emprestimo_id, acesso)
        item = _item(linha, hoje, _conf(cur, linha["conta_id"], acesso.comunidade.id))
        cur.execute(
            "SELECT data_renovacao, dias_adicionais, data_limite_anterior, data_limite_nova FROM renovacao"
            " WHERE emprestimo_id = %s ORDER BY data_renovacao, id",
            (emprestimo_id,),
        )
        item["renovacoes"] = cur.fetchall()  # RN31
    return item


@router.get("/{emprestimo_id}/avisos-whatsapp")
def avisos_whatsapp_do_emprestimo(
    emprestimo_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("emprestimos", "consultar"))],
    conexao: Banco,
) -> dict:
    """Avisos do WhatsApp enviados (ou na fila) sobre o empréstimo, mais novos primeiro, até 50.
    Mesmo alcance do detalhe; nunca devolve o telefone."""
    with conexao.cursor() as cur:
        _buscar(cur, emprestimo_id, acesso)
        cur.execute(
            "SELECT id, evento, papel, texto, situacao, criada_em, enviada_em, erro FROM mensagem_whatsapp"
            " WHERE emprestimo_id = %s AND direcao = 'saida' ORDER BY criada_em DESC, id DESC LIMIT 50",
            (emprestimo_id,),
        )
        return {"itens": cur.fetchall()}


@router.patch("/{emprestimo_id}")
def editar_observacao(
    emprestimo_id: UUID,
    dados: AlteracaoEmprestimo,
    acesso: Annotated[Acesso, Depends(exigir_permissao("emprestimos", "editar"))],
    conexao: Banco,
    agora: Agora,
) -> dict:
    """RN21 — a observação é editável enquanto o empréstimo estiver em aberto."""
    with conexao.cursor() as cur:
        linha = _buscar(cur, emprestimo_id, acesso, travar=True)
        if linha["encerramento"] is not None or linha["cancelado_em"] is not None:
            raise ErroRegra(MSG_OBSERVACAO_ENCERRADO, status.HTTP_409_CONFLICT)
        recusar_se(validar_observacao(dados.observacao))
        cur.execute("UPDATE emprestimo SET observacao = %s WHERE id = %s", (texto(dados.observacao) or None, emprestimo_id))
        return _recarregar(cur, emprestimo_id, hoje_brasilia(agora), acesso.comunidade.id)


@router.post("/{emprestimo_id}/cancelamento")
def cancelar(
    emprestimo_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("emprestimos", "excluir"))],
    conexao: Banco,
    agora: Agora,
) -> dict:
    """HU17 — cancela um empréstimo registrado por engano, em aberto ou encerrado. A confirmação fica
    na tela (texto em "confirmacao_cancelamento").

    Nada é apagado: o empréstimo fica salvo e só aparece no histórico do objeto e na lista com o
    filtro "Cancelado". Para todo o resto (status do objeto, bloqueio do contato, RN16, painel,
    "Peguei emprestado") ele deixa de existir. O estado de conservação do objeto não muda.
    """
    with conexao.cursor() as cur:
        linha = _buscar(cur, emprestimo_id, acesso, travar=True)
        if linha["cancelado_em"] is not None:
            raise ErroRegra(MSG_JA_CANCELADO, status.HTTP_409_CONFLICT)
        cur.execute(
            "UPDATE emprestimo SET cancelado_em = now(), cancelado_por = %s WHERE id = %s",
            (acesso.conta["id"], emprestimo_id),
        )
        avisos_whatsapp.emprestimo_cancelado(cur, emprestimo_id)
        return _recarregar(cur, emprestimo_id, hoje_brasilia(agora), acesso.comunidade.id)


# ---------- HU09 — renovar ----------


@router.post("/{emprestimo_id}/renovacoes")
def renovar(
    emprestimo_id: UUID,
    dados: Renovacao,
    acesso: Annotated[Acesso, Depends(exigir_permissao("emprestimos", "editar"))],
    conexao: Banco,
    agora: Agora,
) -> dict:
    """RN29 a RN31 — nova data limite = data limite atual + N, registrada no histórico."""
    hoje = hoje_brasilia(agora)
    with conexao.cursor() as cur:
        linha = _buscar(cur, emprestimo_id, acesso, travar=True)
        sit = situacao(datas_de(linha), hoje, _conf(cur, linha["conta_id"], acesso.comunidade.id))
        recusar_se(validar_renovacao(dados.dias_adicionais, sit, linha["data_limite"]))
        n = inteiro_minimo_1(dados.dias_adicionais)
        anterior = linha["data_limite"]
        nova = anterior + timedelta(days=n)
        cur.execute(
            "INSERT INTO renovacao (emprestimo_id, data_renovacao, dias_adicionais, data_limite_anterior,"
            " data_limite_nova) VALUES (%s, %s, %s, %s, %s)",
            (emprestimo_id, hoje, n, anterior, nova),
        )
        cur.execute("UPDATE emprestimo SET data_limite = %s WHERE id = %s", (nova, emprestimo_id))
        avisos_whatsapp.emprestimo_renovado(cur, emprestimo_id)
        return _recarregar(cur, emprestimo_id, hoje, acesso.comunidade.id)


# ---------- HU10 — devolução ----------


@router.post("/{emprestimo_id}/devolucao")
def registrar_devolucao(
    emprestimo_id: UUID,
    entrada: Annotated[tuple[Devolucao, bytes | None], Depends(_entrada_devolucao)],
    acesso: Annotated[Acesso, Depends(exigir_permissao("emprestimos", "editar"))],
    conexao: Banco,
    agora: Agora,
) -> dict:
    """RN32 a RN37. Os dias de atraso ficam gravados (RN36) e o objeto assume o estado do retorno (RN35).

    Com devolução informada pendente, é a confirmação do dono: sem data, vale a data informada (quem
    devolveu não acumula atraso pela demora da confirmação), e a foto do aviso vira a foto da devolução.
    """
    dados, foto_enviada = entrada
    hoje = hoje_brasilia(agora)
    with conexao.cursor() as cur:
        linha = _buscar(cur, emprestimo_id, acesso, travar=True)
        if linha["encerramento"] is not None or linha["cancelado_em"] is not None:
            raise ErroRegra(MSG_DEVOLUCAO_ENCERRADO, status.HTTP_409_CONFLICT)
        aviso_pendente = linha["aviso_data"] is not None and linha["aviso_recusado_em"] is None
        padrao = linha["aviso_data"] if aviso_pendente else hoje
        data_devolucao = padrao if dados.data_devolucao in (None, "") else dados.data_devolucao  # RN34
        recusar_se(
            validar_devolucao(
                data_devolucao,
                dados.estado_conservacao_retorno,
                dados.solicitada_pelo_dono,
                dados.justificativa,
                linha["data_emprestimo"],
                hoje,
            )
        )
        foto = tratar_foto(foto_enviada).conteudo if foto_enviada is not None else None
        if foto is None and aviso_pendente:
            cur.execute("SELECT foto FROM aviso_devolucao WHERE emprestimo_id = %s", (emprestimo_id,))
            foto = cur.fetchone()["foto"]
        d = ler_data(data_devolucao)
        atraso = dias_atraso_devolucao(d, linha["data_limite"], _conf(cur, linha["conta_id"], acesso.comunidade.id))
        cur.execute(
            "UPDATE emprestimo SET encerramento = 'Devolvido', data_devolucao = %s, estado_conservacao_retorno = %s,"
            " solicitada_pelo_dono = %s, justificativa_devolucao = %s, dias_atraso_devolucao = %s, encerrado_em = %s"
            " WHERE id = %s",
            (
                d,
                dados.estado_conservacao_retorno,
                dados.solicitada_pelo_dono,
                texto(dados.justificativa) if dados.solicitada_pelo_dono else None,
                atraso,
                agora,
                emprestimo_id,
            ),
        )
        cur.execute(
            "UPDATE objeto SET estado_conservacao = %s, atualizado_em = now() WHERE id = %s",
            (dados.estado_conservacao_retorno, linha["objeto_id"]),
        )
        if foto is not None:
            cur.execute(
                "INSERT INTO emprestimo_foto_devolucao (emprestimo_id, conteudo) VALUES (%s, %s)"
                " ON CONFLICT (emprestimo_id) DO UPDATE SET conteudo = EXCLUDED.conteudo, atualizada_em = now()",
                (emprestimo_id, foto),
            )
        cur.execute("DELETE FROM aviso_devolucao WHERE emprestimo_id = %s", (emprestimo_id,))
        avisos_whatsapp.devolucao_confirmada(cur, emprestimo_id)
        return _recarregar(cur, emprestimo_id, hoje, acesso.comunidade.id)


# ---------- HU11 — perda ou não devolução ----------


@router.post("/{emprestimo_id}/nao-devolucao")
def registrar_nao_devolucao(
    emprestimo_id: UUID,
    dados: NaoDevolucao,
    acesso: Annotated[Acesso, Depends(exigir_permissao("emprestimos", "editar"))],
    conexao: Banco,
    agora: Agora,
) -> dict:
    """RN38 a RN41 — encerra o empréstimo; o objeto passa a "Extraviado"."""
    hoje = hoje_brasilia(agora)
    with conexao.cursor() as cur:
        linha = _buscar(cur, emprestimo_id, acesso, travar=True)
        if linha["encerramento"] is not None or linha["cancelado_em"] is not None:
            raise ErroRegra(MSG_NAO_DEVOLUCAO_ENCERRADO, status.HTTP_409_CONFLICT)
        data_prevista = (
            linha["data_limite"] if dados.data_prevista_devolucao in (None, "") else dados.data_prevista_devolucao
        )  # RN39: vem com a data limite atual
        recusar_se(validar_nao_devolucao(data_prevista, dados.motivo, linha["data_emprestimo"]))
        cur.execute(
            "UPDATE emprestimo SET encerramento = 'Não devolvido', data_prevista_devolucao = %s,"
            " motivo_nao_devolucao = %s, encerrado_em = %s WHERE id = %s",
            (ler_data(data_prevista), texto(dados.motivo), agora, emprestimo_id),
        )
        cur.execute("DELETE FROM aviso_devolucao WHERE emprestimo_id = %s", (emprestimo_id,))  # o aviso deixa de valer
        return _recarregar(cur, emprestimo_id, hoje, acesso.comunidade.id)


# ---------- devolução informada por quem pegou emprestado ----------

CABECALHOS_FOTO = {"Cache-Control": "private, no-store"}  # como a foto do objeto (RN79)


@router.delete("/{emprestimo_id}/aviso-devolucao", status_code=status.HTTP_204_NO_CONTENT)
def recusar_aviso(
    emprestimo_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("emprestimos", "editar"))],
    conexao: Banco,
    agora: Agora,
) -> None:
    """O dono não confirma a devolução informada: o aviso some, e quem informou é avisado e pode informar de novo."""
    with conexao.cursor() as cur:
        linha = _buscar(cur, emprestimo_id, acesso, travar=True)
        if linha["cancelado_em"] is not None:
            raise ErroRegra(MSG_DEVOLUCAO_ENCERRADO, status.HTTP_409_CONFLICT)
        cur.execute(
            "UPDATE aviso_devolucao SET recusado_em = %s, foto = NULL WHERE emprestimo_id = %s AND recusado_em IS NULL",
            (agora, emprestimo_id),
        )


def foto_salva(cur, sql_foto: str, emprestimo_id: UUID) -> Response:
    """Foto (WebP) guardada para o empréstimo, ou 404 "Foto não encontrada"."""
    from app.rotas.objetos import MSG_SEM_FOTO

    cur.execute(sql_foto, (emprestimo_id,))
    linha = cur.fetchone()
    if linha is None or linha["conteudo"] is None:
        raise ErroRegra(MSG_SEM_FOTO, status.HTTP_404_NOT_FOUND)
    return Response(bytes(linha["conteudo"]), media_type="image/webp", headers=CABECALHOS_FOTO)


SQL_FOTO_DEVOLUCAO = "SELECT conteudo FROM emprestimo_foto_devolucao WHERE emprestimo_id = %s"
SQL_FOTO_AVISO = "SELECT foto AS conteudo FROM aviso_devolucao WHERE emprestimo_id = %s AND recusado_em IS NULL"


@router.get("/{emprestimo_id}/foto-devolucao", response_class=Response)
def foto_da_devolucao(
    emprestimo_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("emprestimos", "consultar"))],
    conexao: Banco,
) -> Response:
    with conexao.cursor() as cur:
        _buscar(cur, emprestimo_id, acesso)
        return foto_salva(cur, SQL_FOTO_DEVOLUCAO, emprestimo_id)


@router.get("/{emprestimo_id}/foto-aviso", response_class=Response)
def foto_do_aviso(
    emprestimo_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("emprestimos", "consultar"))],
    conexao: Banco,
) -> Response:
    with conexao.cursor() as cur:
        _buscar(cur, emprestimo_id, acesso)
        return foto_salva(cur, SQL_FOTO_AVISO, emprestimo_id)
