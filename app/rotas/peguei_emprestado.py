"""Área "Peguei emprestado": quem pegou emprestado liga a conta ao contato de cada dono por código
de convite e vê os empréstimos ligados a ela (em aberto e histórico)."""

import os
from datetime import datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile, status
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel

from app import db
from app.db import get_conexao
from app.nucleo.convites import normalizar_codigo
from app.nucleo.datas import Situacao, fmt, hoje_brasilia
from app.nucleo.imagens import TAMANHO_MAXIMO_FOTO, tratar_foto
from app.nucleo.validacoes import TAMANHO_TEXTO_LIVRE, ler_data, texto, validar_devolucao
from app.rotas.emprestimos import (
    MSG_NAO_ENCONTRADO,
    SQL_EMPRESTIMOS,
    SQL_FOTO_AVISO,
    SQL_FOTO_DEVOLUCAO,
    _item,
    foto_salva,
)
from app.rotas.objetos import MSG_SEM_FOTO
from app.seguranca import Acesso, exigir_permissao
from app.whatsapp import avisos as avisos_whatsapp
from app.servicos import ErroRegra, confs_das_contas, consulta, momento_atual

router = APIRouter(prefix="/peguei-emprestado", tags=["peguei emprestado"])

MSG_INFORME_CODIGO = "Informe o código do convite"
MSG_CODIGO_INVALIDO = "Código de convite inválido ou expirado"
MSG_CONVITE_PROPRIO = "Você não pode usar o convite de um contato seu"
MSG_JA_LIGADA = "Sua conta já está ligada a um contato deste dono"
MSG_MUITAS_TENTATIVAS = "Muitas tentativas. Tente novamente mais tarde"
MSG_SEM_LIGACAO = "Você ainda não tem empréstimos ligados à sua conta. Peça ao dono o código do convite."
MSG_SEM_ABERTOS = "Nenhum empréstimo em aberto"
MSG_SEM_HISTORICO = "Nenhum empréstimo encerrado"
CABECALHOS_FOTO = {"Cache-Control": "private, no-store"}  # como a foto do objeto (RN79)
MSG_ANEXE_FOTO = "Anexe uma foto do objeto"
MSG_COMENTARIO_LONGO = "O comentário deve ter até 500 caracteres"
MSG_JA_INFORMADA = "A devolução deste empréstimo já foi informada"
MSG_ENCERRADO = "Este empréstimo já foi encerrado"
LIMITE_TENTATIVAS = 10
JANELA_TENTATIVAS = timedelta(hours=1)

Agora = Annotated[datetime, Depends(momento_atual)]
Banco = Annotated[Conexao, Depends(get_conexao)]


# ---------- código de convite ----------


def _tentativas_recentes(cur, conta_id: UUID | None, ip: str | None, agora: datetime) -> int:
    desde = agora - JANELA_TENTATIVAS
    cur.execute("DELETE FROM tentativa_convite WHERE em < %s", (desde,))
    if conta_id is not None:
        cur.execute("SELECT count(*) AS n FROM tentativa_convite WHERE conta_id = %s AND em >= %s", (conta_id, desde))
    else:
        cur.execute("SELECT count(*) AS n FROM tentativa_convite WHERE ip = %s AND em >= %s", (ip, desde))
    return cur.fetchone()["n"]


def _tentativas_sem_comunidade(cur, conta_id: UUID | None, ip: str | None, agora: datetime) -> int:
    """Tentativas gravadas em tentativa_codigo (tabela fora do RLS, para quando a comunidade não é conhecida)."""
    desde = agora - JANELA_TENTATIVAS
    cur.execute("DELETE FROM tentativa_codigo WHERE em < %s", (desde,))
    if conta_id is not None:
        cur.execute("SELECT count(*) AS n FROM tentativa_codigo WHERE conta_id = %s AND em >= %s", (conta_id, desde))
    else:
        cur.execute("SELECT count(*) AS n FROM tentativa_codigo WHERE ip = %s AND em >= %s", (ip, desde))
    return cur.fetchone()["n"]


def _registrar_tentativa_sem_comunidade(conta_id: UUID | None, ip: str | None, agora: datetime) -> None:
    """Como _registrar_tentativa, em conexão à parte, mas sem comunidade (tentativa_codigo)."""
    conexao = db.conectar()
    try:
        with conexao, conexao.cursor() as cur:
            cur.execute("INSERT INTO tentativa_codigo (conta_id, ip, em) VALUES (%s, %s, %s)", (conta_id, ip, agora))
    finally:
        conexao.close()


