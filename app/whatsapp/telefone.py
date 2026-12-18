"""Telefones para o WhatsApp: só dígitos, com o DDI 55 quando vier sem.

O WhatsApp às vezes identifica números brasileiros de celular sem o 9º dígito (55 11 8765-4321 em
vez de 55 11 98765-4321); por isso toda comparação usa as duas formas (`variantes`).
A mesma normalização existe em SQL (função normalizar_telefone, db/schema.sql); mude as duas juntas.
"""

import re

DDI_BRASIL = "55"


def normalizar(texto: str | None) -> str | None:
    """Só os dígitos do texto; com 10 ou 11 dígitos (DDD + número, sem DDI), acrescenta "55".

    Vazio (ou sem nenhum dígito) = None. Não valida o tamanho: "123" volta "123" (quem valida é
    `valido`). Aceita também o chatId do WhatsApp ("5511987654321@c.us" → "5511987654321").
    """
    digitos = re.sub(r"\D", "", texto or "")
    if not digitos:
        return None
    if len(digitos) in (10, 11):
        return DDI_BRASIL + digitos
    return digitos


def valido(numero: str | None) -> bool:
    """Número já normalizado é um telefone brasileiro (55 + DDD + 8 ou 9 dígitos)?"""
    return bool(numero) and numero.startswith(DDI_BRASIL) and len(numero) in (12, 13)


def variantes(numero: str) -> list[str]:
    """O número (normalizado) e a versão com/sem o 9º dígito, nesta ordem.

    Só para números brasileiros: com 13 dígitos e 9 depois do DDD → também sem o 9; com 12 dígitos
    de celular (começa com 6–9 depois do DDD) → também com o 9. Os demais voltam sozinhos.
    """
    if numero.startswith(DDI_BRASIL):
        if len(numero) == 13 and numero[4] == "9":
            return [numero, numero[:4] + numero[5:]]
        if len(numero) == 12 and numero[4] in "6789":
            return [numero, numero[:4] + "9" + numero[4:]]
    return [numero]
