"""Painel da tela inicial: HU13 (vencem em breve) e HU15 (atrasados), RN44 a RN49."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from psycopg2 import sql
from psycopg2.extensions import connection as Conexao

from app.db import get_conexao
from app.nucleo.datas import (
    Situacao,
    dias,
    dias_atraso_aberto,
    em_tolerancia,
    fmt,
    hoje_brasilia,
    prazo_proximo,
    situacao,
    texto_painel,
)
from app.seguranca import Acesso, exigir_permissao
from app.servicos import CONTATO_REMOVIDO, confs_das_contas, datas_de, momento_atual

router = APIRouter(prefix="/painel", tags=["painel"])

MSG_SEM_BREVE = "Nenhum empréstimo vence nos próximos dias"  # RN44
MSG_SEM_ATRASO = "Nenhum empréstimo atrasado"  # RN44, HU15


@router.get("")
def painel(
    acesso: Annotated[Acesso, Depends(exigir_permissao("emprestimos", "consultar"))],
    conexao: Annotated[Conexao, Depends(get_conexao)],
    agora: Annotated[datetime, Depends(momento_atual)],
) -> dict:
    """Calculado no momento do pedido (RN44): só empréstimos em aberto entram (RN47, RN49).

    Para o administrador da comunidade (ou da plataforma), cadastros_pendentes = participações
    Pendentes na comunidade do pedido (RN100); para os demais, 0."""
    hoje = hoje_brasilia(agora)
    condicao, params = acesso.filtro_conta("e.conta_id")
    with conexao.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT e.id, e.conta_id, e.data_emprestimo, e.data_limite, e.encerramento,"
                " o.nome AS objeto_nome, nome_exibido_contato(c.nome, c.conta_ligada_id) AS contato_nome"  # RN142
                " FROM emprestimo e JOIN objeto o ON o.id = e.objeto_id LEFT JOIN contato c ON c.id = e.contato_id"
                " WHERE e.encerramento IS NULL AND e.cancelado_em IS NULL AND {}"
            ).format(condicao),
            params,
        )
        linhas = cur.fetchall()
        confs = confs_das_contas(cur, (linha["conta_id"] for linha in linhas), acesso.comunidade.id)
        pendentes = 0
        if acesso.admin:  # RN100: cadastros aguardando aprovação na comunidade
            cur.execute(
                "SELECT count(*) AS n FROM participacao WHERE comunidade_id = %s AND situacao = 'Pendente'",
                (acesso.comunidade.id,),
            )
            pendentes = cur.fetchone()["n"]

    breve, atrasados = [], []
    for linha in linhas:
        emp, conf = datas_de(linha), confs[linha["conta_id"]]
        quem = f"{linha['objeto_nome']} com {linha['contato_nome'] or CONTATO_REMOVIDO}"
        base = {"emprestimo_id": linha["id"], "conta_id": linha["conta_id"], "objeto": linha["objeto_nome"],
                "contato": linha["contato_nome"] or CONTATO_REMOVIDO, "data_limite": linha["data_limite"]}
        if situacao(emp, hoje, conf) is Situacao.ATRASADO:
            n = dias_atraso_aberto(emp, hoje, conf)
            atrasados.append({**base, "dias_atraso": n, "texto": f"{quem} está atrasado há {dias(n)}"})  # RN48
        elif prazo_proximo(emp, hoje, conf):  # RN45
            txt = texto_painel(emp, hoje, conf)  # RN46
            texto = f"{quem} — {txt}" if em_tolerancia(emp, hoje, conf) else f"{quem} {txt} ({fmt(emp.data_limite)})"
            breve.append({**base, "texto": texto})

    breve.sort(key=lambda i: i["data_limite"])  # RN46
    atrasados.sort(key=lambda i: -i["dias_atraso"])  # RN48: do mais atrasado para o menos
    return {
        "hoje": hoje,
        "vencem_em_breve": {"itens": breve, "mensagem": None if breve else MSG_SEM_BREVE},
        "atrasados": {"itens": atrasados, "mensagem": None if atrasados else MSG_SEM_ATRASO},
        "cadastros_pendentes": pendentes,  # 0 para quem não é administrador da comunidade
    }
