"""Leitura de código de barras em imagens recebidas pela API."""

from __future__ import annotations

import asyncio
import io
import logging
import re

from PIL import Image, ImageOps, UnidentifiedImageError
from starlette.concurrency import run_in_threadpool

from api.config import settings
from api.services.database import (
    ConflitoOperacaoSessao,
    obter_leitura_sessao,
    registrar_leitura,
    tem_cadastro_para_leitura,
)
from api.services.events import eventos
from api.services.gtin import gtin_normalizado
from api.services.produto_lookup import buscar_sugestao
from comum import ler_codigo_rapido_em_memoria

logger = logging.getLogger(__name__)
TIPOS_GTIN = {"EAN8": 8, "UPCA": 12, "EAN13": 13, "EAN14": 14}
TEMPO_BUSCA_AUTOMATICA = 12.0
RESULTADOS_COM_ESTOQUE = ("contado", "cadastrado_automaticamente")


def _ler_codigo(conteudo_bytes: bytes) -> tuple[str | None, str | None, str | None]:
    try:
        with Image.open(io.BytesIO(conteudo_bytes)) as imagem_original:
            imagem = ImageOps.exif_transpose(imagem_original).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None, "imagem_invalida", "Imagem inválida"

    try:
        codigos = ler_codigo_rapido_em_memoria(imagem)
    except Exception:
        logger.exception("Falha no decodificador de código de barras")
        return None, "erro_leitura", "Falha ao interpretar a imagem"
    if not codigos:
        return None, "sem_codigo", "Nenhum código de barras encontrado"

    candidatos = {}
    for codigo, tipo in codigos.items():
        gtin = gtin_normalizado(codigo)
        nativo = (
            tipo in TIPOS_GTIN
            and re.fullmatch(r"[0-9]+", codigo)
            and len(codigo) == TIPOS_GTIN[tipo]
        )
        generico = gtin and (
            tipo in {"CODE39", "CODE128"}
            or (tipo in {"I25", "ITF"} and len(codigo) == 14)
        )
        if nativo or generico:
            chave = gtin or codigo
            if chave not in candidatos or nativo:
                candidatos[chave] = codigo

    if not candidatos:
        return None, "nao_suportado", "O código encontrado não é um GTIN suportado"
    if len(candidatos) > 1:
        return None, "ambiguo", "Mais de um GTIN encontrado na imagem"
    return next(iter(candidatos.values())), None, None


async def _identificar_automaticamente(codigo: str):
    # O orçamento inclui a retentativa e cabe no tempo de resposta da ESP32.
    relogio = asyncio.get_running_loop()
    limite = relogio.time() + min(settings.PRODUTO_LOOKUP_TIMEOUT_S, TEMPO_BUSCA_AUTOMATICA)
    try:
        for tentativa in range(2):
            sugestao = await asyncio.wait_for(
                buscar_sugestao(codigo, usar_ia=True), limite - relogio.time()
            )
            if sugestao.encontrado:
                return sugestao, None
            falha_temporaria = sugestao.status == "erro" or any(
                fonte.status == "erro" for fonte in sugestao.fontes
            )
            if not falha_temporaria:
                if sugestao.status == "indisponivel":
                    return None, "Produto não cadastrado. A IA está indisponível. Preencha os dados no dashboard."
                return None, None
            if tentativa == 0 and relogio.time() + 0.35 < limite:
                await asyncio.sleep(0.35)
            else:
                break
    except asyncio.TimeoutError:
        pass
    return None, "Produto não cadastrado. Uma fonte ficou indisponível durante a busca. Preencha os dados no dashboard."


def _resposta(leitura: dict, sessao: str | None) -> dict:
    motivo = leitura["acao"]
    acao = None
    if motivo in RESULTADOS_COM_ESTOQUE:
        acao = "contado"
    elif motivo == "retirado":
        acao = "retirado"
    elif motivo in ("nao_cadastrado", "retirada_nao_cadastrado", "estoque_zerado"):
        acao = "erro"
    resposta = {
        "lido": bool(leitura["lido"]),
        "codigo": leitura["codigo"],
        "produto": leitura["produto_nome"],
        "acao": acao,
        "quantidade": 0 if motivo in ("nao_cadastrado", "retirada_nao_cadastrado") else leitura["quantidade_apos"],
        "mensagem": leitura["mensagem"],
    }
    if leitura["origem"] is not None:
        resposta["origem"] = leitura["origem"]
    if motivo not in (*RESULTADOS_COM_ESTOQUE, "retirado") and (
        sessao or motivo not in ("sem_codigo", "imagem_invalida")
    ):
        resposta["motivo"] = motivo
    return resposta


async def processar_upload(conteudo_bytes: bytes, sessao: str | None = None, operacao: str = "entrada") -> dict:
    """Identifica produtos novos antes de pedir cadastro manual."""
    if sessao:
        anterior = await run_in_threadpool(obter_leitura_sessao, sessao)
        if anterior:
            if anterior["operacao"] != operacao:
                raise ConflitoOperacaoSessao("Sessão já usada para outra operação")
            return _resposta(anterior, sessao)

    codigo, motivo, mensagem = await run_in_threadpool(_ler_codigo, conteudo_bytes)
    sugestao = None
    codigo_em_busca = None
    if (
        operacao == "entrada" and codigo and settings.PRODUTO_LOOKUP_ATIVO
        and not await run_in_threadpool(tem_cadastro_para_leitura, codigo)
    ):
        codigo_em_busca = codigo
        eventos.notificar_produto_identificando(codigo)
        sugestao, mensagem = await _identificar_automaticamente(codigo)
    leitura, nova = await run_in_threadpool(
        registrar_leitura, sessao=sessao, codigo=codigo, motivo=motivo,
        mensagem=mensagem, sugestao=sugestao, operacao=operacao,
    )
    if nova:
        codigo = leitura["codigo"]
        motivo = leitura["acao"]
        if motivo in RESULTADOS_COM_ESTOQUE or motivo == "retirado":
            acao_estoque = (
                "cadastrado" if motivo == "cadastrado_automaticamente"
                else "decrementado" if motivo == "retirado" else "incrementado"
            )
            eventos.notificar(
                codigo=codigo,
                quantidade=leitura["quantidade_apos"],
                acao=acao_estoque,
            )
            if codigo_em_busca:
                eventos.notificar_produto_identificado(
                    codigo_em_busca, {"nome": leitura["produto_nome"], "origem": leitura["origem"]}
                )
        elif motivo == "nao_cadastrado" and operacao == "entrada":
            eventos.notificar_produto_nao_cadastrado(codigo)
            eventos.notificar_produto_nao_identificado(codigo)
        eventos.notificar_leitura(leitura)
    return _resposta(leitura, sessao)
