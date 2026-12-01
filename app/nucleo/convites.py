"""Código de convite do contato (puro): 8 caracteres sem letras e números confundíveis."""

import secrets

# Sem 0/O, 1/I/L: o código é lido no celular e digitado por outra pessoa.
ALFABETO = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
TAMANHO = 8


def gerar_codigo() -> str:
    return "".join(secrets.choice(ALFABETO) for _ in range(TAMANHO))


def normalizar_codigo(texto: object) -> str:
    """Como a pessoa digitou → como fica gravado: maiúsculas, sem hífen nem espaços."""
    return "".join(str(texto or "").split()).replace("-", "").upper()


def formatar_codigo(codigo: str) -> str:
    return f"{codigo[:4]}-{codigo[4:]}"