def _registrar_tentativa(conta_id: UUID | None, ip: str | None, agora: datetime, comunidade_id: UUID) -> None:
    """Grava numa conexão à parte: o pedido com código errado é desfeito, a tentativa não.

    A conexão à parte também define a comunidade do pedido (RLS): a tentativa fica nela
    (comunidade_id vem do DEFAULT da variável)."""
    conexao = db.conectar()
    try:
        with conexao, conexao.cursor() as cur:
            db.definir_comunidade(conexao, comunidade_id)
            cur.execute("INSERT INTO tentativa_convite (conta_id, ip, em) VALUES (%s, %s, %s)", (conta_id, ip, agora))
    finally:
        conexao.close()


def conferir_codigo(
    cur,
    codigo: Any,
    agora: datetime,
    conta_id: UUID | None = None,
    ip: str | None = None,
    comunidade_id: UUID | None = None,
) -> dict:
    """Confere o código (sem usá-lo). Devolve {contato_id, comunidade_id, dono_id, dono_username} ou
    lança ErroRegra.

    Com comunidade_id (área "Peguei emprestado", X-Comunidade), só vale o código de um contato dessa
    comunidade (RN107): o de outra é "inválido ou expirado" (o RLS já o esconde; o filtro por
    comunidade_id fica também aqui). Sem comunidade_id (POST /convites/usar e criar conta com
    código), a comunidade vem do índice convite_indice (fora do RLS, só código e comunidade) e a
    conexão passa a trabalhar nela (definir_comunidade) antes de ler o contato.
    Código errado conta tentativa; com 10 erros na última hora, recusa com 429 até a hora passar.
    As tentativas sem comunidade conhecida vão para tentativa_codigo, e todas as consultas somam
    essa tabela.
    """
    normal = normalizar_codigo(codigo)
    if not normal:
        raise ErroRegra(MSG_INFORME_CODIGO)
    feitas = _tentativas_sem_comunidade(cur, conta_id, ip, agora)
    if comunidade_id is not None:
        feitas += _tentativas_recentes(cur, conta_id, ip, agora)
    if feitas >= LIMITE_TENTATIVAS:
        raise ErroRegra(MSG_MUITAS_TENTATIVAS, status.HTTP_429_TOO_MANY_REQUESTS)
    sem_comunidade = comunidade_id is None
    if sem_comunidade:
        cur.execute(
            "SELECT i.comunidade_id FROM convite_indice i JOIN comunidade c ON c.id = i.comunidade_id"
            " WHERE i.codigo = %s AND c.ativa",
            (normal,),
        )
        indice = cur.fetchone()
        if indice is None:
            _registrar_tentativa_sem_comunidade(conta_id, ip, agora)
            raise ErroRegra(MSG_CODIGO_INVALIDO)
        comunidade_id = indice["comunidade_id"]
        db.definir_comunidade(cur.connection, comunidade_id)
    cur.execute(
        "SELECT cv.contato_id, c.comunidade_id, c.conta_id AS dono_id, d.username AS dono_username"
        " FROM convite_contato cv JOIN contato c ON c.id = cv.contato_id JOIN conta d ON d.id = c.conta_id"
        " WHERE cv.codigo = %s AND cv.expira_em > %s AND c.conta_ligada_id IS NULL"
        " AND c.comunidade_id = %s",
        (normal, agora, comunidade_id),
    )
    achado = cur.fetchone()
    if achado is None:
        if sem_comunidade:
            _registrar_tentativa_sem_comunidade(conta_id, ip, agora)
        else:
            _registrar_tentativa(conta_id, ip, agora, comunidade_id)
        raise ErroRegra(MSG_CODIGO_INVALIDO)
    return achado


