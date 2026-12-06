"""Regressões do fluxo ESP32, catálogo e confirmação manual."""

import asyncio
import io
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from PIL import Image
from pydantic import SecretStr

from api.config import settings
from api.schemas import ProdutoSugestao
from api.services import produto_lookup, scanner
from api.services.database import buscar_produto_por_codigo, upsert_produto

CODIGO = "036000291452"
DASHBOARD = {"X-API-Key": "dashboard-isolado"}
ESP32 = {"X-API-Key": "esp32-isolado"}


@pytest.mark.parametrize("origem", ["Open Food Facts", "Groq"])
def test_upload_identifica_cadastra_e_conta_sem_abrir_modal(client, jpeg, monkeypatch, origem):
    consultas, manuais = [], []

    async def buscar(codigo, *, usar_ia):
        consultas.append((codigo, usar_ia))
        return ProdutoSugestao(encontrado=True, nome="Café", origem=origem, status="encontrado")

    monkeypatch.setattr(scanner, "buscar_sugestao", buscar)
    monkeypatch.setattr(scanner, "ler_codigo_rapido_em_memoria", lambda imagem: {CODIGO: "UPCA"})
    monkeypatch.setattr(scanner.eventos, "notificar_produto_nao_cadastrado", manuais.append)
    for _ in range(2):
        upload = client.post(
            "/upload", headers=ESP32, data={"sessao": "primeira-captura"},
            files={"file": ("foto.jpg", jpeg, "image/jpeg")},
        )
        assert upload.status_code == 200
        assert upload.json()["acao"] == "contado"
        assert upload.json()["quantidade"] == 1
    assert consultas == [(CODIGO, True)] and manuais == []
    assert buscar_produto_por_codigo(CODIGO)["origem"] == origem
    leitura = client.get("/leituras", headers=DASHBOARD).json()[0]
    assert leitura["acao"] == "cadastrado_automaticamente"
    assert leitura["quantidade_apos"] == 1


@pytest.mark.parametrize("estados", [("nao_encontrado",), ("erro", "erro"), ("indisponivel",)])
def test_upload_abre_cadastro_manual_so_no_fim(client, jpeg, monkeypatch, estados):
    consultas, manuais = [], []

    async def buscar(codigo, *, usar_ia):
        assert manuais == [] and usar_ia
        status = estados[len(consultas)]
        consultas.append(status)
        return ProdutoSugestao(status=status)

    monkeypatch.setattr(scanner, "buscar_sugestao", buscar)
    monkeypatch.setattr(scanner, "ler_codigo_rapido_em_memoria", lambda imagem: {CODIGO: "UPCA"})
    monkeypatch.setattr(scanner.eventos, "notificar_produto_nao_cadastrado", manuais.append)
    upload = client.post(
        "/upload", headers=ESP32, data={"sessao": "consulta-sem-resultado"},
        files={"file": ("foto.jpg", jpeg, "image/jpeg")},
    )
    assert upload.json()["motivo"] == "nao_cadastrado"
    assert consultas == list(estados) and manuais == [CODIGO]
    assert buscar_produto_por_codigo(CODIGO) is None


@pytest.fixture(autouse=True)
def chaves_distintas(monkeypatch):
    monkeypatch.setattr(settings, "API_KEY_DASHBOARD", DASHBOARD["X-API-Key"])
    monkeypatch.setattr(settings, "API_KEY_ESP32", ESP32["X-API-Key"])


@pytest.fixture
def jpeg():
    buffer = io.BytesIO()
    Image.new("RGB", (32, 32), "white").save(buffer, format="JPEG")
    return buffer.getvalue()


def _catalogo_falso(monkeypatch, responder):
    transporte = httpx.MockTransport(responder)
    monkeypatch.setattr(
        produto_lookup,
        "AsyncClient",
        lambda **kwargs: httpx.AsyncClient(transport=transporte, **kwargs),
    )


