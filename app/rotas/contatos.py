"""Contatos: HU06 (cadastrar) e HU07 (editar e excluir), com RN11, RN12, RN20, RN54 e RN55."""

from datetime import datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

import psycopg2
from fastapi import APIRouter, Depends, status
from psycopg2 import sql
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel

from app.db import get_conexao
from app.nucleo.convites import formatar_codigo, gerar_codigo
from app.nucleo.datas import Situacao, fmt, hoje_brasilia, situacao
from app.nucleo.validacoes import texto, validar_contato
from app.seguranca import Acesso, exigir_permissao
from app.whatsapp.telefone import normalizar as normalizar_telefone
from app.whatsapp.telefone import variantes as variantes_telefone
from app.servicos import TEXTOS_LIVRES, ErroRegra, confs_das_contas, datas_de, momento_atual, recusar_se

router = APIRouter(prefix="/contatos", tags=["contatos"])

MSG_NAO_ENCONTRADO = "Contato não encontrado"  # LACUNA: a espec não define (outra conta = inexistente, RN03)
MSG_EM_ABERTO = "Este contato tem empréstimo em aberto e não pode ser excluído"  # RN11, HU07
MSG_JA_USA = "Este contato já usa o sistema. Desfaça a ligação para gerar outro convite"
VALIDADE_CONVITE = timedelta(days=7)
MSG_LISTA_VAZIA = "Nenhum contato cadastrado"  # LACUNA (HU06): mensagem não definida (texto do protótipo)

Agora = Annotated[datetime, Depends(momento_atual)]
Banco = Annotated[Conexao, Depends(get_conexao)]


class DadosContato(BaseModel):
    nome: Any = None
    telefone: Any = None
    email: Any = None
    observacao: Any = None
    # "Avisar este contato pelo WhatsApp": padrão true no cadastro; no PUT, ausente = mantém.
    avisar_whatsapp: bool | None = None


def _opcional(valor: Any) -> str | None:
    t = texto(valor)
    return t or None


def _formas(telefone: str | None) -> list[str]:
    """Telefone do contato normalizado, com e sem o 9º dígito (para conferir o SAIR do WhatsApp)."""
    numero = normalizar_telefone(telefone)
    return variantes_telefone(numero) if numero else []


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