def ligar(cur, convite: dict, conta_id: UUID) -> dict:
    """Usa o convite já conferido: liga o contato à conta e apaga o convite (uso único)."""
    if convite["dono_id"] == conta_id:
        raise ErroRegra(MSG_CONVITE_PROPRIO)
    cur.execute(
        "SELECT 1 FROM contato WHERE conta_id = %s AND conta_ligada_id = %s", (convite["dono_id"], conta_id)
    )
    if cur.fetchone():
        raise ErroRegra(MSG_JA_LIGADA, status.HTTP_409_CONFLICT)
    cur.execute(
        "UPDATE contato SET conta_ligada_id = %s WHERE id = %s AND conta_ligada_id IS NULL",
        (conta_id, convite["contato_id"]),
    )
    if cur.rowcount != 1:  # ligado por outro pedido ao mesmo tempo
        raise ErroRegra(MSG_CODIGO_INVALIDO)
    cur.execute("DELETE FROM convite_contato WHERE contato_id = %s", (convite["contato_id"],))
    return {"dono": {"username": convite["dono_username"]}}


class PedidoLigacao(BaseModel):
    codigo: Any = None


@router.post("/ligacoes")
def usar_codigo(
    pedido: PedidoLigacao,
    acesso: Annotated[Acesso, Depends(exigir_permissao("peguei_emprestado", "cadastrar"))],
    conexao: Banco,
    agora: Agora,
) -> dict:
    """Liga a conta (a própria; o administrador pode usar ?conta=) ao contato do convite, só com
    código da comunidade do pedido (RN107)."""
    conta_id = acesso.conta_alvo
    with conexao.cursor() as cur:
        convite = conferir_codigo(cur, pedido.codigo, agora, conta_id=conta_id, comunidade_id=acesso.comunidade.id)
        return ligar(cur, convite, conta_id)


# Em produção (Render) o pedido chega pelo proxy, e request.client é o proxy, igual para todos.
# Com API_ATRAS_DE_PROXY=1, vale o ÚLTIMO endereço do X-Forwarded-For (o que o proxy viu); os
# anteriores vêm do visitante e podem ser forjados para fugir do limite de tentativas.
CONFIAR_PROXY = os.getenv("API_ATRAS_DE_PROXY", "0").strip() in ("1", "true", "sim")


def ip_de(request: Request) -> str:
    """Endereço do visitante, para o limite de tentativas no criar conta."""
    if CONFIAR_PROXY:
        encaminhado = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if encaminhado:
            return encaminhado[-1]
    return request.client.host if request.client else "desconhecido"


# ---------- o que pegou emprestado ----------

# Só estes campos do empréstimo chegam a quem pegou emprestado (nada de conta, contato ou ações do dono).
CAMPOS = (
    "id", "data_emprestimo", "data_limite", "situacao", "texto_prazo", "texto_lista", "estado_saida",
    "estado_retorno", "data_devolucao", "dias_atraso_devolucao", "observacao", "justificativa_devolucao",
    "motivo_nao_devolucao",
)


def _linhas(cur, conta_id: UUID, comunidade_id: UUID, emprestimo_id: UUID | None = None) -> list[dict]:
    """Empréstimos dos contatos ligados à conta (todos os donos) na comunidade do pedido, com o dono
    de cada um."""
    filtro, params = "c.conta_ligada_id = %s AND e.comunidade_id = %s AND e.cancelado_em IS NULL", (conta_id, comunidade_id)
    if emprestimo_id is not None:
        filtro = "c.conta_ligada_id = %s AND e.comunidade_id = %s AND e.cancelado_em IS NULL AND e.id = %s"
        params = (conta_id, comunidade_id, emprestimo_id)
    cur.execute(consulta(SQL_EMPRESTIMOS, filtro, " ORDER BY e.data_limite, e.criado_em"), params)
    linhas = cur.fetchall()
    if linhas:
        cur.execute("SELECT id, username, email FROM conta WHERE id = ANY(%s)", (list({l["conta_id"] for l in linhas}),))
        donos = {d["id"]: {"username": d["username"], "email": d["email"]} for d in cur.fetchall()}
        cur.execute(
            "SELECT emprestimo_id, data_renovacao, dias_adicionais, data_limite_anterior, data_limite_nova"
            " FROM renovacao WHERE emprestimo_id = ANY(%s) ORDER BY data_renovacao, id",
            ([l["id"] for l in linhas],),
        )
        renovacoes: dict[UUID, list[dict]] = {}
        for r in cur.fetchall():
            renovacoes.setdefault(r.pop("emprestimo_id"), []).append(r)
        for linha in linhas:
            linha["_dono"] = donos[linha["conta_id"]]
            linha["_renovacoes"] = renovacoes.get(linha["id"], [])
    return linhas


