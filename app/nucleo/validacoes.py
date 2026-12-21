"""Validações das telas de cadastro, portadas do protótipo (index.html, bloco "nucleo").

Funções puras: recebem os dados digitados (e o contexto já consultado no banco) e devolvem a
lista de mensagens de erro, na ordem da tela; lista vazia = válido. As mensagens são as da
espec (critérios de aceite e seção 9); as que a espec não define estão marcadas com LACUNA,
com o mesmo texto do protótipo.
"""

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.nucleo.datas import Situacao, fmt

CATEGORIAS = ("CD", "DVD/Blu-ray", "Video game", "Livro", "Jogo de tabuleiro", "Ferramentas", "Outros")  # RN07
ESTADOS = ("Novo", "Ótimo", "Bom", "Regular", "Danificado")  # RN08
TAMANHO_TEXTO_LIVRE = 500  # RN21, RN37, RN39, seção 8
RE_EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
RE_TELEFONE = re.compile(r"^[\d\s()+-]+$")


# ---------- conversões tolerantes (o que chega da tela pode vir como texto) ----------


def texto(valor: Any) -> str:
    """Texto sem espaços nas pontas; None vira "" (RN06: desconsidera espaços nas pontas)."""
    return "" if valor is None else str(valor).strip()


def ler_data(valor: Any) -> date | None:
    """Data no formato AAAA-MM-DD (ou já um date). None se vazia ou inválida."""
    if isinstance(valor, date):
        return valor
    if not isinstance(valor, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", valor.strip()):
        return None
    try:
        return date.fromisoformat(valor.strip())
    except ValueError:
        return None


# FORA DA ESPEC (decisão do dono): a RN17 e a RN30 dizem "sem limite máximo", mas a data limite
# (inclusive depois de renovações) vai no máximo até 31/12/2100.
ULTIMA_DATA_LIMITE = date(2100, 12, 31)
# LACUNA: a espec não define a mensagem.
MSG_PRAZO_LONGO_DEMAIS = "O prazo é longo demais: a data limite passaria do ano 2100"


def cabe_no_calendario(inicio: date, dias: int) -> bool:
    """A data limite (início + dias) fica até 31/12/2100."""
    return (ULTIMA_DATA_LIMITE - inicio).days >= dias


def inteiro_minimo_1(valor: Any) -> int | None:
    """RN17, RN30 — inteiro ≥ 1. Recusa decimais, negativos, zero e texto não numérico."""
    if isinstance(valor, bool):
        return None
    if isinstance(valor, int):
        return valor if valor >= 1 else None
    if isinstance(valor, float):
        return int(valor) if valor.is_integer() and valor >= 1 else None
    if isinstance(valor, str) and re.fullmatch(r"\s*\d+\s*", valor):
        n = int(valor)
        return n if n >= 1 else None
    return None


# ---------- HU02, HU04 — objeto ----------


def validar_objeto(nome: Any, categoria: Any, estado_conservacao: Any, observacao: Any = None) -> list[str]:
    erros = []
    n = texto(nome)
    if not n:
        erros.append("Informe o nome do objeto")  # RN06
    elif len(n) > 100:
        erros.append("O nome do objeto deve ter até 100 caracteres")  # LACUNA (RN06): mensagem não definida
    if categoria not in CATEGORIAS:
        erros.append("Informe a categoria")  # LACUNA (RN07): mensagem não definida
    if estado_conservacao not in ESTADOS:
        erros.append("Informe o estado de conservação")  # RN08
    if len(texto(observacao)) > TAMANHO_TEXTO_LIVRE:
        erros.append("A observação deve ter até 500 caracteres")  # observação do objeto (detalhes técnicos)
    return erros


# ---------- HU06, HU07 — contato ----------


def validar_contato(nome: Any, telefone: Any, email: Any, observacao: Any) -> list[str]:
    erros = []
    n = texto(nome)
    if not n:
        erros.append("Informe o nome do contato")  # RN12
    elif len(n) > 100:
        erros.append("O nome do contato deve ter até 100 caracteres")  # LACUNA (RN12): mensagem não definida
    tel = texto(telefone)
    # LACUNA (RN12): "formato válido" de telefone não definido; aceito DDD + número (10 ou 11
    # dígitos), e a mensagem "Telefone inválido" foi criada por analogia a "E-mail inválido".
    if tel and not (RE_TELEFONE.match(tel) and len(re.sub(r"\D", "", tel)) in (10, 11)):
        erros.append("Telefone inválido")
    em = texto(email)
    if em and not RE_EMAIL.match(em):
        erros.append("E-mail inválido")  # RN12, HU06
    if len(texto(observacao)) > TAMANHO_TEXTO_LIVRE:
        erros.append("A observação deve ter até 500 caracteres")  # LACUNA (seção 8): mensagem não definida
    return erros


# ---------- HU08 — empréstimo ----------


@dataclass(frozen=True)
class ContextoEmprestimo:
    """O que a validação do empréstimo precisa saber do banco."""

    hoje: date
    status_objeto: str | None  # "Disponível", "Emprestado", "Extraviado"; None = objeto não informado
    contato_informado: bool
    contato_atrasado: bool = False
    nome_contato: str = ""
    ultima_devolucao: date | None = None  # RN16


def validar_emprestimo(data_emprestimo: Any, prazo_dias: Any, observacao: Any, ctx: ContextoEmprestimo) -> list[str]:
    erros = []
    # LACUNA (RN13): mensagens para objeto, contato e data não informados não definidas.
    if ctx.status_objeto is None:
        erros.append("Informe o objeto")
    elif ctx.status_objeto != "Disponível":
        # RN14. LACUNA (seção 9): mensagem do pedido recusado não definida.
        erros.append("Este objeto não está disponível para empréstimo")
    if not ctx.contato_informado:
        erros.append("Informe o contato")
    elif ctx.contato_atrasado:
        erros.append(f"{ctx.nome_contato} tem empréstimo atrasado e não pode receber novos empréstimos")  # RN20
    d = ler_data(data_emprestimo)
    if d is None:
        erros.append("Informe a data do empréstimo")
    elif d > ctx.hoje:
        erros.append("A data do empréstimo não pode ser futura")  # RN15
    elif ctx.ultima_devolucao is not None and d < ctx.ultima_devolucao:  # RN16
        erros.append(f"Este objeto só voltou em {fmt(ctx.ultima_devolucao)}. A data do empréstimo não pode ser anterior")
    prazo = inteiro_minimo_1(prazo_dias)
    if prazo is None:
        erros.append("O prazo deve ser de pelo menos 1 dia")  # RN17
    elif d is not None and not cabe_no_calendario(d, prazo):
        erros.append(MSG_PRAZO_LONGO_DEMAIS)
    if len(texto(observacao)) > TAMANHO_TEXTO_LIVRE:
        erros.append("A observação deve ter até 500 caracteres")  # RN21 — LACUNA: mensagem não definida
    return erros


def validar_observacao(observacao: Any) -> list[str]:
    """RN21 — edição da observação de um empréstimo em aberto."""
    if len(texto(observacao)) > TAMANHO_TEXTO_LIVRE:
        return ["A observação deve ter até 500 caracteres"]  # LACUNA: mensagem não definida
    return []


# ---------- HU09 — renovação ----------


def validar_renovacao(dias_adicionais: Any, sit: Situacao, data_limite_atual: date | None = None) -> list[str]:
    erros = []
    if sit is Situacao.ATRASADO:
        erros.append("Empréstimos atrasados não podem ser renovados")  # RN29
    elif sit is not Situacao.ATIVO:
        # LACUNA (RN29): mensagem para renovar empréstimo encerrado não definida.
        erros.append("Só um empréstimo ativo pode ser renovado")
    n = inteiro_minimo_1(dias_adicionais)
    if n is None:
        erros.append("Informe pelo menos 1 dia")  # RN30
    elif data_limite_atual is not None and not cabe_no_calendario(data_limite_atual, n):
        erros.append(MSG_PRAZO_LONGO_DEMAIS)
    return erros


# ---------- HU10 — devolução ----------


def validar_devolucao(
    data_devolucao: Any,
    estado_retorno: Any,
    solicitada_pelo_dono: bool,
    justificativa: Any,
    data_emprestimo: date,
    hoje: date,
) -> list[str]:
    erros = []
    d = ler_data(data_devolucao)
    if d is None:
        erros.append("Informe a data de devolução")  # LACUNA (RN33): mensagem não definida
    elif d > hoje:
        erros.append("A data de devolução não pode ser futura")  # RN34
    elif d < data_emprestimo:
        erros.append("A devolução não pode ser anterior ao empréstimo")  # RN34
    if estado_retorno not in ESTADOS:
        erros.append("Informe o estado de conservação no retorno")  # RN33
    if solicitada_pelo_dono:  # RN37
        j = texto(justificativa)
        if not j:
            erros.append("Informe a justificativa")
        elif len(j) < 5:
            # LACUNA (RN37): mensagem não definida; mesma forma da do motivo (seção 9).
            erros.append("Informe a justificativa (mínimo de 5 caracteres)")
        elif len(j) > TAMANHO_TEXTO_LIVRE:
            erros.append("A justificativa deve ter até 500 caracteres")  # LACUNA: mensagem não definida
    return erros


# ---------- HU11 — perda ou não devolução ----------


def validar_nao_devolucao(data_prevista: Any, motivo: Any, data_emprestimo: date) -> list[str]:
    erros = []
    d = ler_data(data_prevista)
    if d is None:
        erros.append("Informe a data em que o objeto deveria ter sido devolvido")  # LACUNA (RN39)
    elif d < data_emprestimo:
        erros.append("A data não pode ser anterior ao empréstimo")  # RN40
    # LACUNA (RN39/RN40): a espec não limita essa data a hoje; data futura é aceita (como no protótipo).
    m = texto(motivo)
    if not m:
        erros.append("Informe o motivo")  # RN39
    elif len(m) < 5:
        erros.append("Informe o motivo (mínimo de 5 caracteres)")  # RN39, seção 9
    elif len(m) > TAMANHO_TEXTO_LIVRE:
        erros.append("O motivo deve ter até 500 caracteres")  # LACUNA: mensagem não definida
    return erros


# ---------- RN78 — outras datas não úteis da conta ----------

TAMANHO_NOME_DATA = 60  # RN78
TAMANHO_JUSTIFICATIVA_DATA = 200  # RN78


DIAS_MAXIMOS_PERIODO = 60


def validar_data_nao_util(data: Any, nome: Any, justificativa: Any, data_fim: Any = None) -> list[str]:
    """RN78 — data (inicial) e nome obrigatórios; data final e justificativa opcionais. Todos os erros de uma vez."""
    inicio = ler_data(data)
    erros = [] if inicio else ["Informe a data"]
    if data_fim not in (None, ""):
        fim = ler_data(data_fim)
        if fim is None:
            erros.append("Data final inválida")
        elif inicio and fim < inicio:
            erros.append("A data final não pode ser anterior à data inicial")
        elif inicio and (fim - inicio).days + 1 > DIAS_MAXIMOS_PERIODO:
            erros.append("O período deve ter no máximo 60 dias")
    return erros + validar_nome_justificativa(nome, justificativa)


def validar_nome_justificativa(nome: Any, justificativa: Any) -> list[str]:
    """RN57/RN78 — nome do feriado obrigatório (até 60) e justificativa opcional (até 200)."""
    erros = []
    nome_limpo = texto(nome)
    if not nome_limpo:
        erros.append("Informe o nome do feriado")
    elif len(nome_limpo) > TAMANHO_NOME_DATA:
        erros.append("O nome do feriado deve ter até 60 caracteres")
    if len(texto(justificativa)) > TAMANHO_JUSTIFICATIVA_DATA:
        erros.append("A justificativa deve ter até 200 caracteres")
    return erros


# ---------- HU41 — dados pessoais da conta (RN141, RN143) ----------

MSG_INFORME_NOME_COMPLETO = "Informe o nome completo"
MSG_NOME_COMPLETO_TAMANHO = "O nome completo deve ter entre 3 e 100 caracteres"
MSG_APELIDO_TAMANHO = "O apelido deve ter até 30 caracteres"
MSG_CPF_INVALIDO = "CPF inválido"
RE_CPF = re.compile(r"^(\d{3}\.?\d{3}\.?\d{3}-?\d{2})$")


def validar_nome_completo(nome: Any) -> list[str]:
    """RN141 — obrigatório, de 3 a 100 caracteres depois de tirar os espaços das pontas."""
    n = texto(nome)
    if not n:
        return [MSG_INFORME_NOME_COMPLETO]
    if not 3 <= len(n) <= 100:
        return [MSG_NOME_COMPLETO_TAMANHO]
    return []


def validar_apelido(apelido: Any) -> list[str]:
    """RN141 — opcional (vazio = sem apelido), até 30 caracteres."""
    return [MSG_APELIDO_TAMANHO] if len(texto(apelido)) > 30 else []


def normalizar_cpf(cpf: Any) -> str | None:
    """RN143 — CPF com ou sem pontuação (000.000.000-00 ou 00000000000) → os 11 dígitos, se válido
    (dígitos verificadores conferidos; todos os dígitos iguais é inválido). Inválido ou vazio → None."""
    t = texto(cpf)
    if not RE_CPF.match(t):
        return None
    d = re.sub(r"\D", "", t)
    if d == d[0] * 11:
        return None
    for tamanho in (9, 10):  # 1º dígito verificador sobre 9 dígitos, 2º sobre 10
        soma = sum(int(d[i]) * (tamanho + 1 - i) for i in range(tamanho))
        verificador = (soma * 10) % 11 % 10
        if verificador != int(d[tamanho]):
            return None
    return d


def validar_cpf(cpf: Any) -> list[str]:
    """RN143 — opcional: vazio passa; preenchido precisa ser um CPF válido."""
    return [MSG_CPF_INVALIDO] if texto(cpf) and normalizar_cpf(cpf) is None else []