def _resumos(cur, contatos: list[dict], agora: datetime, acesso: Acesso) -> list[dict]:
    """Acrescenta a cada contato: empréstimos em aberto, encerrados, se está bloqueado (RN20) e,
    para quem pegou emprestado usar o sistema, se ele está ligado a uma conta e o convite vigente."""
    if not contatos:
        return []
    hoje = hoje_brasilia(agora)
    admin = acesso.admin  # administrador da comunidade ou da plataforma
    ids = [c["id"] for c in contatos]
    cur.execute(
        "SELECT c.id, c.conta_ligada_id IS NOT NULL AS ligado, cl.username AS conta_ligada, cv.codigo, cv.expira_em"
        " FROM contato c LEFT JOIN conta cl ON cl.id = c.conta_ligada_id"
        " LEFT JOIN convite_contato cv ON cv.contato_id = c.id AND cv.expira_em > %s WHERE c.id = ANY(%s)",
        (agora, ids),
    )
    ligacoes = {linha["id"]: linha for linha in cur.fetchall()}
    cur.execute(
        "SELECT contato_id, conta_id, data_emprestimo, data_limite, encerramento FROM emprestimo"
        " WHERE contato_id = ANY(%s) AND cancelado_em IS NULL",
        (ids,),
    )
    emprestimos = cur.fetchall()
    confs = confs_das_contas(cur, (c["conta_id"] for c in contatos), acesso.comunidade.id)
    formas = sorted({f for c in contatos for f in _formas(c["telefone"])})
    cur.execute("SELECT telefone FROM whatsapp_descadastro WHERE telefone = ANY(%s)", (formas,))
    descadastrados = {linha["telefone"] for linha in cur.fetchall()}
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
        dados = {k: v for k, v in c.items() if k != "nome_exibido"}
        saida.append(
            {
                **dados,
                # RN142: nome = o exibido (apelido efetivo da conta ligada com nome completo, senão o do
                # dono); nome_cadastrado = o que o dono digitou (é o que se edita); nome_completo = o
                # da conta ligada, ou None. Nada mais da conta ligada (e-mail, telefone, CPF) sai daqui.
                "nome": c["nome_exibido"],
                "nome_cadastrado": c["nome"],
                "nome_completo": c["nome_completo"],
                "emprestimos_em_aberto": abertos,
                "emprestimos_em_aberto_texto": (
                    "Nenhum empréstimo em aberto"
                    if abertos == 0
                    else "1 empréstimo em aberto" if abertos == 1 else f"{abertos} empréstimos em aberto"
                ),
                "emprestimos_encerrados": r["encerrados"],
                "tem_atraso": r["atrasado"],  # RN20: não pode receber novos empréstimos
                "aviso_exclusao": _aviso_exclusao(c["nome_exibido"], r["encerrados"]),
                "usa_o_sistema": ligacoes[c["id"]]["ligado"],
                # só o administrador vê qual conta está ligada (o nome de usuário); o dono sabe só que usa o sistema
                "conta_ligada": ligacoes[c["id"]]["conta_ligada"] if admin else None,
                # o número do contato respondeu SAIR no WhatsApp: não recebe avisos nem religando a opção
                "whatsapp_descadastrado": bool(set(_formas(c["telefone"])) & descadastrados),
                "convite": (
                    {"codigo": formatar_codigo(ligacoes[c["id"]]["codigo"]), "expira_em": ligacoes[c["id"]]["expira_em"]}
                    if ligacoes[c["id"]]["codigo"] else None
                ),
            }
        )
    return saida


def _buscar(cur, contato_id: UUID, acesso: Acesso) -> dict:
    """Contato ao alcance de quem pede; de outra conta ou de outra comunidade = inexistente (RN03, RN99)."""
    cur.execute(
        "SELECT id, conta_id, nome, telefone, email, observacao, avisar_whatsapp,"
        " nome_exibido_contato(nome, conta_ligada_id) AS nome_exibido, nome_completo_ligado(conta_ligada_id) AS nome_completo"
        " FROM contato WHERE id = %s AND comunidade_id = %s",
        (contato_id, acesso.comunidade.id),
    )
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
            sql.SQL(
                "SELECT id, conta_id, nome, telefone, email, observacao, avisar_whatsapp,"
                " nome_exibido_contato(nome, conta_ligada_id) AS nome_exibido,"
                " nome_completo_ligado(conta_ligada_id) AS nome_completo"
                " FROM contato WHERE {} ORDER BY lower(nome_exibido_contato(nome, conta_ligada_id)), id"  # RN142
            ).format(condicao),
            params,
        )
        itens = _resumos(cur, cur.fetchall(), agora, acesso)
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
            "INSERT INTO contato (conta_id, nome, telefone, email, observacao, avisar_whatsapp)"
            " VALUES (%s, %s, %s, %s, %s, %s)"
            " RETURNING id, conta_id, nome, telefone, email, observacao, avisar_whatsapp,"
            " nome_exibido_contato(nome, conta_ligada_id) AS nome_exibido, nome_completo_ligado(conta_ligada_id) AS nome_completo",
            (acesso.conta_alvo, texto(dados.nome), _opcional(dados.telefone), _opcional(dados.email),
             _opcional(dados.observacao), True if dados.avisar_whatsapp is None else dados.avisar_whatsapp),
        )
        return _resumos(cur, [cur.fetchone()], agora, acesso)[0]


