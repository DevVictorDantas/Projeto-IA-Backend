"""HU16 — Escolher os pontos facultativos (RN57 a RN59) e cadastrar outras datas não úteis (RN78)."""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, status
from psycopg2 import errors
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel, ConfigDict

from app.db import get_conexao
from app.nucleo.datas import fmt, hoje_brasilia, pontos_facultativos
from app.nucleo.validacoes import ler_data, texto, validar_data_nao_util, validar_nome_justificativa
from app.seguranca import Acesso, exigir_permissao
from app.servicos import PONTOS_PADRAO, ErroRegra, momento_atual, recusar_se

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


def _resposta(cur, conta_id: UUID, comunidade_id: UUID, ano: int) -> dict:
    """Pontos da conta no ano: marcado ou não (RN57), nome e justificativa do dono e as datas do ano
    (as editadas pelo dono para esse ano ou, sem edição, as calculadas, RN25). Tudo é da conta e da
    comunidade: o ajuste de um dono não muda o de outro (RN03), nem o do mesmo dono em outra
    comunidade (RN97). As marcas moram na participação."""
    cur.execute(SQL_LER, (conta_id, comunidade_id))
    marcas = cur.fetchone() or PONTOS_PADRAO
    cur.execute(
        "SELECT chave, nome, justificativa FROM ponto_facultativo_ajuste WHERE conta_id = %s AND comunidade_id = %s",
        (conta_id, comunidade_id),
    )
    ajustes = {linha["chave"]: linha for linha in cur.fetchall()}
    cur.execute(
        "SELECT chave, datas FROM ponto_facultativo_data WHERE conta_id = %s AND comunidade_id = %s AND ano = %s",
        (conta_id, comunidade_id, ano),
    )
    editadas = {linha["chave"]: linha["datas"] for linha in cur.fetchall()}
    calculadas = pontos_facultativos(ano)
    pontos = []
    for chave, rotulo in ROTULOS.items():
        ajuste = ajustes.get(chave, {})
        pontos.append(
            {
                "chave": chave,
                "rotulo": rotulo,
                "nome": ajuste.get("nome") or rotulo,
                "justificativa": ajuste.get("justificativa"),
                "nao_util": marcas[f"{chave}_nao_util"],
                "datas": [fmt(d) for d in editadas.get(chave, calculadas[chave])],
                "datas_calculadas": [fmt(d) for d in calculadas[chave]],
                "datas_editadas": chave in editadas,
            }
        )
    return {"ano": ano, "pontos": pontos}


SQL_LER = (
    "SELECT carnaval_nao_util, cinzas_nao_util, corpus_christi_nao_util FROM participacao"
    " WHERE conta_id = %s AND comunidade_id = %s"
)


@router.get("/pontos-facultativos")
def ler(
    acesso: Annotated[Acesso, Depends(exigir_permissao("pontos_facultativos", "consultar"))],
    conexao: Annotated[Conexao, Depends(get_conexao)],
    agora: Annotated[datetime, Depends(momento_atual)],
) -> dict:
    """Escolha da conta (a própria ou a escolhida com ?conta=). Conta nova: sugestão da RN58."""
    with conexao.cursor() as cur:
        return _resposta(cur, acesso.conta_alvo, acesso.comunidade.id, hoje_brasilia(agora).year)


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
            "UPDATE participacao SET carnaval_nao_util = %s, cinzas_nao_util = %s, corpus_christi_nao_util = %s"
            " WHERE conta_id = %s AND comunidade_id = %s",
            (escolha.carnaval, escolha.cinzas, escolha.corpus_christi, acesso.conta_alvo, acesso.comunidade.id),
        )
        return _resposta(cur, acesso.conta_alvo, acesso.comunidade.id, hoje_brasilia(agora).year)


class AjustePonto(BaseModel):
    nome: Any = None
    justificativa: Any = None
    datas: Any = None  # lista de "AAAA-MM-DD"


MSG_PONTO_NAO_ENCONTRADO = "Ponto facultativo não encontrado"  # LACUNA: chave desconhecida


def _erros_datas_ponto(valores: Any, ano: int, maximo: int) -> tuple[list[str], list]:
    """RN57 — datas editadas de um ponto: ao menos uma, todas do ano mostrado, no máximo as do ponto.
    LACUNA: mensagens de ano e quantidade não definidas na espec."""
    lista = [v for v in (valores if isinstance(valores, list) else []) if texto(v)]
    lidas = [ler_data(v) for v in lista]
    if not lidas or None in lidas:
        return ["Informe a data"], []
    datas = sorted(set(lidas))
    erros = []
    if any(d.year != ano for d in datas):
        erros.append(f"A data deve ser de {ano}")
    if len(datas) > maximo:
        erros.append(f"Informe no máximo {maximo} data" + ("s" if maximo > 1 else ""))
    return erros, datas


