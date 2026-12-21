"""Peças comuns às rotas de dados: momento atual, erros de regra, status do objeto e textos."""

from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import psycopg2
from fastapi import HTTPException, status
from psycopg2 import sql
from psycopg2.extensions import connection as Conexao

from app.nucleo.datas import (
    DatasEmprestimo,
    FUSO_BRASILIA,
    PontosFacultativos,
    Situacao,
    dias,
    fmt,
    situacao,
    texto_prazo,
)
from app.seguranca import gerar_hash_senha

CONTATO_REMOVIDO = "Contato removido"  # RN54
TEXTO_REMOVIDO = "Texto removido junto com o contato"  # RN55
TEXTOS_LIVRES = ("observacao", "justificativa_devolucao", "motivo_nao_devolucao")  # RN55


def momento_atual() -> datetime:
    """Dependência com o instante atual. Os testes a substituem para fixar o "hoje" (seção 10)."""
    return datetime.now(UTC)


class ErroRegra(Exception):
    """Pedido recusado por regra da espec. Vira {"detail": <primeira>, "erros": [todas]}."""

    def __init__(self, erros: str | list[str], status_code: int = 422):
        self.erros = [erros] if isinstance(erros, str) else list(erros)
        self.status_code = status_code
        super().__init__(self.erros[0])


def recusar_se(erros: list[str], status_code: int = 422) -> None:
    if erros:
        raise ErroRegra(erros, status_code)


# ---------- pontos facultativos (RN57) e outras datas não úteis (RN78) por conta ----------


# Padrão de quem não tem participação na comunidade (mesmos padrões da tabela participacao).
PONTOS_PADRAO = {"carnaval_nao_util": True, "cinzas_nao_util": False, "corpus_christi_nao_util": True}


def confs_das_contas(cur, conta_ids: Iterable[UUID], comunidade_id: UUID) -> dict[UUID, PontosFacultativos]:
    """Calendário de cada conta NA COMUNIDADE (RN57, RN78, RN97).

    Os 3 pontos facultativos vêm da participação da conta na comunidade; as outras datas não
    úteis e as datas de ponto editadas já vêm filtradas pelo RLS, e o filtro por comunidade_id
    fica também no código (as duas camadas). Conta sem participação usa os padrões.
    """
    ids = list({*conta_ids})
    if not ids:
        return {}
    cur.execute(
        "SELECT conta_id, carnaval_nao_util, cinzas_nao_util, corpus_christi_nao_util FROM participacao"
        " WHERE comunidade_id = %s AND conta_id = ANY(%s)",
        (comunidade_id, ids),
    )
    pontos = {linha["conta_id"]: linha for linha in cur.fetchall()}
    cur.execute(  # RN78
        "SELECT conta_id, data, data_fim FROM data_nao_util WHERE comunidade_id = %s AND conta_id = ANY(%s)",
        (comunidade_id, ids),
    )
    outras: dict[UUID, set] = {}
    for linha in cur.fetchall():  # período: todos os dias, da data inicial à final
        dias_do_periodo = ((linha["data_fim"] or linha["data"]) - linha["data"]).days + 1
        outras.setdefault(linha["conta_id"], set()).update(linha["data"] + timedelta(days=n) for n in range(dias_do_periodo))
    cur.execute(
        "SELECT conta_id, chave, ano, datas FROM ponto_facultativo_data WHERE comunidade_id = %s AND conta_id = ANY(%s)",
        (comunidade_id, ids),
    )
    editadas: dict[UUID, dict] = {}  # RN57: datas de ponto editadas para um ano
    for linha in cur.fetchall():
        editadas.setdefault(linha["conta_id"], {})[(linha["chave"], linha["ano"])] = tuple(linha["datas"])
    confs = {}
    for conta_id in ids:
        linha = pontos.get(conta_id, PONTOS_PADRAO)
        confs[conta_id] = PontosFacultativos(
            carnaval=linha["carnaval_nao_util"],
            cinzas=linha["cinzas_nao_util"],
            corpus_christi=linha["corpus_christi_nao_util"],
            outras_datas=frozenset(outras.get(conta_id, ())),
            datas_editadas=editadas.get(conta_id, {}),
        )
    return confs


# ---------- conta e participação (usadas por criar conta, contas, comunidades e participações) ----------

MSG_EMAIL_USADO = "Já existe uma conta com este e-mail"  # RN02
MSG_USERNAME_USADO = "Já existe uma conta com este nome de usuário"  # RN74
MSG_CPF_USADO = "Este CPF já está em uso por outra conta"  # RN143


