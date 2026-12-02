"""Sugestões de cadastro baseadas no GTIN, sem escrita no estoque."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from urllib.parse import parse_qs, urlsplit

import httpx
from bs4 import BeautifulSoup
from httpx import AsyncClient

from api.config import settings
from api.schemas import (
    FonteSugestao,
    OrigemProduto,
    ProdutoSugestao,
    StatusSugestao,
    url_publica,
)
from api.services.gtin import codigos_equivalentes, gtin_normalizado
from leitor_groq import montar_requisicao_ia, parsear_produto_ia

logger = logging.getLogger(__name__)
TEMPO_CATALOGO = 3.0
TEMPO_BUSCA_IA = 3.0
TEMPO_GROQ = 5.0


def _texto(valor: object, limite: int = 200) -> str | None:
    return (valor.strip()[:limite] or None) if isinstance(valor, str) else None


def _fonte(
    origem: OrigemProduto, status: StatusSugestao, motivo: str, url: str | None = None
) -> FonteSugestao:
    return FonteSugestao(origem=origem, status=status, motivo=motivo, url=url)


def _resultado(
    origem: OrigemProduto, nome: str, marca=None, conteudo=None, foto_url=None
) -> ProdutoSugestao:
    return ProdutoSugestao(
        encontrado=True,
        status="encontrado",
        origem=origem,
        nome=nome,
        marca=_texto(marca),
        conteudo=_texto(conteudo),
        foto_url=url_publica(_texto(foto_url, 500)),
    )


def _do_open_food_facts(dados: dict, gtin: str) -> tuple[ProdutoSugestao | None, str]:
    produto = dados.get("product")
    if not isinstance(produto, dict):
        return None, "Código ausente no catálogo"
    codigos = [codigo for codigo in (produto.get("code"), dados.get("code")) if codigo]
    if not codigos or any(gtin_normalizado(codigo) != gtin for codigo in codigos):
        return None, "O catálogo retornou um GTIN diferente ou não identificou o código"
    nome = _texto(produto.get("product_name_pt")) or _texto(produto.get("product_name"))
    if not nome:
        return None, "O registro do GTIN não tem nome de produto"
    return _resultado(
        "Open Food Facts",
        nome,
        produto.get("brands"),
        produto.get("quantity"),
        produto.get("image_front_url") or produto.get("image_url"),
    ), "GTIN confirmado nos dados do produto"


def _do_upcitemdb(dados: dict, gtin: str) -> tuple[ProdutoSugestao | None, str]:
    itens = dados.get("items")
    if not isinstance(itens, list):
        return None, "Código ausente no catálogo"
    correspondencias = []
    for item in itens:
        if not isinstance(item, dict) or not any(
            gtin_normalizado(item.get(campo)) == gtin
            for campo in ("gtin", "ean", "upc")
        ):
            continue
        nome = _texto(item.get("title"))
        if nome:
            imagens = item.get("images")
            foto = (
                next((url for url in imagens if url_publica(_texto(url, 500))), None)
                if isinstance(imagens, list)
                else None
            )
            correspondencias.append(
                _resultado("UPCitemdb", nome, item.get("brand"), item.get("size"), foto)
            )
    if len({item.nome.casefold() for item in correspondencias}) > 1:
        return None, "O catálogo retornou nomes diferentes para o mesmo GTIN"
    if correspondencias:
        return correspondencias[0], "GTIN confirmado nos dados do produto"
    return None, "O catálogo não retornou um registro com nome e GTIN correspondente"


def _do_cosmos(dados: dict, gtin: str) -> tuple[ProdutoSugestao | None, str]:
    if gtin_normalizado(dados.get("gtin")) != gtin:
        return None, "O catálogo retornou um GTIN diferente ou não identificou o código"
    nome = _texto(dados.get("description"))
    if not nome:
        return None, "O registro do GTIN não tem nome de produto"
    marca = dados.get("brand")
    return _resultado(
        "Cosmos",
        nome,
        marca.get("name") if isinstance(marca, dict) else marca,
        foto_url=dados.get("thumbnail"),
    ), "GTIN confirmado nos dados do produto"


async def _consultar_catalogo(
    cliente, origem, url, url_publico, gtin, interpretar, **kwargs
):
    try:
        resposta = await asyncio.wait_for(
            cliente.get(url, **kwargs), timeout=TEMPO_CATALOGO
        )
        if resposta.status_code == 404:
            return None, _fonte(
                origem, "nao_encontrado", "Código ausente no catálogo", url_publico
            )
        resposta.raise_for_status()
        dados = resposta.json()
        if not isinstance(dados, dict):
            raise ValueError("Formato de catálogo desconhecido")
        if origem == "UPCitemdb" and dados.get("code") not in (None, "OK", "NOT_FOUND"):
            raise ValueError("O catálogo reportou uma falha")
        produto, motivo = interpretar(dados, gtin)
        return produto, _fonte(
            origem, "encontrado" if produto else "nao_encontrado", motivo, url_publico
        )
    except (asyncio.TimeoutError, httpx.TimeoutException):
        return None, _fonte(
            origem, "erro", "O catálogo demorou para responder", url_publico
        )
    except httpx.HTTPStatusError as erro:
        return None, _fonte(
            origem,
            "erro",
            f"O catálogo respondeu com HTTP {erro.response.status_code}",
            url_publico,
        )
    except (httpx.RequestError, ValueError):
        return None, _fonte(
            origem,
            "erro",
            "O catálogo está indisponível ou respondeu em formato inesperado",
            url_publico,
        )


async def _buscar_catalogos(
    cliente: httpx.AsyncClient, codigo: str, gtin: str
) -> ProdutoSugestao:
    consultas = [
        _consultar_catalogo(
            cliente,
            "Open Food Facts",
            f"https://world.openfoodfacts.org/api/v2/product/{codigo}.json",
            f"https://world.openfoodfacts.org/product/{codigo}",
            gtin,
            _do_open_food_facts,
            params={
                "fields": "code,product_name,product_name_pt,brands,quantity,image_front_url,image_url"
            },
        ),
        _consultar_catalogo(
            cliente,
            "UPCitemdb",
            "https://api.upcitemdb.com/prod/trial/lookup",
            f"https://www.upcitemdb.com/upc/{codigo}",
            gtin,
            _do_upcitemdb,
            params={"upc": codigo},
        ),
    ]
    cosmos_configurado = bool(settings.COSMOS_API_TOKEN and settings.COSMOS_USER_AGENT)
    if cosmos_configurado:
        consultas.insert(
            1,
            _consultar_catalogo(
                cliente,
                "Cosmos",
                f"https://api.cosmos.bluesoft.com.br/gtins/{codigo}.json",
                f"https://cosmos.bluesoft.com.br/produtos/{codigo}",
                gtin,
                _do_cosmos,
                headers={
                    "User-Agent": settings.COSMOS_USER_AGENT,
                    "X-Cosmos-Token": settings.COSMOS_API_TOKEN.get_secret_value(),
                },
            ),
        )
    resultados = await asyncio.gather(*consultas)
    fontes = [fonte for _, fonte in resultados]
    if not cosmos_configurado:
        fontes.append(
            _fonte(
                "Cosmos",
                "indisponivel",
                "Catálogo opcional sem credenciais configuradas",
            )
        )
    produto = next((produto for produto, _ in resultados if produto is not None), None)
    if produto is not None:
        return produto.model_copy(update={"fontes": fontes})
    status = (
        "erro" if any(fonte.status == "erro" for fonte in fontes) else "nao_encontrado"
    )
    return ProdutoSugestao(status=status, fontes=fontes)


async def _buscar_evidencias(cliente: httpx.AsyncClient, codigo: str) -> list[dict]:
    resposta = await asyncio.wait_for(
        cliente.get(
            "https://html.duckduckgo.com/html/",
            params={"q": f'"{codigo}"'},
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
                "Accept-Language": "pt-BR,pt;q=0.9",
            },
        ),
        timeout=TEMPO_BUSCA_IA,
    )
    resposta.raise_for_status()
    if resposta.status_code != 200:
        raise ValueError("Busca pública indisponível")
    sopa = BeautifulSoup(resposta.text, "html.parser")
    blocos = sopa.select(".result")
    if not blocos and not sopa.select_one(".no-results, .no-results__message"):
        raise ValueError("Formato de busca desconhecido")
    codigos = "|".join([codigo, *codigos_equivalentes(codigo)])
    corresponde = re.compile(rf"(?<![0-9])(?:{codigos})(?![0-9])")
    resultados = []
    vistos = set()
    for bloco in blocos:
        titulo = bloco.select_one(".result__a")
        resumo = bloco.select_one(".result__snippet")
        if titulo is None:
            continue
        texto = f"{titulo.get_text(' ', strip=True)}. {resumo.get_text(' ', strip=True) if resumo else ''}".strip()
        href = titulo.get("href") or ""
        try:
            link = urlsplit(href)
            if (
                link.hostname in ("duckduckgo.com", "html.duckduckgo.com")
                and link.path == "/l/"
            ):
                href = parse_qs(link.query).get("uddg", [href])[0]
        except ValueError:
            continue
        url = url_publica(href)
        if url and url not in vistos and corresponde.search(texto):
            evidencia = {"url": url, "trecho": texto[:800]}
            imagem = bloco.select_one(
                'img[itemprop="image"][src], meta[itemprop="image"][content]'
            )
            if imagem:
                foto = url_publica(imagem.get("src") or imagem.get("content"))
                if foto:
                    evidencia["foto_url"] = foto
            resultados.append(evidencia)
            vistos.add(url)
        if len(resultados) >= 5:
            break
    return resultados


async def _sugerir_com_ia(
    cliente: httpx.AsyncClient, codigo: str, fontes: list[FonteSugestao]
) -> ProdutoSugestao:
    if not settings.PRODUTO_LOOKUP_GROQ:
        fonte = _fonte("Groq", "indisponivel", "Busca com Groq desabilitada na configuração da API")
        return ProdutoSugestao(status=fonte.status, fontes=[*fontes, fonte])
    if not settings.GROQ_API_KEY:
        fonte = _fonte("Groq", "indisponivel", "Chave do Groq não configurada")
        return ProdutoSugestao(status=fonte.status, fontes=[*fontes, fonte])
    try:
        evidencias = await _buscar_evidencias(cliente, codigo)
        if not evidencias:
            fonte = _fonte(
                "Groq",
                "nao_encontrado",
                "A busca pública não mostrou o GTIN em nenhum resultado",
            )
            return ProdutoSugestao(status=fonte.status, fontes=[*fontes, fonte])
        prompt = (
            f"Identifique o produto do GTIN {codigo} usando somente estas evidências públicas. "
            "Se não houver identificação inequívoca ou se as fontes divergirem, use encontrado=false. "
            "Retorne um objeto JSON com encontrado (booleano), nome, marca, conteudo (peso líquido, volume ou quantidade da embalagem) e foto_url. "
            "Para foto_url, copie uma URL de foto fornecida nas evidências. "
            "Use uma string vazia para dados ausentes. Não invente atributos. Evidências:\n"
            + json.dumps(evidencias, ensure_ascii=False)
        )
        corpo = montar_requisicao_ia(settings.GROQ_MODEL, prompt)
        resposta = await asyncio.wait_for(
            cliente.post(
                settings.GROQ_API_URL,
                headers={
                    "Authorization": f"Bearer {settings.GROQ_API_KEY.get_secret_value()}"
                },
                json=corpo,
            ),
            timeout=TEMPO_GROQ,
        )
        resposta.raise_for_status()
        dados = parsear_produto_ia(resposta.json()["choices"][0]["message"]["content"])
        nome = _texto(dados.nome)
        if not dados.encontrado or not nome:
            fonte = _fonte(
                "Groq",
                "nao_encontrado",
                "O modelo não identificou o produto nas evidências com o GTIN",
            )
            return ProdutoSugestao(status=fonte.status, fontes=[*fontes, fonte])
        fotos = {item.get("foto_url") for item in evidencias}
        foto = dados.foto_url if dados.foto_url in fotos else None
        produto = _resultado("Groq", nome, dados.marca, dados.conteudo, foto)
        referencias = [
            _fonte(
                "Groq",
                "encontrado",
                "Resultado de busca que menciona o GTIN",
                item["url"],
            )
            for item in evidencias
        ]
        return produto.model_copy(update={"fontes": [*fontes, *referencias]})
    except (asyncio.TimeoutError, httpx.TimeoutException):
        motivo = "A busca pública ou o Groq demorou para responder"
    except httpx.HTTPStatusError as erro:
        motivo = f"Busca pública ou Groq respondeu com HTTP {erro.response.status_code}"
    except (
        httpx.InvalidURL,
        httpx.RequestError,
        ValueError,
        LookupError,
        TypeError,
    ) as erro:
        logger.info("Falha na busca assistida: %s", type(erro).__name__)
        motivo = "A busca pública ou o Groq está indisponível ou respondeu em formato inesperado"
    return ProdutoSugestao(
        status="erro", fontes=[*fontes, _fonte("Groq", "erro", motivo)]
    )


async def buscar_sugestao(codigo: str, *, usar_ia: bool = False) -> ProdutoSugestao:
    gtin = gtin_normalizado(codigo)
    if not gtin:
        origem = "Groq" if usar_ia else "Open Food Facts"
        return ProdutoSugestao(
            status="invalido",
            fontes=[
                _fonte(
                    origem,
                    "invalido",
                    "GTIN com formato ou dígito verificador inválido",
                )
            ],
        )
    async with AsyncClient(
        headers={"User-Agent": "DespensaAPI/1.0", "Accept": "application/json"}
    ) as cliente:
        resultado = await _buscar_catalogos(cliente, codigo, gtin)
        if resultado.encontrado or not usar_ia:
            return resultado
        return await _sugerir_com_ia(cliente, codigo, resultado.fontes)