@router.put("/pontos-facultativos/{chave}")
def ajustar_ponto(
    chave: str,
    dados: AjustePonto,
    acesso: Annotated[Acesso, Depends(exigir_permissao("pontos_facultativos", "editar"))],
    conexao: Annotated[Conexao, Depends(get_conexao)],
    agora: Annotated[datetime, Depends(momento_atual)],
) -> dict:
    """RN57 — o dono edita nome, justificativa e datas de um ponto facultativo da própria conta.
    Nome e justificativa valem todo ano; as datas valem só no ano atual (nos outros, continuam
    calculadas). Datas iguais às calculadas desfazem a edição do ano. Vale na hora para os
    empréstimos em aberto (RN59)."""
    if chave not in ROTULOS:
        raise ErroRegra(MSG_PONTO_NAO_ENCONTRADO, status.HTTP_404_NOT_FOUND)
    ano = hoje_brasilia(agora).year
    calculadas = pontos_facultativos(ano)[chave]
    erros_datas, datas = _erros_datas_ponto(dados.datas, ano, len(calculadas))
    recusar_se(validar_nome_justificativa(dados.nome, dados.justificativa) + erros_datas)
    nome, justificativa = texto(dados.nome), texto(dados.justificativa) or None
    conta_id, comunidade_id = acesso.conta_alvo, acesso.comunidade.id
    with conexao.cursor() as cur:
        # comunidade_id dos INSERTs vem do DEFAULT (a variável do RLS); a chave primária inclui a comunidade
        if nome == ROTULOS[chave] and justificativa is None:
            cur.execute(
                "DELETE FROM ponto_facultativo_ajuste WHERE conta_id = %s AND comunidade_id = %s AND chave = %s",
                (conta_id, comunidade_id, chave),
            )
        else:
            cur.execute(
                "INSERT INTO ponto_facultativo_ajuste (conta_id, chave, nome, justificativa) VALUES (%s, %s, %s, %s)"
                " ON CONFLICT (comunidade_id, conta_id, chave) DO UPDATE SET nome = EXCLUDED.nome,"
                " justificativa = EXCLUDED.justificativa",
                (conta_id, chave, nome, justificativa),
            )
        if tuple(datas) == calculadas:
            cur.execute(
                "DELETE FROM ponto_facultativo_data WHERE conta_id = %s AND comunidade_id = %s AND chave = %s AND ano = %s",
                (conta_id, comunidade_id, chave, ano),
            )
        else:
            cur.execute(
                "INSERT INTO ponto_facultativo_data (conta_id, chave, ano, datas) VALUES (%s, %s, %s, %s)"
                " ON CONFLICT (comunidade_id, conta_id, chave, ano) DO UPDATE SET datas = EXCLUDED.datas",
                (conta_id, chave, ano, datas),
            )
        return _resposta(cur, conta_id, comunidade_id, ano)


# ---------- RN78 — outras datas não úteis ----------
# Mesmo módulo de permissões dos pontos facultativos: consultar, cadastrar, editar e excluir.

MSG_DATA_REPETIDA = "Essa data já está cadastrada"  # RN78
MSG_DATA_NAO_ENCONTRADA = "Data não encontrada"  # LACUNA: outra conta = inexistente (RN03)
MSG_SEM_DATAS = "Nenhuma data cadastrada"  # RN78
MSG_PERIODO_REPETIDO = "O período inclui uma data já cadastrada"
COLUNAS_DATA = "id, conta_id, data, data_fim, nome, justificativa"

class DadosDataNaoUtil(BaseModel):
    data: Any = None  # data inicial (ou a única)
    data_fim: Any = None  # data final do período; vazia ou igual à inicial = um dia só
    nome: Any = None
    justificativa: Any = None


def _data_saida(linha: dict) -> dict:
    fim = linha["data_fim"]
    return {**linha, "data": linha["data"].isoformat(), "data_fim": fim.isoformat() if fim else None}


def _valores(dados: DadosDataNaoUtil) -> tuple:
    recusar_se(validar_data_nao_util(dados.data, dados.nome, dados.justificativa, dados.data_fim))
    inicio, fim = ler_data(dados.data), ler_data(dados.data_fim) if dados.data_fim not in (None, "") else None
    return inicio, (fim if fim and fim > inicio else None), texto(dados.nome), texto(dados.justificativa) or None


