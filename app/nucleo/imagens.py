"""RN79 — tratamento da foto do objeto: valida, gira pelo EXIF, reduz e grava em WebP sem metadados.

Função pura (bytes → bytes), sem banco nem HTTP. O tipo informado pelo navegador não vale como
prova: o formato é conferido pelo conteúdo do arquivo.
"""

import io
import warnings
from dataclasses import dataclass

from PIL import Image, ImageOps

from app.servicos import ErroRegra

MSG_FORMATO_FOTO = "A foto deve ser uma imagem JPEG, PNG ou WebP"
MSG_TAMANHO_FOTO = "A foto deve ter até 5 MB"
TAMANHO_MAXIMO_FOTO = 5 * 1024 * 1024
LADO_MAXIMO_FOTO = 1024
QUALIDADE_WEBP = 80
# Limite contra "bombas de descompressão" (arquivo pequeno que vira uma imagem enorme na memória).
# 25 milhões de pixels cobre as câmeras de celular no modo normal; uma foto de 48 MP passaria de 5 MB.
PIXELS_MAXIMOS = 25_000_000
# JPEG grande é decodificado já reduzido (draft), para gastar pouca memória no servidor.
LADO_RASCUNHO_JPEG = 2 * LADO_MAXIMO_FOTO
# MPO é o JPEG com várias imagens que alguns celulares gravam; a primeira imagem é a foto.
FORMATOS_ACEITOS = {"JPEG", "MPO", "PNG", "WEBP"}


@dataclass(frozen=True)
class FotoTratada:
    conteudo: bytes
    largura: int
    altura: int


def _abrir(dados: bytes) -> Image.Image:
    """Abre e decodifica a imagem inteira; qualquer falha vira a mensagem de formato."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(dados)) as conferida:
                if conferida.format not in FORMATOS_ACEITOS:
                    raise ErroRegra(MSG_FORMATO_FOTO)
                if conferida.width * conferida.height > PIXELS_MAXIMOS:
                    raise ErroRegra(MSG_FORMATO_FOTO)
                conferida.verify()
            img = Image.open(io.BytesIO(dados))  # verify() inutiliza o objeto; reabre para decodificar
            if img.format in ("JPEG", "MPO"):
                img.draft("RGB", (LADO_RASCUNHO_JPEG, LADO_RASCUNHO_JPEG))
            img.load()
            return img
    except ErroRegra:
        raise
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning) as erro:
        raise ErroRegra(MSG_FORMATO_FOTO) from erro


def tratar_foto(dados: bytes) -> FotoTratada:
    """RN79 — devolve a foto pronta para gravar, ou lança ErroRegra (422) com a mensagem da espec."""
    if len(dados) > TAMANHO_MAXIMO_FOTO:
        raise ErroRegra(MSG_TAMANHO_FOTO)
    img = _abrir(dados)
    ImageOps.exif_transpose(img, in_place=True)  # celular em pé: a foto fica em pé
    # inclui a transparência por cor (tRNS) de PNG RGB/cinza/paleta, além do canal alfa
    tem_alfa = img.has_transparency_data
    if img.mode in ("I", "I;16", "I;16B", "I;16L"):  # PNG de 16 bits: leva para 8 bits antes de converter
        img = img.point(lambda v: v / 256).convert("L")
    if img.mode in ("P", "PA") or (tem_alfa and img.mode not in ("RGBA", "LA")):
        # paleta ou transparência por cor (tRNS): converter antes de reduzir; a redução mistura as cores
        img = img.convert("RGBA" if tem_alfa else "RGB")
    img.thumbnail((LADO_MAXIMO_FOTO, LADO_MAXIMO_FOTO), Image.Resampling.LANCZOS)  # reduz antes de copiar
    modo = "RGBA" if tem_alfa else "RGB"
    if img.mode != modo:
        img = img.convert(modo)  # também cobre CMYK e tons de cinza
    img.info = {}  # nenhum metadado segue (EXIF com GPS, XMP, perfil de cor, comentários)
    saida = io.BytesIO()
    img.save(saida, "WEBP", quality=QUALIDADE_WEBP, method=4, exif=b"", xmp=b"", icc_profile=None)
    return FotoTratada(conteudo=saida.getvalue(), largura=img.width, altura=img.height)
