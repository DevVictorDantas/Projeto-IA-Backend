"""Camada de transporte: como uma mensagem da fila chega ao WhatsApp.

- TransporteSimulador: não sai nada da máquina (a tela do simulador lê a própria fila).
- TransporteWaha: WAHA (API não oficial, devlikeapro/waha) por HTTP:
  GET /api/contacts/check-exists (chatId real, muitas vezes "@lid") e depois
  POST {WAHA_URL}/api/sendText {session, chatId, text}, cabeçalho X-Api-Key.
  Antes, pergunta o número conectado (GET /api/sessions/{sessao}/me → {id: "<número>@c.us"}) e
  não envia para ele mesmo ("destino é o número conectado"). Simula alguém digitando antes de cada
  envio (POST /api/startTyping, pausa de 1 a 3 s, POST /api/stopTyping; falha aí não impede o envio).
  `situacao_da_sessao()` lê o status da sessão (GET /api/sessions/{sessao}); o envio só entrega
  com WORKING (app/whatsapp/envio.py). Resposta 429, ou com o código 463 ou 475 do WhatsApp no
  corpo, vira ErroBloqueio (o envio pausa o canal por 30 min).

Variáveis: WHATSAPP_MODO, WAHA_URL (padrão http://localhost:3000), WAHA_API_KEY, WAHA_SESSAO
(padrão "default"). Os testes usam httpx.MockTransport (nunca rede).
"""

import os
import random
import re
import time
from collections.abc import Callable
from typing import Protocol
from urllib.parse import quote

import httpx

from app.whatsapp import fila
from app.whatsapp.logs import proteger_logs
from app.whatsapp.telefone import normalizar, variantes

proteger_logs()  # nenhum telefone nos logs (httpx registra a URL do check-exists, com phone=)

WAHA_URL_PADRAO = "http://localhost:3000"
SESSAO_PADRAO = "default"
TEMPO_LIMITE = 10.0  # segundos por pedido ao WAHA
MSG_DESTINO_CONECTADO = "destino é o número conectado"
MSG_SEM_WHATSAPP = "número sem WhatsApp"
INTERVALO_MINIMO = 5.0  # segundos entre dois envios reais (RN148)
DIGITANDO_MIN, DIGITANDO_MAX = 1.0, 3.0  # pausa do "digitando", em segundos
SITUACAO_OK = "WORKING"
SITUACAO_INDISPONIVEL = "INDISPONIVEL"  # o WAHA não respondeu à consulta da sessão
_CODIGO_BLOQUEIO = re.compile(r"(?<!\d)(463|475)(?!\d)")


class ErroEnvio(Exception):
    """Falha ao entregar. definitivo=True: não adianta tentar de novo (vira Falhou na hora)."""

    def __init__(self, mensagem: str, definitivo: bool = False):
        super().__init__(mensagem)
        self.definitivo = definitivo


class ErroBloqueio(ErroEnvio):
    """O WhatsApp limitou o número (429, 463 ou 475): não gasta tentativa; o envio pausa o canal."""


class Transporte(Protocol):
    # real=True: sai da máquina (lista de permitidos, intervalo, limite por número e sessão valem)
    real: bool

    def enviar(self, telefone: str, texto: str) -> None:
        """Entrega o texto ao número (normalizado). Erro → ErroEnvio."""


class TransporteSimulador:
    """Modo simulador: a mensagem fica só no banco (a tela /simulador mostra)."""

    real = False

    def enviar(self, telefone: str, texto: str) -> None:
        return None