def test_sugestao_requer_dashboard_e_seleciona_gtin_exato(client, monkeypatch):
    def responder(request):
        if request.url.host == "world.openfoodfacts.org":
            return httpx.Response(
                200,
                json={
                    "code": CODIGO,
                    "product": {
                        "code": "7891079013373",
                        "product_name": "Produto incorreto",
                    },
                },
            )
        assert request.url.host == "api.upcitemdb.com"
        return httpx.Response(
            200,
            json={
                "code": "OK",
                "items": [
                    {"ean": "7891079013373", "title": "Produto irrelevante"},
                    {
                        "ean": "0036000291452",
                        "title": "Café",
                        "brand": "Marca",
                        "size": "200 g",
                        "weight": "20 lb",
                        "images": [
                            "javascript:alert(1)",
                            "https://example.com/cafe.jpg",
                        ],
                    },
                ],
            },
        )

    _catalogo_falso(monkeypatch, responder)
    rota = f"/produto/{CODIGO}/sugestao"
    assert client.get(rota).status_code == 401
    assert client.get(rota, headers=ESP32).status_code == 403
    dados = client.get(rota, headers=DASHBOARD).json()
    assert dados["status"] == "encontrado"
    assert dados["origem"] == "UPCitemdb"
    assert (dados["nome"], dados["marca"], dados["conteudo"]) == (
        "Café",
        "Marca",
        "200 g",
    )
    assert dados["foto_url"] == "https://example.com/cafe.jpg"
    assert dados["fontes"][0]["status"] == "nao_encontrado"
    assert buscar_produto_por_codigo(CODIGO) is None

    dados_aplicados = {
        campo: dados[campo]
        for campo in ("nome", "marca", "conteudo", "foto_url", "origem")
    }
    salvo = client.post(
        f"/produto/{CODIGO}", headers=DASHBOARD, json=dados_aplicados
    ).json()
    assert salvo["foto_url"] == dados["foto_url"]
    assert salvo["origem"] == dados["origem"]
    estoque = client.get("/estoque", headers=DASHBOARD).json()["produtos"]
    assert salvo in estoque


def test_catalogo_diferencia_sem_resultado_de_timeout(client, monkeypatch):
    rota = f"/produto/{CODIGO}/sugestao"
    _catalogo_falso(monkeypatch, lambda request: httpx.Response(404))
    assert client.get(rota, headers=DASHBOARD).json()["status"] == "nao_encontrado"

    interrompidos = []

    async def responder_devagar(request):
        try:
            await asyncio.sleep(10)
        finally:
            interrompidos.append(request.url.host)

    monkeypatch.setattr(produto_lookup, "TEMPO_CATALOGO", 0.02)
    _catalogo_falso(monkeypatch, responder_devagar)
    resposta = client.get(rota, headers=DASHBOARD).json()
    assert resposta["status"] == "erro"
    assert sorted(interrompidos) == ["api.upcitemdb.com", "world.openfoodfacts.org"]


def test_ia_sugere_com_evidencia_exata_e_mapeia_campos(client, monkeypatch):
    foto = "https://example.com/embalagem.jpg"
    monkeypatch.setattr(settings, "GROQ_API_KEY", SecretStr("chave-isolada"))

    def responder(request):
        if request.url.host == "html.duckduckgo.com":
            return httpx.Response(
                200,
                text=f"""
                <div class="result">
                    <a class="result__a" href="https://example.com/irrelevante">Produto indevido</a>
                    <p class="result__snippet">99{CODIGO}0</p>
                </div>
                <div class="result">
                    <a class="result__a" href="https://example.com/cafe">Café Marca</a>
                    <p class="result__snippet">GTIN {CODIGO}, embalagem 200 g</p>
                    <img itemprop="image" src="{foto}">
                </div>
            """,
            )
        if request.url.host == "api.groq.com":
            assert request.headers["Authorization"] == "Bearer chave-isolada"
            prompt = json.loads(request.content)["messages"][1]["content"]
            assert "Produto indevido" not in prompt
            assert foto in prompt
            dados = {
                "encontrado": True,
                "nome": "Café",
                "marca": "Marca",
                "conteudo": "200 g",
                "foto_url": foto,
            }
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(dados)}}]}
            )
        return httpx.Response(404)

    _catalogo_falso(monkeypatch, responder)
    resposta = client.get(f"/produto/{CODIGO}/identificar-ia", headers=DASHBOARD).json()
    assert resposta["encontrado"] is True
    assert resposta["origem"] == "Groq"
    assert resposta["conteudo"] == "200 g" and resposta["foto_url"] == foto
    assert resposta["fontes"][-1]["url"] == "https://example.com/cafe"
    assert buscar_produto_por_codigo(CODIGO) is None