def _item_de_quem_pegou(linha: dict, hoje, conf) -> dict:
    completo = _item(linha, hoje, conf)
    aberto = completo["situacao"] in (Situacao.ATIVO.value, Situacao.ATRASADO.value)
    pendente = completo["aviso_devolucao"]
    return {
        **{campo: completo[campo] for campo in CAMPOS},
        "objeto": {
            "nome": linha["objeto_nome"],
            "categoria": linha["objeto_categoria"],
            "foto_atualizada_em": linha["foto_atualizada_em"],
            "observacao": linha["objeto_observacao"],
        },
        "dono": linha["_dono"],
        "renovacoes": [
            {
                **r,
                "texto": f"{fmt(r['data_renovacao'])}: +{r['dias_adicionais']} "
                f"({fmt(r['data_limite_anterior'])} → {fmt(r['data_limite_nova'])})",
            }
            for r in linha["_renovacoes"]
        ],
        "aviso_devolucao": (
            {k: pendente[k] for k in ("data_devolucao", "comentario", "informado_em")} if pendente else None
        ),
        # o dono recusou o último aviso (e o empréstimo segue em aberto): quem informou é avisado
        "aviso_recusado_em": linha["aviso_recusado_em"] if aberto else None,
        # quando o aviso recusado tinha sido informado ("O dono não confirmou a devolução informada em ...")
        "aviso_recusado_informado_em": (
            linha["aviso_informado_em"] if aberto and linha["aviso_recusado_em"] is not None else None
        ),
        "tem_foto_devolucao": linha["tem_foto_devolucao"],
        "pode_informar_devolucao": aberto and pendente is None,
    }


def _itens(cur, linhas: list[dict], agora: datetime, comunidade_id: UUID) -> list[dict]:
    hoje = hoje_brasilia(agora)
    # calendário de cada dono nesta comunidade (RN57, RN78, RN97)
    confs = confs_das_contas(cur, (l["conta_id"] for l in linhas), comunidade_id)
    return [_item_de_quem_pegou(l, hoje, confs[l["conta_id"]]) for l in linhas]


def _um(cur, acesso: Acesso, emprestimo_id: UUID) -> dict:
    """Empréstimo ligado à conta da área, na comunidade do pedido; senão 404."""
    linhas = _linhas(cur, acesso.conta_alvo, acesso.comunidade.id, emprestimo_id)
    if not linhas:
        raise ErroRegra(MSG_NAO_ENCONTRADO, status.HTTP_404_NOT_FOUND)
    return linhas[0]


Consultar = Annotated[Acesso, Depends(exigir_permissao("peguei_emprestado", "consultar"))]


@router.get("")
def listar(acesso: Consultar, conexao: Banco, agora: Agora) -> dict:
    """Em aberto (por data limite) e histórico (do encerramento mais recente para o mais antigo).
    Sempre de uma conta só: a própria ou, para o administrador, a escolhida em ?conta= (nunca todas)."""
    with conexao.cursor() as cur:
        itens = _itens(cur, _linhas(cur, acesso.conta_alvo, acesso.comunidade.id), agora, acesso.comunidade.id)
        cur.execute(
            "SELECT count(*) AS n FROM contato WHERE conta_ligada_id = %s AND comunidade_id = %s",
            (acesso.conta_alvo, acesso.comunidade.id),
        )
        ligacoes = cur.fetchone()["n"]
    abertos = [i for i in itens if i["situacao"] in (Situacao.ATIVO.value, Situacao.ATRASADO.value)]
    historico = sorted(
        (i for i in itens if i not in abertos),
        key=lambda i: str(i["data_devolucao"] or i["data_limite"]),
        reverse=True,
    )
    return {
        "em_aberto": {"itens": abertos, "mensagem": None if abertos else MSG_SEM_ABERTOS},
        "historico": {"itens": historico, "mensagem": None if historico else MSG_SEM_HISTORICO},
        "ligacoes": ligacoes,
        "mensagem_sem_ligacao": None if ligacoes else MSG_SEM_LIGACAO,
    }


@router.get("/{emprestimo_id}")
def detalhar(emprestimo_id: UUID, acesso: Consultar, conexao: Banco, agora: Agora) -> dict:
    with conexao.cursor() as cur:
        return _itens(cur, [_um(cur, acesso, emprestimo_id)], agora, acesso.comunidade.id)[0]