def _recusar_sobreposicao(cur, conta_id: UUID, comunidade_id: UUID, inicio, fim, sem_id: UUID | None = None) -> None:
    """Nenhum dia pode estar em duas datas/períodos da conta na comunidade."""
    cur.execute(
        "SELECT 1 FROM data_nao_util WHERE conta_id = %s AND comunidade_id = %s AND id IS DISTINCT FROM %s"
        " AND daterange(data, coalesce(data_fim, data), '[]') && daterange(%s, %s, '[]')",
        (conta_id, comunidade_id, sem_id, inicio, fim or inicio),
    )
    if cur.fetchone():
        raise ErroRegra(MSG_PERIODO_REPETIDO if fim else MSG_DATA_REPETIDA, status.HTTP_409_CONFLICT)


def _gravar(cur, comando: str, params: tuple) -> dict:
    """INSERT/UPDATE ... RETURNING; a data repetida na conta vira 409 (índice data_nao_util_unica_comunidade)."""
    try:
        cur.execute(comando, params)
    except errors.UniqueViolation:  # a requisição inteira é desfeita (get_conexao)
        raise ErroRegra(MSG_DATA_REPETIDA, status.HTTP_409_CONFLICT) from None
    return _data_saida(cur.fetchone())


def _buscar_data(cur, data_id: UUID, acesso: Acesso) -> dict:
    cur.execute(
        "SELECT id, conta_id, data, data_fim, nome, justificativa FROM data_nao_util WHERE id = %s AND comunidade_id = %s",
        (data_id, acesso.comunidade.id),
    )
    linha = cur.fetchone()
    if linha is None or not acesso.pode_agir_na_conta(linha["conta_id"]):
        raise ErroRegra(MSG_DATA_NAO_ENCONTRADA, status.HTTP_404_NOT_FOUND)
    return linha


@router.get("/datas-nao-uteis")
def listar_datas(
    acesso: Annotated[Acesso, Depends(exigir_permissao("pontos_facultativos", "consultar"))],
    conexao: Annotated[Conexao, Depends(get_conexao)],
) -> dict:
    """Datas da conta (a própria ou a escolhida com ?conta=), da mais antiga para a mais nova."""
    with conexao.cursor() as cur:
        cur.execute(
            "SELECT id, conta_id, data, data_fim, nome, justificativa FROM data_nao_util"
            " WHERE conta_id = %s AND comunidade_id = %s ORDER BY data",
            (acesso.conta_alvo, acesso.comunidade.id),
        )
        itens = [_data_saida(linha) for linha in cur.fetchall()]
    return {"itens": itens, "mensagem": None if itens else MSG_SEM_DATAS}


@router.post("/datas-nao-uteis", status_code=status.HTTP_201_CREATED)
def cadastrar_data(
    dados: DadosDataNaoUtil,
    acesso: Annotated[Acesso, Depends(exigir_permissao("pontos_facultativos", "cadastrar"))],
    conexao: Annotated[Conexao, Depends(get_conexao)],
) -> dict:
    """RN78 — vale na hora para os empréstimos em aberto (RN59)."""
    data, data_fim, nome, justificativa = _valores(dados)
    with conexao.cursor() as cur:
        _recusar_sobreposicao(cur, acesso.conta_alvo, acesso.comunidade.id, data, data_fim)
        return _gravar(
            cur,
            "INSERT INTO data_nao_util (conta_id, data, data_fim, nome, justificativa) VALUES (%s, %s, %s, %s, %s)"
            " RETURNING id, conta_id, data, data_fim, nome, justificativa",
            (acesso.conta_alvo, data, data_fim, nome, justificativa),
        )


@router.put("/datas-nao-uteis/{data_id}")
def editar_data(
    data_id: UUID,
    dados: DadosDataNaoUtil,
    acesso: Annotated[Acesso, Depends(exigir_permissao("pontos_facultativos", "editar"))],
    conexao: Annotated[Conexao, Depends(get_conexao)],
) -> dict:
    with conexao.cursor() as cur:
        atual = _buscar_data(cur, data_id, acesso)
        data, data_fim, nome, justificativa = _valores(dados)
        _recusar_sobreposicao(cur, atual["conta_id"], acesso.comunidade.id, data, data_fim, sem_id=data_id)
        return _gravar(
            cur,
            "UPDATE data_nao_util SET data = %s, data_fim = %s, nome = %s, justificativa = %s WHERE id = %s"
            " RETURNING id, conta_id, data, data_fim, nome, justificativa",
            (data, data_fim, nome, justificativa, data_id),
        )


@router.delete("/datas-nao-uteis/{data_id}", status_code=status.HTTP_204_NO_CONTENT)
def excluir_data(
    data_id: UUID,
    acesso: Annotated[Acesso, Depends(exigir_permissao("pontos_facultativos", "excluir"))],
    conexao: Annotated[Conexao, Depends(get_conexao)],
) -> None:
    with conexao.cursor() as cur:
        _buscar_data(cur, data_id, acesso)
        cur.execute("DELETE FROM data_nao_util WHERE id = %s", (data_id,))
