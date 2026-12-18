"""Camada de transporte: como uma mensagem da fila chega ao WhatsApp.

- TransporteSimulador: não sai nada da máquina (a tela do simulador lê a própria fila).
- TransporteWaha: WAHA (API não oficial, devlikeapro/waha) por HTTP:
  GET /api/contacts/check-exists (chatId real, muitas vezes "@lid") e depois
  POST {WAHA_URL}/api/sendText {session, chatId, text}, cabeçalho X-Api-Key.
  Antes, pergunta o número conectado (GET /api/sessions/{sessao}/me → {id: "<número>@c.us"}) e
  não envia para ele mesmo ("destino é o número conectado").

Variáveis: WHATSAPP_MODO, WAHA_URL (padrão http://localhost:3000), WAHA_API_KEY, WAHA_SESSAO
(padrão "default"). Os testes usam httpx.MockTransport (nunca rede).
"""

import os
from typing import Protocol
from urllib.parse import quote

import httpx

from app.whatsapp import fila
from app.whatsapp.telefone import normalizar, variantes

WAHA_URL_PADRAO = "http://localhost:3000"
SESSAO_PADRAO = "default"
TEMPO_LIMITE = 10.0  # segundos por pedido ao WAHA
MSG_DESTINO_CONECTADO = "destino é o número conectado"
MSG_SEM_WHATSAPP = "número sem WhatsApp"


class ErroEnvio(Exception):
    """Falha ao entregar. definitivo=True: não adianta tentar de novo (vira Falhou na hora)."""

    def __init__(self, mensagem: str, definitivo: bool = False):
        super().__init__(mensagem)
        self.definitivo = definitivo


class Transporte(Protocol):
    def enviar(self, telefone: str, texto: str) -> None:
        """Entrega o texto ao número (normalizado). Erro → ErroEnvio."""


class TransporteSimulador:
    """Modo simulador: a mensagem fica só no banco (a tela /simulador mostra)."""

    def enviar(self, telefone: str, texto: str) -> None:
        return None


class TransporteWaha:
    """Envio pelo WAHA. `cliente` (httpx.Client) pode ser injetado nos testes."""

    def __init__(self, url: str, api_key: str = "", sessao: str = SESSAO_PADRAO, cliente: httpx.Client | None = None):
        self.url = url.rstrip("/")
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

    def enviar(self, telefone: str, texto: str) -> None:
        conectado = self.numero_conectado()
        if conectado and conectado in variantes(telefone):
            raise ErroEnvio(MSG_DESTINO_CONECTADO, definitivo=True)
        chat_id = self.chat_id(telefone)
        try:
            resposta = self.cliente.post(
                "/api/sendText", json={"session": self.sessao, "chatId": chat_id, "text": texto}
            )
        except httpx.HTTPError as erro:
            raise ErroEnvio(f"WAHA indisponível: {type(erro).__name__}") from erro
        if resposta.status_code >= 400:
            raise ErroEnvio(f"WAHA respondeu {resposta.status_code}")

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