@router.get("/{emprestimo_id}/foto", response_class=Response)
def foto_do_objeto(emprestimo_id: UUID, acesso: Consultar, conexao: Banco) -> Response:
    """Foto atual do objeto do empréstimo (RN79), só para quem está ligado a ele."""
    with conexao.cursor() as cur:
        linha = _um(cur, acesso, emprestimo_id)
        cur.execute("SELECT conteudo FROM objeto_foto WHERE objeto_id = %s", (linha["objeto_id"],))
        foto = cur.fetchone()
    if foto is None:
        raise ErroRegra(MSG_SEM_FOTO, status.HTTP_404_NOT_FOUND)
    return Response(bytes(foto["conteudo"]), media_type="image/webp", headers=CABECALHOS_FOTO)


@router.get("/{emprestimo_id}/foto-devolucao", response_class=Response)
def foto_da_devolucao(emprestimo_id: UUID, acesso: Consultar, conexao: Banco) -> Response:
    with conexao.cursor() as cur:
        _um(cur, acesso, emprestimo_id)
        return foto_salva(cur, SQL_FOTO_DEVOLUCAO, emprestimo_id)


@router.get("/{emprestimo_id}/foto-aviso", response_class=Response)
def foto_do_aviso(emprestimo_id: UUID, acesso: Consultar, conexao: Banco) -> Response:
    with conexao.cursor() as cur:
        _um(cur, acesso, emprestimo_id)
        return foto_salva(cur, SQL_FOTO_AVISO, emprestimo_id)


@router.post("/{emprestimo_id}/devolucao")
def informar_devolucao(
    emprestimo_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("peguei_emprestado", "cadastrar"))],
    conexao: Banco,
    agora: Agora,
    foto: Annotated[UploadFile | None, File(description="Foto do objeto na devolução (obrigatória)")] = None,
    data_devolucao: Annotated[str | None, Form()] = None,
    comentario: Annotated[str | None, Form()] = None,
) -> dict:
    """Quem pegou emprestado informa a devolução, com foto obrigatória. Não encerra o empréstimo: o
    dono confirma (registrando a devolução com a data informada) ou recusa."""
    hoje = hoje_brasilia(agora)
    with conexao.cursor() as cur:
        linha = _um(cur, acesso, emprestimo_id)
        cur.execute("SELECT 1 FROM emprestimo WHERE id = %s FOR UPDATE", (emprestimo_id,))
        if linha["encerramento"] is not None:
            raise ErroRegra(MSG_ENCERRADO, status.HTTP_409_CONFLICT)
        if linha["aviso_data"] is not None and linha["aviso_recusado_em"] is None:
            raise ErroRegra(MSG_JA_INFORMADA, status.HTTP_409_CONFLICT)
        data = hoje if data_devolucao in (None, "") else data_devolucao
        erros = [] if foto is not None else [MSG_ANEXE_FOTO]
        # mesmas regras de data da devolução registrada pelo dono (RN34); o estado no retorno é do dono
        erros += validar_devolucao(data, "Bom", False, None, linha["data_emprestimo"], hoje)
        if len(texto(comentario)) > TAMANHO_TEXTO_LIVRE:
            erros.append(MSG_COMENTARIO_LONGO)
        if foto is not None and not erros:
            try:
                tratada = tratar_foto(foto.file.read(TAMANHO_MAXIMO_FOTO + 1))
            except ErroRegra as erro_foto:
                erros += erro_foto.erros
        if erros:
            raise ErroRegra(erros)
        cur.execute(
            "INSERT INTO aviso_devolucao (emprestimo_id, data_devolucao, comentario, foto, informado_por, informado_em)"
            " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (emprestimo_id) DO UPDATE SET"
            " data_devolucao = EXCLUDED.data_devolucao, comentario = EXCLUDED.comentario, foto = EXCLUDED.foto,"
            " informado_por = EXCLUDED.informado_por, informado_em = EXCLUDED.informado_em, recusado_em = NULL",
            (emprestimo_id, ler_data(data), texto(comentario) or None, tratada.conteudo, acesso.conta["id"], agora),
        )
        avisos_whatsapp.devolucao_informada(cur, emprestimo_id)
        return _itens(cur, [_um(cur, acesso, emprestimo_id)], agora, acesso.comunidade.id)[0]