def gravar_conta(
    conexao: Conexao,
    email: str,
    username: str,
    senha: str,
    nome_completo: str | None = None,
    apelido: str | None = None,
    cpf: str | None = None,
) -> dict:
    """Grava só a conta, já validada (ativa, RN66). E-mail, usuário ou CPF repetido vira 409 com a
    mensagem da espec. A participação é gravada à parte (gravar_participacao). Os dados pessoais
    (RN141, RN143) só vêm do criar conta do visitante; a plataforma (POST /contas) não os envia."""
    try:
        with conexao.cursor() as cur:
            cur.execute(
                "INSERT INTO conta (email, username, senha_hash, nome_completo, apelido, cpf) VALUES (%s, %s, %s, %s, %s, %s)"
                " RETURNING id, email, username, ativa, administrador_plataforma, criado_em",
                (email, username, gerar_hash_senha(senha), nome_completo, apelido, cpf),
            )
            return cur.fetchone()
    except psycopg2.errors.UniqueViolation as erro:
        # O índice único do banco é a garantia final, inclusive com dois cadastros ao mesmo tempo.
        if erro.diag.constraint_name == "conta_username_unico":
            raise HTTPException(status.HTTP_409_CONFLICT, MSG_USERNAME_USADO) from None
        if erro.diag.constraint_name == "conta_cpf_unico":
            raise HTTPException(status.HTTP_409_CONFLICT, MSG_CPF_USADO) from None
        raise HTTPException(status.HTTP_409_CONFLICT, MSG_EMAIL_USADO) from None


def gravar_participacao(conexao: Conexao, conta_id: UUID, comunidade_id: UUID, papel: str, situacao: str) -> dict:
    """Grava a participação da conta na comunidade (Pendente, Aprovada ou Suspensa). Fora do
    Pendente, a decisão fica datada (decidido_em)."""
    with conexao.cursor() as cur:
        cur.execute(
            "INSERT INTO participacao (conta_id, comunidade_id, papel, situacao, decidido_em)"
            " VALUES (%s, %s, %s, %s, CASE WHEN %s <> 'Pendente' THEN now() END)"
            " RETURNING id, conta_id, comunidade_id, papel::text AS papel, situacao::text AS situacao, pedido_em",
            (conta_id, comunidade_id, papel, situacao, situacao),
        )
        return cur.fetchone()


NOME_USO_PESSOAL = "Uso pessoal"  # nome exibido; o gravado é "Uso pessoal de <username>"


def criar_uso_pessoal(conexao: Conexao, conta_id: UUID, username: str) -> dict:
    """Garante o uso pessoal da conta: uma comunidade `pessoal`, com as permissões padrão e a conta
    como única participante, Aprovada e Administradora. Devolve {id, criada}; se já existe, não
    muda nada (idempotente; o índice único parcial é a garantia com dois pedidos ao mesmo tempo)."""
    with conexao.cursor() as cur:
        cur.execute(
            "INSERT INTO comunidade (nome, pessoal, dono_pessoal_id) VALUES (%s, true, %s)"
            " ON CONFLICT (dono_pessoal_id) WHERE pessoal DO NOTHING RETURNING id",
            (f"{NOME_USO_PESSOAL} de {username}", conta_id),
        )
        nova = cur.fetchone()
        if nova is None:
            cur.execute("SELECT id FROM comunidade WHERE pessoal AND dono_pessoal_id = %s", (conta_id,))
            return {"id": cur.fetchone()["id"], "criada": False}
        cur.execute("SELECT criar_permissoes_padrao(%s)", (nova["id"],))
    gravar_participacao(conexao, conta_id, nova["id"], "Administrador", "Aprovada")
    return {"id": nova["id"], "criada": True}


# ---------- empréstimo ----------


def datas_de(linha: dict) -> DatasEmprestimo:
    """Linha da tabela emprestimo → campos usados pelos cálculos de data."""
    return DatasEmprestimo(
        data_emprestimo=linha["data_emprestimo"],
        data_limite=linha["data_limite"],
        encerramento=Situacao(linha["encerramento"]) if linha.get("encerramento") else None,
        data_devolucao=linha.get("data_devolucao"),
        data_prevista_devolucao=linha.get("data_prevista_devolucao"),
        dias_atraso_devolucao=linha.get("dias_atraso_devolucao"),
        cancelado=linha.get("cancelado_em") is not None,
    )


def texto_prazo_lista(
    emp: DatasEmprestimo, hoje: date, conf: PontosFacultativos, cancelado_em: datetime | None = None
) -> str:
    """Coluna "Data limite" da lista de empréstimos (RN23, RN28), como no protótipo."""
    if emp.cancelado:
        return f"{fmt(emp.data_limite)} — cancelado em {fmt(cancelado_em.astimezone(FUSO_BRASILIA).date())}"
    if emp.encerramento is None:
        return f"{fmt(emp.data_limite)} — {texto_prazo(emp, hoje, conf)}"
    if emp.encerramento is Situacao.DEVOLVIDO:
        atraso = emp.dias_atraso_devolucao or 0
        sufixo = f", com atraso de {dias(atraso)}" if atraso > 0 else ""
        return f"{fmt(emp.data_limite)} — devolvido em {fmt(emp.data_devolucao)}{sufixo}"
    return f"{fmt(emp.data_limite)} — deveria ter sido devolvido em {fmt(emp.data_prevista_devolucao)}"


