"""Testes da identificação automática de produtos pelo EAN."""

import asyncio
import sqlite3
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from api import main as api_main
from api.config import settings
from api.schemas import ProdutoSugestao
from api.services import produto_lookup, scanner

CHAVE = "chave-teste-123"
CHAVE_DASHBOARD = "chave-dashboard-teste"
EAN_NOVO = "0036000291452"
ROTA_PRODUTO = f"/produto/{EAN_NOVO}"


def _upload(client, sessao=None):
    dados = {"sessao": sessao} if sessao else None
    return client.post(
        "/upload",
        headers={"X-API-Key": CHAVE},
        files={
            "file": ("foto.jpg", Path("imagens/miojo.jpg").read_bytes(), "image/jpeg")
        },
        data=dados,
    )


def _quantidade(codigo):
    with sqlite3.connect(settings.DATABASE_PATH) as conn:
        linha = conn.execute(
            "SELECT quantidade FROM produtos WHERE codigo = ?", (codigo,)
        ).fetchone()
    return linha[0] if linha else None


def _consulta(client, rota, chave=CHAVE_DASHBOARD):
    return client.get(f"{ROTA_PRODUTO}/{rota}", headers={"X-API-Key": chave})


@pytest.fixture
def ean_falso(monkeypatch):
    """Faz a decodificação devolver sempre o mesmo EAN novo."""
    monkeypatch.setattr(
        scanner, "ler_codigo_rapido_em_memoria", lambda imagem: {EAN_NOVO: "EAN13"}
    )


def _stub_sugestao(monkeypatch, modulo, sugestao, *, usar_ia):
    async def buscar(codigo, **opcoes):
        assert codigo == EAN_NOVO
        assert opcoes.get("usar_ia", False) is usar_ia
        return sugestao

    monkeypatch.setattr(modulo, "buscar_sugestao", buscar)


def test_produto_novo_e_cadastrado_e_contado(client, monkeypatch, ean_falso):
    _stub_sugestao(
        monkeypatch,
        scanner,
        ProdutoSugestao(
            encontrado=True,
            status="encontrado",
            nome="Produto Encontrado",
            marca="Marca Teste",
            conteudo="500g",
            foto_url="https://example.com/foto.jpg",
            origem="Open Food Facts",
        ),
        usar_ia=True,
    )
    resposta = _upload(client)
    assert resposta.status_code == 200
    dados = resposta.json()
    assert dados["acao"] == "contado"
    assert dados["produto"] == "Produto Encontrado"
    assert dados["quantidade"] == 1
    assert dados["origem"] == "Open Food Facts"
    assert _quantidade(EAN_NOVO) == 1


def test_lookup_sem_resultado_continua_como_erro(client, monkeypatch, ean_falso):
    _stub_sugestao(
        monkeypatch, scanner, ProdutoSugestao(status="nao_encontrado"), usar_ia=True
    )
    resposta = _upload(client)
    assert resposta.status_code == 200
    assert resposta.json()["acao"] == "erro"
    assert _quantidade(EAN_NOVO) is None


async def _consulta_indevida(*args, **kwargs):
    raise AssertionError("O catálogo não deveria ser consultado")


def test_produto_existente_nao_chama_lookup(client, monkeypatch):
    monkeypatch.setattr(scanner, "buscar_sugestao", _consulta_indevida)
    resposta = _upload(client)
    assert resposta.status_code == 200
    assert resposta.json()["acao"] == "contado"


def test_captura_respeita_lookup_automatico_desligado(client, monkeypatch, ean_falso):
    monkeypatch.setattr(settings, "PRODUTO_LOOKUP_ATIVO", False)
    monkeypatch.setattr(scanner, "buscar_sugestao", _consulta_indevida)
    assert _upload(client).json()["motivo"] == "nao_cadastrado"
    assert _quantidade(EAN_NOVO) is None


def test_mesma_sessao_nao_conta_duplicado(client):
    codigo = "7891079013373"
    quantidade_inicial = _quantidade(codigo)
    primeira = _upload(client, sessao="sessao-unica")
    segunda = _upload(client, sessao="sessao-unica")
    assert primeira.status_code == segunda.status_code == 200
    assert primeira.json() == segunda.json()
    assert _quantidade(codigo) == quantidade_inicial + 1


