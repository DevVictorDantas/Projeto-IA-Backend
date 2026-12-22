"""Nenhuma linha de log com telefone, chatId do WhatsApp nem URL com `phone=`.

`proteger_logs()` (chamada ao importar app.whatsapp.transporte, logo na subida da API) põe o filtro
`SemTelefone` nos loggers que podem receber esses dados — os da API, o de acesso do uvicorn (o
caminho do simulador tem o telefone) e o do httpx — e deixa o httpx só com avisos e erros (ele
registra cada pedido com a URL completa, e o check-exists do WAHA leva `phone=` na URL).
O filtro reescreve a mensagem (e o traceback) trocando o que parece telefone por marcadores.
"""

import logging
import re

LOGGERS = (
    "empresta_ai",
    "empresta_ai.whatsapp",
    "empresta_ai.banco",
    "uvicorn.access",
    "uvicorn.error",
    "httpx",
    "httpcore",
)

_CHAT = re.compile(r"[\w.+-]+@(?:c\.us|lid|s\.whatsapp\.net|g\.us)\b")
_PHONE = re.compile(r"phone=[^&\s\"']*")
_DIGITOS = re.compile(r"\d{10,}")


def mascarar(texto: str) -> str:
    """Troca chatIds, `phone=...` e sequências de 10 ou mais dígitos por marcadores."""
    texto = _CHAT.sub("[chat]", texto)
    texto = _PHONE.sub("[telefone]", texto)
    return _DIGITOS.sub("[telefone]", texto)


class SemTelefone(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # Mascara o modelo e cada argumento, mantendo o formato de record.args: o formatador de
        # acesso do uvicorn desempacota os 5 argumentos (cliente, método, caminho, versão, status).
        if isinstance(record.msg, str):
            record.msg = mascarar(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(mascarar(a) if isinstance(a, str) else a for a in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: mascarar(v) if isinstance(v, str) else v for k, v in record.args.items()}
        if record.exc_info and not record.exc_text:
            record.exc_text = mascarar(logging.Formatter().formatException(record.exc_info))
        elif record.exc_text:
            record.exc_text = mascarar(record.exc_text)
        return True


_FILTRO = SemTelefone()


def proteger_logs() -> None:
    """Instala o filtro (uma vez só por logger) e baixa o httpx/httpcore para WARNING."""
    for nome in LOGGERS:
        logger = logging.getLogger(nome)
        if _FILTRO not in logger.filters:
            logger.addFilter(_FILTRO)
    for nome in ("httpx", "httpcore"):
        logger = logging.getLogger(nome)
        if logger.level == logging.NOTSET or logger.level < logging.WARNING:
            logger.setLevel(logging.WARNING)
