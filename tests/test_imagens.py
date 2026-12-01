"""RN79 — tratamento da foto do objeto (sem banco)."""

import io

import pytest
from PIL import Image

from app.nucleo.imagens import (
    LADO_MAXIMO_FOTO,
    MSG_FORMATO_FOTO,
    MSG_TAMANHO_FOTO,
    TAMANHO_MAXIMO_FOTO,
    tratar_foto,
)
from app.servicos import ErroRegra


def imagem(formato: str, tamanho=(200, 100), modo="RGB", cor=(200, 50, 50), exif=None) -> bytes:
    saida = io.BytesIO()
    img = Image.new(modo, tamanho, cor)
    opcoes = {"exif": exif} if exif is not None else {}
    img.save(saida, formato, **opcoes)
    return saida.getvalue()


def abrir(dados: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(dados))
    img.load()
    return img


def erro_de(dados: bytes) -> ErroRegra:
    with pytest.raises(ErroRegra) as info:
        tratar_foto(dados)
    assert info.value.status_code == 422
    return info.value


def test_jpeg_grande_vira_webp_de_no_maximo_1024():
    foto = tratar_foto(imagem("JPEG", (3000, 2000)))
    img = abrir(foto.conteudo)
    assert img.format == "WEBP"
    assert img.size == (1024, 683)
    assert (foto.largura, foto.altura) == (1024, 683)
    assert LADO_MAXIMO_FOTO == 1024


def test_imagem_pequena_nao_e_ampliada():
    foto = tratar_foto(imagem("PNG", (300, 200)))
    assert (foto.largura, foto.altura) == (300, 200)


def test_rotacao_do_exif_e_aplicada():
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: girar 90° (celular em pé)
    foto = tratar_foto(imagem("JPEG", (200, 100), exif=exif))
    assert abrir(foto.conteudo).size == (100, 200)


def test_gps_e_metadados_sao_removidos():
    exif = Image.Exif()
    exif[0x010F] = "Fabricante"  # Make
    exif[0x8825] = {1: "S", 2: (23.0, 33.0, 0.0)}  # GPSInfo
    entrada = imagem("JPEG", exif=exif)
    assert Image.open(io.BytesIO(entrada)).getexif().get(0x8825)  # a entrada tem GPS
    img = abrir(tratar_foto(entrada).conteudo)
    assert "exif" not in img.info
    assert not img.getexif()


def test_png_transparente_mantem_alfa():
    foto = tratar_foto(imagem("PNG", modo="RGBA", cor=(0, 0, 0, 0)))
    img = abrir(foto.conteudo)
    assert img.mode == "RGBA"
    assert img.getpixel((10, 10))[3] == 0


def test_webp_e_aceito():
    assert abrir(tratar_foto(imagem("WEBP")).conteudo).format == "WEBP"


def test_texto_com_extensao_de_imagem_e_recusado():
    assert erro_de(b"isto nao e uma imagem, so tem o nome foto.jpg").erros == [MSG_FORMATO_FOTO]
    assert MSG_FORMATO_FOTO == "A foto deve ser uma imagem JPEG, PNG ou WebP"


def test_gif_e_recusado():
    assert erro_de(imagem("GIF", modo="P", cor=1)).erros == [MSG_FORMATO_FOTO]


def test_jpeg_cortado_e_recusado():
    assert erro_de(imagem("JPEG")[:200]).erros == [MSG_FORMATO_FOTO]


def test_vazio_e_recusado():
    assert erro_de(b"").erros == [MSG_FORMATO_FOTO]


def test_mais_de_5_mb_e_recusado():
    assert TAMANHO_MAXIMO_FOTO == 5 * 1024 * 1024
    assert erro_de(b"\xff" * (TAMANHO_MAXIMO_FOTO + 1)).erros == [MSG_TAMANHO_FOTO]
    assert MSG_TAMANHO_FOTO == "A foto deve ter até 5 MB"


def test_bomba_de_descompressao_e_recusada():
    # PNG pequeno em bytes (cor única comprime muito), mas com 10000 × 5000 = 50 milhões de pixels.
    dados = imagem("PNG", (10000, 5000), modo="L", cor=0)
    assert len(dados) < TAMANHO_MAXIMO_FOTO
    assert erro_de(dados).erros == [MSG_FORMATO_FOTO]


def test_png_com_cor_transparente_tRNS_mantem_a_transparencia():
    saida = io.BytesIO()
    Image.new("RGB", (40, 30), (0, 0, 0)).save(saida, "PNG", transparency=(0, 0, 0))
    img = abrir(tratar_foto(saida.getvalue()).conteudo)
    assert img.mode == "RGBA"
    assert img.getpixel((5, 5))[3] == 0


def test_png_cinza_16_bits_nao_vira_branco():
    saida = io.BytesIO()
    Image.new("I;16", (40, 30), 30000).save(saida, "PNG")
    r, g, b = abrir(tratar_foto(saida.getvalue()).conteudo).convert("RGB").getpixel((5, 5))
    assert 100 < r < 140 and r == g == b  # 30000/65535 ≈ 117 em 8 bits


def test_limite_de_pixels_e_25_milhoes():
    from app.nucleo.imagens import PIXELS_MAXIMOS

    assert PIXELS_MAXIMOS == 25_000_000
    dados = imagem("PNG", (6000, 4500), modo="L", cor=0)  # 27 milhões de pixels
    assert erro_de(dados).erros == [MSG_FORMATO_FOTO]


def test_jpeg_grande_usa_pouca_memoria():
    """Em processo novo: um JPEG 6000x4000 não pode subir o pico de memória em mais de 60 MB (o Render gratuito tem 512 MB)."""
    import subprocess
    import sys

    codigo = (
        "import io, resource\n"
        "from PIL import Image\n"
        "from app.nucleo.imagens import tratar_foto\n"
        "s = io.BytesIO(); Image.new('RGB', (6000, 4000), (90, 120, 200)).save(s, 'JPEG', quality=60)\n"
        "dados = s.getvalue(); del s\n"
        "antes = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss\n"
        "tratar_foto(dados)\n"
        "print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - antes)\n"
    )
    resultado = subprocess.run([sys.executable, "-c", codigo], capture_output=True, text=True, check=True)
    aumento_mb = int(resultado.stdout.strip()) / 1024
    assert aumento_mb < 60, f"pico subiu {aumento_mb:.0f} MB"


def test_png_grande_com_cor_transparente_continua_transparente_depois_de_reduzir():
    saida = io.BytesIO()
    img = Image.new("RGB", (2048, 1536), (0, 0, 0))
    img.paste((200, 30, 30), (0, 0, 1024, 1536))
    img.save(saida, "PNG", transparency=(0, 0, 0))
    reduzida = abrir(tratar_foto(saida.getvalue()).conteudo)
    assert reduzida.size == (1024, 768)
    assert reduzida.getpixel((900, 300))[3] == 0  # lado transparente
    assert reduzida.getpixel((100, 300))[3] == 255  # lado opaco