def test_sugestao_preenchida(client, monkeypatch):
    _stub_sugestao(
        monkeypatch,
        api_main,
        ProdutoSugestao(
            encontrado=True,
            status="encontrado",
            nome="Sugestão Automática",
            marca="Marca",
            conteudo="1L",
            foto_url="https://example.com/foto.jpg",
            origem="Cosmos",
        ),
        usar_ia=False,
    )
    resposta = _consulta(client, "sugestao")
    assert resposta.status_code == 200
    dados = resposta.json()
    assert dados["encontrado"] is True
    assert dados["nome"] == "Sugestão Automática"
    assert dados["origem"] == "Cosmos"
    assert _quantidade(EAN_NOVO) is None


def test_sugestao_sem_resultado(client):
    resposta = _consulta(client, "sugestao")
    assert resposta.status_code == 200
    dados = resposta.json()
    assert dados["encontrado"] is False
    assert dados["status"] == "nao_encontrado"
    assert dados["fontes"]


def test_identificar_ia_usa_groq_quando_fontes_rapidas_falham(client, monkeypatch):
    async def buscar_ia(cliente, codigo, fontes):
        assert codigo == EAN_NOVO
        assert any(fonte.status == "nao_encontrado" for fonte in fontes)
        return ProdutoSugestao(
            encontrado=True, status="encontrado", nome="Produto pela IA", origem="Groq"
        )

    monkeypatch.setattr(produto_lookup, "_sugerir_com_ia", buscar_ia)
    resposta = _consulta(client, "identificar-ia")
    assert resposta.status_code == 200
    dados = resposta.json()
    assert dados["encontrado"] is True
    assert dados["nome"] == "Produto pela IA"
    assert dados["origem"] == "Groq"
    assert _quantidade(EAN_NOVO) is None


def test_identificar_ia_fontes_rapidas_nao_chama_groq(client, monkeypatch):
    async def buscar_catalogos(cliente, codigo, gtin):
        return ProdutoSugestao(
            encontrado=True, status="encontrado", nome="Produto Rápido", origem="Cosmos"
        )

    monkeypatch.setattr(produto_lookup, "_buscar_catalogos", buscar_catalogos)
    monkeypatch.setattr(produto_lookup, "_sugerir_com_ia", _consulta_indevida)
    resposta = _consulta(client, "identificar-ia")
    assert resposta.status_code == 200
    assert resposta.json()["origem"] == "Cosmos"


def test_identificar_ia_exclusivo_do_dashboard(client):
    resposta = _consulta(client, "identificar-ia", chave=CHAVE)
    assert resposta.status_code == 403
    assert resposta.json()["detail"] == "Este endpoint é exclusivo do dashboard"


def test_fontes_rapidas_com_resposta_mockada(client, monkeypatch):
    def responder(request):
        if request.url.host != "world.openfoodfacts.org":
            return httpx.Response(404)
        return httpx.Response(
            200,
            json={
                "product": {
                    "code": EAN_NOVO,
                    "product_name_pt": "Produto da Base",
                    "brands": "Marca Base",
                    "quantity": "500g",
                    "image_url": "https://example.com/foto.jpg",
                }
            },
        )

    transporte = httpx.MockTransport(responder)
    monkeypatch.setattr(
        produto_lookup,
        "AsyncClient",
        lambda **kwargs: httpx.AsyncClient(transport=transporte, **kwargs),
    )
    dados = _consulta(client, "sugestao").json()
    assert dados["nome"] == "Produto da Base"
    assert dados["origem"] == "Open Food Facts"


def test_timeout_geral_cancela_provedor_sem_repetir(client, monkeypatch, ean_falso):
    monkeypatch.setattr(settings, "PRODUTO_LOOKUP_TIMEOUT_S", 0.03)
    chamadas = []

    async def busca_lenta(codigo, **kwargs):
        chamadas.append(codigo)
        try:
            await asyncio.sleep(10)
        finally:
            chamadas.append("cancelada")

    monkeypatch.setattr(scanner, "buscar_sugestao", busca_lenta)
    assert _upload(client).json()["motivo"] == "nao_cadastrado"
    assert chamadas == [EAN_NOVO, "cancelada"]
    assert _quantidade(EAN_NOVO) is None


def test_groq_desligado_nao_chama_ia(client, monkeypatch):
    monkeypatch.setattr(settings, "PRODUTO_LOOKUP_GROQ", False)
    monkeypatch.setattr(settings, "GROQ_API_KEY", SecretStr("chave-isolada"))
    monkeypatch.setattr(produto_lookup, "_buscar_evidencias", _consulta_indevida)
    dados = _consulta(client, "identificar-ia").json()
    assert dados["status"] == "indisponivel"
    assert dados["fontes"][-1]["origem"] == "Groq"
