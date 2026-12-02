"""Regressão da Fase 2: nova função em memória não altera os scripts CLI."""

import inspect

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

import comum
import recebe_foto

IMAGEM_MIOJO = "imagens/miojo.jpg"


def test_ler_codigo_em_memoria_igual_a_versao_arquivo():
    """A versão em memória deve detectar o mesmo EAN da versão em disco."""
    imagem = ImageOps.exif_transpose(Image.open(IMAGEM_MIOJO)).convert("RGB")

    em_memoria = comum.ler_codigo_rapido_em_memoria(imagem)
    em_arquivo = recebe_foto.ler_codigo_rapido(IMAGEM_MIOJO)

    assert em_memoria
    assert em_memoria == em_arquivo
    assert "7891079013373" in em_memoria


def test_registrar_ou_contar_permanece_interativo():
    """A função original dos scripts CLI não foi alterada (aceita buscar_info)."""
    assinatura = inspect.signature(comum.registrar_ou_contar)
    assert "codigo" in assinatura.parameters
    assert "buscar_info" in assinatura.parameters


def test_ler_codigo_pequeno_e_inclinado_na_mira():
    with Image.open("imagens/leite.jpg") as original:
        rotulo = original.convert("L").resize((145, 66), Image.Resampling.LANCZOS)
    rotulo = rotulo.rotate(12, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=230)
    foto = Image.new("L", (720, 540), 230)
    foto.paste(rotulo, ((foto.width - rotulo.width) // 2, (foto.height - rotulo.height) // 2))
    foto = ImageEnhance.Contrast(foto).enhance(0.55).filter(ImageFilter.GaussianBlur(0.65))

    assert comum.ler_codigo_rapido_em_memoria(foto) == {"7896051111030": "EAN13"}
