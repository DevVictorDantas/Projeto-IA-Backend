"""Cálculos de data do Empresta Aí: feriados, vencimento efetivo, situação e textos de prazo.

Portado do bloco <script id="nucleo"> do protótipo (index.html). Toda função recebe "hoje"
(ou o instante atual) como parâmetro e nunca lê o relógio (espec, seção 10 — Testabilidade).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import StrEnum
from functools import lru_cache
from zoneinfo import ZoneInfo

FUSO_BRASILIA = ZoneInfo("America/Sao_Paulo")  # RN22


@dataclass(frozen=True)
class PontosFacultativos:
    """Quais pontos facultativos o dono marcou como dia não útil (RN57) e as outras datas
    não úteis que ele cadastrou (RN78)."""

    carnaval: bool = True
    cinzas: bool = False
    corpus_christi: bool = True
    outras_datas: frozenset[date] = frozenset()  # RN78
    # RN57: datas de um ponto editadas pelo dono para um ano, (chave, ano) → datas. Valem só naquele
    # ano; nos outros, as datas do ponto continuam calculadas.
    datas_editadas: Mapping[tuple[str, int], tuple[date, ...]] = field(default_factory=dict)


CONF_SUGERIDA = PontosFacultativos()  # RN58


class Situacao(StrEnum):
    """Situação do empréstimo (seção 7). Ativo e Atrasado são calculados; os outros são gravados."""

    ATIVO = "Ativo"
    ATRASADO = "Atrasado"
    DEVOLVIDO = "Devolvido"
    NAO_DEVOLVIDO = "Não devolvido"
    CANCELADO = "Cancelado"  # gravado em cancelado_em; vale antes de qualquer outra situação


class SituacaoFiltro(StrEnum):
    """Rótulos do filtro da lista de empréstimos (RN42)."""

    VIGENTE = "Vigente"
    ATRASADO = "Atrasado"
    ENCERRADO = "Encerrado"
    CANCELADO = "Cancelado"


@dataclass(frozen=True)
class DatasEmprestimo:
    """Os campos de um empréstimo que os cálculos de data usam (seção 8)."""

    data_emprestimo: date
    data_limite: date
    encerramento: Situacao | None = None  # None = em aberto
    data_devolucao: date | None = None
    data_prevista_devolucao: date | None = None
    dias_atraso_devolucao: int | None = None
    cancelado: bool = False  # cancelado_em preenchido: deixa de contar para tudo


# ---------- utilidades ----------

def dias(n: int) -> str:
    return "1 dia" if n == 1 else f"{n} dias"


def fmt(d: date) -> str:
    """Datas no formato DD/MM/AAAA (seção 10 — Usabilidade)."""
    return d.strftime("%d/%m/%Y")


def hoje_brasilia(agora: datetime) -> date:
    """RN22 — "hoje" é a data em Brasília, qualquer que seja o fuso de quem chama."""
    if agora.tzinfo is None:
        raise ValueError("O instante atual precisa ter fuso horário")
    return agora.astimezone(FUSO_BRASILIA).date()


# ---------- RN25 — feriados e pontos facultativos, calculados para qualquer ano ----------

def pascoa(ano: int) -> date:
    """Domingo de Páscoa (algoritmo de Meeus/Jones/Butcher)."""
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    dia = (h + l - 7 * m + 114) % 31 + 1
    return date(ano, mes, dia)


@lru_cache(maxsize=64)
def feriados_nacionais(ano: int) -> dict[date, str]:
    # LACUNA (seções 3 e 5, RN25): a espec não lista os feriados nacionais; usada a lista legal
    # (Leis 662/1949, 6.802/1980, 10.607/2002 e 14.759/2023) mais a Sexta-feira Santa.
    feriados = {
        date(ano, 1, 1): "Confraternização Universal",
        date(ano, 4, 21): "Tiradentes",
        date(ano, 5, 1): "Dia do Trabalho",
        date(ano, 9, 7): "Independência do Brasil",
        date(ano, 10, 12): "Nossa Senhora Aparecida",
        date(ano, 11, 2): "Finados",
        date(ano, 11, 15): "Proclamação da República",
        date(ano, 12, 25): "Natal",
    }
    if ano >= 2024:
        feriados[date(ano, 11, 20)] = "Dia Nacional de Zumbi e da Consciência Negra"
    feriados[pascoa(ano) - timedelta(days=2)] = "Sexta-feira Santa"  # feriado móvel
    return feriados


@lru_cache(maxsize=64)
def pontos_facultativos(ano: int) -> dict[str, tuple[date, ...]]:
    p = pascoa(ano)
    return {
        "carnaval": (p - timedelta(days=48), p - timedelta(days=47)),
        "cinzas": (p - timedelta(days=46),),
        "corpus_christi": (p + timedelta(days=60),),
    }


def datas_do_ponto(chave: str, ano: int, conf: PontosFacultativos) -> tuple[date, ...]:
    """RN57 — datas de um ponto facultativo no ano: as editadas pelo dono, ou as calculadas."""
    return conf.datas_editadas.get((chave, ano), pontos_facultativos(ano)[chave])


def eh_dia_util(d: date, conf: PontosFacultativos) -> bool:
    """RN25 — segunda a sexta, exceto feriados nacionais, pontos facultativos marcados (RN57)
    e outras datas não úteis cadastradas (RN78)."""
    if d.weekday() >= 5:  # sábado ou domingo
        return False
    if d in feriados_nacionais(d.year):  # feriado nacional nunca é desmarcável (RN57)
        return False
    for chave, marcado in (("carnaval", conf.carnaval), ("cinzas", conf.cinzas), ("corpus_christi", conf.corpus_christi)):
        if marcado and d in datas_do_ponto(chave, d.year, conf):
            return False
    if d in conf.outras_datas:  # RN78
        return False
    return True


# ---------- RN26 — vencimento efetivo ----------

def vencimento_efetivo(data_limite: date, conf: PontosFacultativos) -> date:
    um_dia = timedelta(days=1)
    if eh_dia_util(data_limite, conf) and eh_dia_util(data_limite + um_dia, conf):
        return data_limite
    d = data_limite + um_dia
    while not eh_dia_util(d, conf):
        d += um_dia
    return d


# ---------- situação (seção 7, D05) ----------

def situacao(emp: DatasEmprestimo, hoje: date, conf: PontosFacultativos) -> Situacao:
    """RN24/RN27 — vence às 23:59 de Brasília; atrasado a partir das 00:00 do dia seguinte.

    Como "hoje" já é a data de Brasília (RN22), basta comparar datas.
    """
    if emp.cancelado:
        return Situacao.CANCELADO
    if emp.encerramento is not None:
        return emp.encerramento
    return Situacao.ATRASADO if hoje > vencimento_efetivo(emp.data_limite, conf) else Situacao.ATIVO


def situacao_filtro(sit: Situacao) -> SituacaoFiltro:  # RN42
    if sit is Situacao.ATIVO:
        return SituacaoFiltro.VIGENTE
    if sit is Situacao.ATRASADO:
        return SituacaoFiltro.ATRASADO
    if sit is Situacao.CANCELADO:
        return SituacaoFiltro.CANCELADO
    return SituacaoFiltro.ENCERRADO


def em_tolerancia(emp: DatasEmprestimo, hoje: date, conf: PontosFacultativos) -> bool:
    return situacao(emp, hoje, conf) is Situacao.ATIVO and hoje > emp.data_limite


def dias_atraso_aberto(emp: DatasEmprestimo, hoje: date, conf: PontosFacultativos) -> int:
    """RN28 / D21 — contados a partir do vencimento efetivo."""
    return (hoje - vencimento_efetivo(emp.data_limite, conf)).days


def texto_prazo(emp: DatasEmprestimo, hoje: date, conf: PontosFacultativos) -> str:
    """RN23 + RN28 — texto de prazo de um empréstimo em aberto."""
    if situacao(emp, hoje, conf) is Situacao.ATRASADO:
        return f"Atrasado há {dias(dias_atraso_aberto(emp, hoje, conf))}"  # RN28
    faltam = (emp.data_limite - hoje).days  # RN23: data limite − hoje
    if faltam < 0:  # RN28: tolerância
        venc = vencimento_efetivo(emp.data_limite, conf)
        return f"Prazo venceu em {fmt(emp.data_limite)}; devolução sem atraso até {fmt(venc)}"
    if faltam == 0:
        return "vence hoje"
    # LACUNA (RN23): a espec só mostra o plural ("faltam 15 dias"); para 1 dia, "falta 1 dia".
    return "falta 1 dia" if faltam == 1 else f"faltam {faltam} dias"


def prazo_proximo(emp: DatasEmprestimo, hoje: date, conf: PontosFacultativos) -> bool:
    """RN45 — ativo e hoje ≥ data limite − 2 dias, até o vencimento efetivo."""
    return situacao(emp, hoje, conf) is Situacao.ATIVO and hoje >= emp.data_limite - timedelta(days=2)


def texto_painel(emp: DatasEmprestimo, hoje: date, conf: PontosFacultativos) -> str:
    """RN46 — texto do aviso em "Vencem em breve"."""
    faltam = (emp.data_limite - hoje).days
    if faltam == 2:
        return "vence em 2 dias"
    if faltam == 1:
        return "vence amanhã"
    if faltam == 0:
        return "vence hoje"
    return texto_prazo(emp, hoje, conf)  # tolerância: texto da RN28


def dias_atraso_devolucao(data_devolucao: date, data_limite: date, conf: PontosFacultativos) -> int:
    """RN36 — dias de atraso da devolução, gravados no momento do registro."""
    return max(0, (data_devolucao - vencimento_efetivo(data_limite, conf)).days)


def tempo_emprestado(emp: DatasEmprestimo, hoje: date) -> int:
    """RN52 — dias corridos entre o empréstimo e o encerramento (ou hoje, se em aberto).
    Cancelado não tem tempo emprestado: 0."""
    if emp.cancelado:
        return 0
    if emp.encerramento is Situacao.DEVOLVIDO:
        fim = emp.data_devolucao
    elif emp.encerramento is Situacao.NAO_DEVOLVIDO:
        fim = emp.data_prevista_devolucao
    else:
        fim = hoje
    return (fim - emp.data_emprestimo).days


def houve_atraso(emp: DatasEmprestimo, hoje: date, conf: PontosFacultativos) -> str:
    """RN53 — texto da coluna "Houve atraso" do histórico (cancelado: "Não")."""
    if emp.cancelado:
        return "Não"
    if emp.encerramento is Situacao.NAO_DEVOLVIDO:
        return "Não devolvido"
    if emp.encerramento is Situacao.DEVOLVIDO:
        n = emp.dias_atraso_devolucao or 0
        return f"Sim, {dias(n)}" if n > 0 else "Não"
    if situacao(emp, hoje, conf) is Situacao.ATRASADO:
        return f"Sim, {dias(dias_atraso_aberto(emp, hoje, conf))}"
    return "Não"
