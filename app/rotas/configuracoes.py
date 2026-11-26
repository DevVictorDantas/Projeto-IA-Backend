"""HU16 — Escolher os pontos facultativos (RN57 a RN59)."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel, ConfigDict

from app.db import get_conexao
from app.nucleo.datas import fmt, hoje_brasilia, pontos_facultativos
from app.seguranca import Acesso, exigir_permissao
from app.servicos import momento_atual

router = APIRouter(prefix="/configuracoes", tags=["configurações"])

# RN57 — rótulos exibidos na tela, na ordem da espec
ROTULOS = {
    "carnaval": "Carnaval (segunda e terça)",
    "cinzas": "Quarta-feira de Cinzas",
    "corpus_christi": "Corpus Christi",
}


class PontosEscolhidos(BaseModel):
    model_config = ConfigDict(extra="forbid")

    carnaval: bool
    cinzas: bool
    corpus_christi: bool


def _resposta(linha: dict, ano: int) -> dict:
    datas = pontos_facultativos(ano)
    return {
        "ano": ano,
        "pontos": [
            {
                "chave": chave,
                "rotulo": rotulo,
                "nao_util": linha[f"{chave}_nao_util"],
                "datas": [fmt(d) for d in datas[chave]],  # calculadas para o ano (RN25)
            }
            for chave, rotulo in ROTULOS.items()
        ],
    }


SQL_LER = (
    "SELECT carnaval_nao_util, cinzas_nao_util, corpus_christi_nao_util FROM conta WHERE id = %s"
)


@router.get("/pontos-facultativos")
def ler(
    acesso: Annotated[Acesso, Depends(exigir_permissao("pontos_facultativos", "consultar"))],
    conexao: Annotated[Conexao, Depends(get_conexao)],
    agora: Annotated[datetime, Depends(momento_atual)],
) -> dict:
    """Escolha da conta (a própria ou a escolhida com ?conta=). Conta nova: sugestão da RN58."""
    with conexao.cursor() as cur:
        cur.execute(SQL_LER, (acesso.conta_alvo,))
        return _resposta(cur.fetchone(), hoje_brasilia(agora).year)


@router.put("/pontos-facultativos")
def salvar(
    escolha: PontosEscolhidos,
    acesso: Annotated[Acesso, Depends(exigir_permissao("pontos_facultativos", "editar"))],
    conexao: Annotated[Conexao, Depends(get_conexao)],
    agora: Annotated[datetime, Depends(momento_atual)],
) -> dict:
    """RN59 — vale na hora para os empréstimos em aberto (o vencimento é calculado a cada consulta);
    devoluções já registradas mantêm os dias de atraso gravados (RN36). Feriados nacionais não
    são configuráveis (RN57)."""
    with conexao.cursor() as cur:
        cur.execute(
            "UPDATE conta SET carnaval_nao_util = %s, cinzas_nao_util = %s, corpus_christi_nao_util = %s WHERE id = %s",
            (escolha.carnaval, escolha.cinzas, escolha.corpus_christi, acesso.conta_alvo),
        )
        cur.execute(SQL_LER, (acesso.conta_alvo,))
        return _resposta(cur.fetchone(), hoje_brasilia(agora).year)