class TransporteWaha:
    """Envio pelo WAHA. `cliente` (httpx.Client), `dormir` e `sortear` podem ser injetados nos testes
    (para não fazer rede nem esperar de verdade)."""

    real = True

    def __init__(
        self,
        url: str,
        api_key: str = "",
        sessao: str = SESSAO_PADRAO,
        cliente: httpx.Client | None = None,
        dormir: Callable[[float], None] = time.sleep,
        sortear: Callable[[float, float], float] = random.uniform,
    ):
        self.url = url.rstrip("/")
        self.dormir = dormir
        self.sortear = sortear
        self.ultimo_envio: float | None = None  # relógio (monotonic) do último envio real; usado pelo envio
        self.sessao = sessao or SESSAO_PADRAO
        cabecalhos = {"X-Api-Key": api_key} if api_key else {}
        self.cliente = cliente or httpx.Client(base_url=self.url, timeout=TEMPO_LIMITE)
        self.cliente.headers.update(cabecalhos)
        self._conectado: str | None = None
        self._conectado_lido = False

    def numero_conectado(self) -> str | None:
        """Número do WhatsApp ligado à sessão (só dígitos), ou None se o WAHA não informar.
        Lido uma vez por instância."""
        if not self._conectado_lido:
            try:
                resposta = self.cliente.get(f"/api/sessions/{quote(self.sessao, safe='')}/me")
                dados = resposta.json() if resposta.status_code == 200 else None
                self._conectado = normalizar((dados or {}).get("id")) if isinstance(dados, dict) else None
                self._conectado_lido = True
            except (httpx.HTTPError, ValueError):
                return None  # tenta de novo na próxima mensagem
        return self._conectado

    def situacao_da_sessao(self) -> str:
        """Status da sessão no WAHA (WORKING, STOPPED, FAILED, SCAN_QR_CODE, STARTING...), em
        maiúsculas. Sem resposta válida → "INDISPONIVEL" (a fila espera)."""
        try:
            resposta = self.cliente.get(f"/api/sessions/{quote(self.sessao, safe='')}")
            dados = resposta.json() if resposta.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return SITUACAO_INDISPONIVEL
        status_ = dados.get("status") if isinstance(dados, dict) else None
        return status_.strip().upper() if isinstance(status_, str) and status_.strip() else SITUACAO_INDISPONIVEL

    def enviar(self, telefone: str, texto: str) -> None:
        conectado = self.numero_conectado()
        if conectado and conectado in variantes(telefone):
            raise ErroEnvio(MSG_DESTINO_CONECTADO, definitivo=True)
        chat_id = self.chat_id(telefone)
        self.digitando(chat_id)
        try:
            resposta = self.cliente.post(
                "/api/sendText", json={"session": self.sessao, "chatId": chat_id, "text": texto}
            )
        except httpx.HTTPError as erro:
            raise ErroEnvio(f"WAHA indisponível: {type(erro).__name__}") from erro
        if resposta.status_code == 429:
            raise ErroBloqueio(f"WAHA respondeu {resposta.status_code}")
        if resposta.status_code >= 400:
            codigo = _CODIGO_BLOQUEIO.search(resposta.text or "")
            if codigo:
                raise ErroBloqueio(f"WhatsApp bloqueou o envio ({codigo.group(1)})")
            raise ErroEnvio(f"WAHA respondeu {resposta.status_code}")

    def digitando(self, chat_id: str) -> None:
        """Mostra "digitando..." por 1 a 3 s antes do envio. Falha aqui não impede o envio."""
        corpo = {"session": self.sessao, "chatId": chat_id}
        try:
            self.cliente.post("/api/startTyping", json=corpo)
        except httpx.HTTPError:
            pass
        self.dormir(self.sortear(DIGITANDO_MIN, DIGITANDO_MAX))
        try:
            self.cliente.post("/api/stopTyping", json=corpo)
        except httpx.HTTPError:
            pass

    def chat_id(self, telefone: str) -> str:
        """Endereço do chat para enviar. O WhatsApp passou a identificar muitos contatos por LID, e
        mandar para "<número>@c.us" falha com "No LID for user"; por isso pergunta ao WAHA:
        GET /api/contacts/check-exists?phone=<número>&session=<sessao> → {numberExists, chatId}
        (o WAHA também resolve o 9º dígito). Número sem WhatsApp → ErroEnvio definitivo.
        Se o WAHA não responder isso, usa "<número>@c.us"."""
        try:
            resposta = self.cliente.get(
                "/api/contacts/check-exists", params={"phone": telefone, "session": self.sessao}
            )
            dados = resposta.json() if resposta.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            dados = None
        if isinstance(dados, dict) and "numberExists" in dados:
            if not dados["numberExists"]:
                raise ErroEnvio(MSG_SEM_WHATSAPP, definitivo=True)
            if dados.get("chatId"):
                return str(dados["chatId"])
        return f"{telefone}@c.us"

    def numero_do_lid(self, lid: str) -> str | None:
        """Número (só dígitos) de um remetente "@lid": GET /api/{sessao}/lids/{lid} → {lid, pn}.
        None se o WAHA não souber (pn null) ou falhar."""
        so_lid = lid.split("@", 1)[0]
        try:
            resposta = self.cliente.get(f"/api/{quote(self.sessao, safe='')}/lids/{quote(so_lid, safe='')}")
            dados = resposta.json() if resposta.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return None
        pn = dados.get("pn") if isinstance(dados, dict) else None
        return normalizar(pn) if pn else None


def transporte_do_modo() -> Transporte | None:
    """Transporte do WHATSAPP_MODO atual: None (desligado), TransporteSimulador ou TransporteWaha
    (WAHA_URL, WAHA_API_KEY, WAHA_SESSAO)."""
    atual = fila.modo()
    if atual == "simulador":
        return TransporteSimulador()
    if atual == "waha":
        return TransporteWaha(
            os.getenv("WAHA_URL", "").strip() or WAHA_URL_PADRAO,
            os.getenv("WAHA_API_KEY", "").strip(),
            os.getenv("WAHA_SESSAO", "").strip() or SESSAO_PADRAO,
        )
    return None