def test_repeticao_simultanea_preserva_contagem_e_resposta(client, jpeg, monkeypatch):
    upsert_produto(CODIGO, "Produto UPC", quantidade=2)
    monkeypatch.setattr(
        scanner,
        "ler_codigo_rapido_em_memoria",
        lambda imagem: {"0036000291452": "EAN13"},
    )

    def enviar(_):
        return client.post(
            "/upload",
            headers=ESP32,
            data={"sessao": "captura-1"},
            files={"file": ("foto.jpg", jpeg, "image/jpeg")},
        ).json()

    with ThreadPoolExecutor(max_workers=2) as tarefas:
        primeira, segunda = tarefas.map(enviar, range(2))
    assert primeira == segunda
    assert primeira["acao"] == "contado" and primeira["codigo"] == CODIGO
    assert primeira["quantidade"] == 3
    assert buscar_produto_por_codigo(CODIGO)["quantidade"] == 3
    leituras = client.get("/leituras", headers=DASHBOARD).json()
    assert len(leituras) == 1
    assert leituras[0]["quantidade_apos"] == 3


def test_historico_inclui_falhas_e_pagina(client, jpeg, monkeypatch):
    leituras = iter(
        ({}, {CODIGO: "UPCA", "7891079013373": "EAN13"}, {"1234": "CODE39"})
    )
    monkeypatch.setattr(
        scanner, "ler_codigo_rapido_em_memoria", lambda imagem: next(leituras)
    )
    motivos = ("sem_codigo", "ambiguo", "nao_suportado")
    for indice, motivo in enumerate(motivos):
        resposta = client.post(
            "/upload",
            headers=ESP32,
            data={"sessao": f"captura-{indice}"},
            files={"file": ("foto.jpg", jpeg, "image/jpeg")},
        ).json()
        assert resposta["motivo"] == motivo
        assert resposta["codigo"] is None

    assert client.get("/leituras", headers=ESP32).status_code == 403
    pagina = client.get("/leituras?limit=2&offset=1", headers=DASHBOARD).json()
    assert [linha["acao"] for linha in pagina] == ["ambiguo", "sem_codigo"]
    assert all(linha["lido"] is False and linha["timestamp"] for linha in pagina)
    assert buscar_produto_por_codigo("7891079013373")["quantidade"] == 1


def test_foto_com_dois_eans_em_orientacoes_diferentes(client):
    imagem = Image.new("RGB", (520, 410), "white")
    with (
        Image.open("imagens/kica.png") as primeiro,
        Image.open("imagens/feijoada.png") as segundo,
    ):
        imagem.paste(primeiro.convert("RGB"), (40, 35))
        imagem.paste(segundo.convert("RGB").rotate(90, expand=True), (300, 50))
    buffer = io.BytesIO()
    imagem.save(buffer, format="JPEG")

    resposta = client.post(
        "/upload",
        headers=ESP32,
        data={"sessao": "duas-embalagens"},
        files={"file": ("foto.jpg", buffer.getvalue(), "image/jpeg")},
    ).json()
    assert resposta["lido"] is False
    assert resposta["motivo"] == "ambiguo"
    assert resposta["codigo"] is None
    assert client.get("/leituras", headers=DASHBOARD).json()[0]["acao"] == "ambiguo"


def test_migra_banco_legado_e_preserva_registro(tmp_path, monkeypatch):
    legado = tmp_path / "legado.db"
    with sqlite3.connect(legado) as conexao:
        conexao.execute(
            "CREATE TABLE produtos (codigo TEXT PRIMARY KEY, nome TEXT, marca TEXT, conteudo TEXT, quantidade INTEGER)"
        )
        conexao.execute(
            "INSERT INTO produtos (codigo, nome, quantidade) VALUES (?, ?, 4)",
            (CODIGO, "Produto legado"),
        )
    monkeypatch.setattr(settings, "DATABASE_PATH", str(legado))
    produto = buscar_produto_por_codigo(CODIGO)
    assert produto["nome"] == "Produto legado" and produto["quantidade"] == 4
    assert produto["foto_url"] is None and produto["origem"] is None