@router.get("/{contato_id}")
def detalhar(
    contato_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("contatos", "consultar"))],
    conexao: Banco,
    agora: Agora,
) -> dict:
    with conexao.cursor() as cur:
        return _resumos(cur, [_buscar(cur, contato_id, acesso)], agora, acesso)[0]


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
            "UPDATE contato SET nome = %s, telefone = %s, email = %s, observacao = %s,"
            " avisar_whatsapp = coalesce(%s, avisar_whatsapp) WHERE id = %s"
            " RETURNING id, conta_id, nome, telefone, email, observacao, avisar_whatsapp,"
            " nome_exibido_contato(nome, conta_ligada_id) AS nome_exibido, nome_completo_ligado(conta_ligada_id) AS nome_completo",
            (texto(dados.nome), _opcional(dados.telefone), _opcional(dados.email), _opcional(dados.observacao),
             dados.avisar_whatsapp, contato_id),
        )
        return _resumos(cur, [cur.fetchone()], agora, acesso)[0]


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
        cur.execute("SELECT 1 FROM emprestimo WHERE contato_id = %s AND encerramento IS NULL AND cancelado_em IS NULL", (contato_id,))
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


# ---------- convite: quem pegou emprestado passa a usar o sistema ----------


TENTATIVAS_CODIGO = 5


def _gravar_convite(cur, contato_id: UUID, expira_em: datetime) -> str:
    """Grava (ou troca) o código do contato e devolve o código gravado.

    O código é único entre TODAS as comunidades, mas o RLS esconde os das outras: não dá para
    conferir antes se um código já existe. Por isso grava direto e, se o índice único recusar
    (raríssimo: 31^8 combinações), desfaz só essa tentativa (savepoint) e sorteia outro.
    """
    for _ in range(TENTATIVAS_CODIGO):
        codigo = gerar_codigo()
        cur.execute("SAVEPOINT gravar_convite")
        try:
            cur.execute(
                "INSERT INTO convite_contato (contato_id, codigo, expira_em) VALUES (%s, %s, %s)"
                " ON CONFLICT (contato_id) DO UPDATE SET codigo = EXCLUDED.codigo, expira_em = EXCLUDED.expira_em,"
                " criado_em = now()",
                (contato_id, codigo, expira_em),
            )
        except psycopg2.errors.UniqueViolation:
            cur.execute("ROLLBACK TO SAVEPOINT gravar_convite")
            continue
        cur.execute("RELEASE SAVEPOINT gravar_convite")
        return codigo
    raise RuntimeError("Não foi possível gerar um código de convite único")


@router.post("/{contato_id}/convite")
def gerar_convite(
    contato_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("contatos", "editar"))],
    conexao: Banco,
    agora: Agora,
) -> dict:
    """Gera (ou troca) o código do convite: uso único, válido por 7 dias."""
    with conexao.cursor() as cur:
        contato = _buscar(cur, contato_id, acesso)
        cur.execute("SELECT conta_ligada_id FROM contato WHERE id = %s FOR UPDATE", (contato_id,))
        if cur.fetchone()["conta_ligada_id"] is not None:
            raise ErroRegra(MSG_JA_USA, status.HTTP_409_CONFLICT)
        expira_em = agora + VALIDADE_CONVITE
        codigo = _gravar_convite(cur, contato_id, expira_em)
        cur.execute("SELECT username FROM conta WHERE id = %s", (contato["conta_id"],))
        dono = cur.fetchone()["username"]
    exibido = formatar_codigo(codigo)
    return {
        "codigo": exibido,
        "expira_em": expira_em,
        "texto": f"Use o código {exibido} no Empresta Aí para ver o que você pegou emprestado de {dono}."
        f" Vale até {fmt(hoje_brasilia(expira_em))}.",
    }


@router.delete("/{contato_id}/ligacao", status_code=status.HTTP_204_NO_CONTENT)
def desfazer_ligacao(
    contato_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("contatos", "editar"))],
    conexao: Banco,
) -> None:
    """A conta deixa de ver os empréstimos deste contato; o convite pendente também é apagado."""
    with conexao.cursor() as cur:
        _buscar(cur, contato_id, acesso)
        cur.execute("UPDATE contato SET conta_ligada_id = NULL WHERE id = %s", (contato_id,))
        cur.execute("DELETE FROM convite_contato WHERE contato_id = %s", (contato_id,))
