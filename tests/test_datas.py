"""Testes de aceite das regras de data (espec, seção 10).

Portados do bloco <script id="testes"> do protótipo: exemplos da seção 7, casos de borda da
seção 9 e cenários datados das histórias de usuário.
"""

from dataclasses import replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.nucleo.datas import (
    CONF_SUGERIDA,
    DatasEmprestimo,
    Situacao,
    dias_atraso_devolucao,
    hoje_brasilia,
    pascoa,
    prazo_proximo,
    situacao,
    tempo_emprestado,
    texto_painel,
    texto_prazo,
    vencimento_efetivo,
)

S = CONF_SUGERIDA
TOLERANCIA_06_11 = "Prazo venceu em 06/11/2026; devolução sem atraso até 09/11/2026"


def emp(data_limite: date, **extra) -> DatasEmprestimo:
    return DatasEmprestimo(data_emprestimo=date(2026, 11, 2), data_limite=data_limite, **extra)


# Seção 7 — exemplos de vencimento efetivo (RN26), com a sugestão inicial (RN58)
@pytest.mark.parametrize(
    ("data_limite", "esperado"),
    [
        pytest.param(date(2026, 11, 17), date(2026, 11, 17), id="terça seguida de dia útil"),
        pytest.param(date(2026, 11, 6), date(2026, 11, 9), id="sexta → segunda"),
        pytest.param(date(2026, 11, 19), date(2026, 11, 23), id="quinta, sexta 20/11 feriado"),
        pytest.param(date(2026, 11, 15), date(2026, 11, 16), id="domingo"),
        pytest.param(date(2026, 4, 2), date(2026, 4, 6), id="véspera da Sexta-feira Santa"),
        pytest.param(date(2026, 2, 13), date(2026, 2, 18), id="antes do Carnaval"),
        pytest.param(date(2026, 6, 3), date(2026, 6, 5), id="véspera de Corpus Christi"),
    ],
)
def test_vencimento_efetivo_secao_7(data_limite, esperado):
    assert vencimento_efetivo(data_limite, S) == esperado


def test_hu16_carnaval_desmarcado():
    assert vencimento_efetivo(date(2026, 2, 13), replace(S, carnaval=False)) == date(2026, 2, 16)


def test_hu16_cinzas_marcada():
    assert vencimento_efetivo(date(2026, 2, 13), replace(S, cinzas=True)) == date(2026, 2, 19)


def test_rn25_pascoa_2026():
    assert pascoa(2026) == date(2026, 4, 5)


# RN24 / RN27
def test_rn24_no_dia_do_vencimento_ainda_ativo():
    assert situacao(emp(date(2026, 11, 17)), date(2026, 11, 17), S) is Situacao.ATIVO


def test_rn24_no_dia_seguinte_ja_atrasado():
    assert situacao(emp(date(2026, 11, 17)), date(2026, 11, 18), S) is Situacao.ATRASADO


# RN22 / HU08 — fuso de Lisboa: 01:00 de 03/11 em Lisboa = 22:00 de 02/11 em Brasília
def test_hu08_hoje_no_horario_de_brasilia():
    agora_lisboa = datetime(2026, 11, 3, 1, 0, tzinfo=ZoneInfo("Europe/Lisbon"))
    assert hoje_brasilia(agora_lisboa) == date(2026, 11, 2)


def test_rn22_instante_sem_fuso_e_recusado():
    with pytest.raises(ValueError):
        hoje_brasilia(datetime(2026, 11, 3, 1, 0))


# RN23 / HU08 / HU09
def test_hu08_faltam_15_dias():
    assert texto_prazo(emp(date(2026, 11, 17)), date(2026, 11, 2), S) == "faltam 15 dias"


def test_hu08_retroativo_ja_atrasado():
    data_limite = date(2026, 10, 10) + timedelta(days=10)
    assert texto_prazo(emp(data_limite), date(2026, 11, 2), S) == "Atrasado há 13 dias"


def test_hu09_renovacao_soma_dias_a_data_limite():
    assert date(2026, 11, 17) + timedelta(days=10) == date(2026, 11, 27)


# HU10 / HU14 / RN36 / RN52
@pytest.mark.parametrize(
    ("devolucao", "data_limite", "esperado"),
    [
        pytest.param(date(2026, 11, 20), date(2026, 11, 17), 3, id="HU10 atraso de 3 dias"),
        pytest.param(date(2026, 11, 9), date(2026, 11, 6), 0, id="HU10 sexta → segunda sem atraso"),
        pytest.param(date(2026, 11, 23), date(2026, 11, 19), 0, id="HU10 feriado após a data limite"),
        pytest.param(date(2026, 9, 10), date(2026, 9, 8), 2, id="HU14 atraso de 2 dias"),
    ],
)
def test_dias_atraso_devolucao(devolucao, data_limite, esperado):
    assert dias_atraso_devolucao(devolucao, data_limite, S) == esperado


def test_hu14_nove_dias_emprestado():
    e = DatasEmprestimo(
        data_emprestimo=date(2026, 9, 1), data_limite=date(2026, 9, 8),
        encerramento=Situacao.DEVOLVIDO, data_devolucao=date(2026, 9, 10),
    )
    assert tempo_emprestado(e, date(2026, 11, 2)) == 9


# HU12 / HU13 / HU15
def test_hu12_texto_na_tolerancia():
    assert texto_prazo(emp(date(2026, 11, 6)), date(2026, 11, 7), S) == TOLERANCIA_06_11


def test_hu13_vence_em_2_dias():
    assert texto_painel(emp(date(2026, 11, 17)), date(2026, 11, 15), S) == "vence em 2 dias"


def test_hu13_vence_hoje():
    assert texto_painel(emp(date(2026, 11, 17)), date(2026, 11, 17), S) == "vence hoje"


def test_hu13_fora_da_janela():
    assert prazo_proximo(emp(date(2026, 11, 17)), date(2026, 11, 14), S) is False


def test_hu13_tolerancia_no_painel():
    e = emp(date(2026, 11, 6))
    assert prazo_proximo(e, date(2026, 11, 8), S)
    assert texto_painel(e, date(2026, 11, 8), S) == TOLERANCIA_06_11


def test_hu15_atrasado_ha_1_dia():
    assert texto_prazo(emp(date(2026, 11, 17)), date(2026, 11, 18), S) == "Atrasado há 1 dia"


def test_hu15_atrasado_ha_2_dias():
    assert texto_prazo(emp(date(2026, 11, 17)), date(2026, 11, 19), S) == "Atrasado há 2 dias"


def test_hu15_tolerancia_nao_e_atraso():
    assert situacao(emp(date(2026, 11, 6)), date(2026, 11, 7), S) is Situacao.ATIVO