def textos_livres(linha: dict) -> dict[str, str | None]:
    """Observação, justificativa e motivo, trocando os apagados com o contato pelo aviso da RN55."""
    removidos = set(linha.get("textos_removidos") or [])
    return {campo: TEXTO_REMOVIDO if campo in removidos else linha.get(campo) for campo in TEXTOS_LIVRES}


# ---------- objeto (RN10) ----------


def status_objeto(
    aberto: DatasEmprestimo | None,
    nome_contato_aberto: str | None,
    ultimo_encerramento: str | None,
    hoje: date,
    conf: PontosFacultativos,
) -> dict:
    """Status calculado do objeto e o texto exibido na lista e no detalhe (RN10, RN41)."""
    if aberto is not None:
        atrasado = situacao(aberto, hoje, conf) is Situacao.ATRASADO
        texto = f"Emprestado — com {nome_contato_aberto or CONTATO_REMOVIDO} até {fmt(aberto.data_limite)}"
        return {"status": "Emprestado", "atrasado": atrasado, "texto": texto + (" (atrasado)" if atrasado else "")}
    if ultimo_encerramento == Situacao.NAO_DEVOLVIDO:
        return {"status": "Extraviado", "atrasado": False, "texto": "Extraviado"}  # RN41, D30
    return {"status": "Disponível", "atrasado": False, "texto": "Disponível"}


# SQL que traz, para cada objeto, o empréstimo em aberto (RN05: no máximo um) e o encerramento do
# empréstimo mais recente. LACUNA (RN10, RN50): desempate por ordem de registro.
SQL_OBJETOS_COM_STATUS = """
    SELECT o.id, o.conta_id, o.nome, o.categoria, o.estado_conservacao, o.observacao, o.criado_em,
           ab.id AS emprestimo_aberto_id, ab.data_emprestimo, ab.data_limite,
           nome_exibido_contato(ct.nome, ct.conta_ligada_id) AS contato_nome,  -- RN142
           ult.encerramento AS ultimo_encerramento, fo.atualizada_em AS foto_atualizada_em
    FROM objeto o
    LEFT JOIN objeto_foto fo ON fo.objeto_id = o.id
    LEFT JOIN emprestimo ab ON ab.objeto_id = o.id AND ab.encerramento IS NULL AND ab.cancelado_em IS NULL
    LEFT JOIN contato ct ON ct.id = ab.contato_id
    LEFT JOIN LATERAL (
        SELECT e.encerramento FROM emprestimo e WHERE e.objeto_id = o.id AND e.cancelado_em IS NULL
        ORDER BY e.data_emprestimo DESC, e.criado_em DESC LIMIT 1
    ) ult ON true
    WHERE {filtro}
"""


def consulta(base: str, filtro: str | sql.Composable, sufixo: str = "") -> sql.Composed:
    """Completa uma consulta base (com o marcador {filtro}) sem concatenar texto vindo de fora.

    filtro e sufixo são sempre trechos fixos do código (ou o filtro_conta do Acesso); os valores
    continuam indo como parâmetros %s.
    """
    trecho = filtro if isinstance(filtro, sql.Composable) else sql.SQL(filtro)
    return sql.SQL(base).format(filtro=trecho) + sql.SQL(sufixo)


def objeto_com_status(linha: dict, hoje: date, conf: PontosFacultativos) -> dict:
    aberto = None
    if linha["emprestimo_aberto_id"] is not None:
        aberto = DatasEmprestimo(data_emprestimo=linha["data_emprestimo"], data_limite=linha["data_limite"])
    st = status_objeto(aberto, linha["contato_nome"], linha["ultimo_encerramento"], hoje, conf)
    return {
        "id": linha["id"],
        "conta_id": linha["conta_id"],
        "nome": linha["nome"],
        "categoria": linha["categoria"],
        "estado_conservacao": linha["estado_conservacao"],
        "observacao": linha["observacao"],
        "status": st["status"],
        "status_texto": st["texto"],
        "atrasado": st["atrasado"],
        "emprestimo_aberto_id": linha["emprestimo_aberto_id"],
        "foto_atualizada_em": linha["foto_atualizada_em"],  # RN79: versão da foto; None = sem foto
    }


# ---------- filtro por situação do objeto (vitrine da comunidade e /objetos) ----------

SITUACOES_OBJETO = ("Disponível", "Emprestado", "Extraviado")
MSG_SITUACAO_OBJETO_INVALIDA = "Situação inválida: use Disponível, Emprestado ou Extraviado"


def situacoes_de_objeto(valores: list[str] | None) -> set[str] | None:
    """Valida o filtro `situacao` repetível. Vazio ou ausente = sem filtro (None); inválido = 422."""
    marcadas = {v for v in (valores or []) if v != ""}
    if any(v not in SITUACOES_OBJETO for v in marcadas):
        raise ErroRegra(MSG_SITUACAO_OBJETO_INVALIDA)
    return None if not marcadas or len(marcadas) == len(SITUACOES_OBJETO) else marcadas  # os três = sem filtro
