"""Testes do cadastro via PUT e do fluxo completo upload -> PUT -> upload."""

import sqlite3

import pytest

from api.config import settings
from api.services import scanner

CHAVE = "chave-teste-123"
ID_PLACA = "A1B2C3D4E5F6"
HEADERS_PLACA = {"X-API-Key": CHAVE, "X-ESP32-ID": ID_PLACA}
CODIGO_NOVO = "7899999999999"


@pytest.fixture(autouse=True)
def placa_cadastrada(monkeypatch):
    monkeypatch.setattr(settings, "ESP32_DEVICE_ID", ID_PLACA)
    monkeypatch.setattr(settings, "API_KEY", "chave-legada")
    monkeypatch.setattr(settings, "API_KEY_VISUALIZADOR", "chave-visualizador")


def _jpeg_miojo():
    with open("imagens/miojo.jpg", "rb") as arquivo:
        return arquivo.read()


def _put(client, codigo, json):
    return client.put(f"/produto/{codigo}", headers=HEADERS_PLACA, json=json)


def _qtd(codigo):
    with sqlite3.connect(settings.DATABASE_PATH) as conn:
        linha = conn.execute(
            "SELECT quantidade FROM produtos WHERE codigo = ?", (codigo,)
        ).fetchone()
    return linha[0] if linha else None


def test_put_cadastra_e_upload_passa_a_contar(client, monkeypatch):
    """O fluxo que faltava: upload -> 'erro' -> PUT -> upload -> 'contado'."""
    monkeypatch.setattr(
        scanner, "ler_codigo_rapido_em_memoria", lambda imagem: {CODIGO_NOVO: "EAN13"}
    )
    arquivo = {"file": ("foto.jpg", _jpeg_miojo(), "image/jpeg")}

    primeira = client.post(
        "/upload", headers=HEADERS_PLACA, files=arquivo
    )
    assert primeira.json()["acao"] == "erro"
    assert _qtd(CODIGO_NOVO) is None

    cadastro = _put(
        client,
        CODIGO_NOVO,
        {"nome": " Café teste ", "marca": "Marca X", "conteudo": "500 g"},
    )
    assert cadastro.status_code == 200
    dados = cadastro.json()
    assert dados["codigo"] == CODIGO_NOVO
    assert dados["nome"] == "Café teste"
    assert dados["marca"] == "Marca X"
    assert dados["conteudo"] == "500 g"
    assert dados["quantidade"] == 1
    assert _qtd(CODIGO_NOVO) == 1

    segunda = client.post(
        "/upload", headers=HEADERS_PLACA, files=arquivo
    )
    assert segunda.status_code == 200
    assert segunda.json()["acao"] == "contado"
    assert segunda.json()["produto"] == "Café teste"
    assert segunda.json()["quantidade"] == 2
    assert _qtd(CODIGO_NOVO) == 2


def test_put_atualiza_metadados_sem_zerar_quantidade(client):
    with sqlite3.connect(settings.DATABASE_PATH) as conn:
        # Registros legados com EAN inválido não podem ser enviados ao PUT.
        codigo = conn.execute(
            "SELECT codigo FROM produtos "
            "WHERE length(codigo) BETWEEN 8 AND 14 AND codigo NOT GLOB '*[^0-9]*' "
            "LIMIT 1"
        ).fetchone()[0]
        conn.execute("UPDATE produtos SET quantidade = 7 WHERE codigo = ?", (codigo,))
        conn.commit()

    resposta = _put(client, codigo, {"nome": "Nome corrigido"})
    assert resposta.status_code == 200
    assert resposta.json()["nome"] == "Nome corrigido"
    assert resposta.json()["quantidade"] == 7
    assert _qtd(codigo) == 7


def test_put_com_quantidade_explicita(client):
    resposta = _put(
        client,
        CODIGO_NOVO,
        {"nome": "Produto zerado", "quantidade": 0},
    )
    assert resposta.status_code == 200
    assert resposta.json()["quantidade"] == 0
    assert _qtd(CODIGO_NOVO) == 0


def test_put_exige_autenticacao(client):
    resposta = client.put(
        f"/produto/{CODIGO_NOVO}", json={"nome": "Teste"}
    )
    assert resposta.status_code == 401


@pytest.mark.parametrize(
    "chave, dispositivo",
    [
        (CHAVE, ""),
        (CHAVE, "001122334455"),
        ("chave-dashboard-teste", ID_PLACA),
        ("chave-visualizador", ID_PLACA),
        ("chave-legada", ID_PLACA),
    ],
)
def test_put_rejeita_outros_clientes_e_dispositivos(client, chave, dispositivo):
    resposta = client.put(
        f"/produto/{CODIGO_NOVO}",
        headers={"X-API-Key": chave, "X-ESP32-ID": dispositivo},
        json={"nome": "Teste"},
    )
    assert resposta.status_code == 401
    assert _qtd(CODIGO_NOVO) is None


def test_put_bloqueado_sem_placa_cadastrada(client, monkeypatch):
    monkeypatch.setattr(settings, "ESP32_DEVICE_ID", "")
    assert _put(client, CODIGO_NOVO, {"nome": "Teste"}).status_code == 401
    assert _qtd(CODIGO_NOVO) is None


def test_credencial_compartilhada_entre_placa_e_dashboard_e_rejeitada(client, monkeypatch):
    monkeypatch.setattr(settings, "API_KEY_DASHBOARD", CHAVE)
    assert _put(client, CODIGO_NOVO, {"nome": "Teste"}).status_code == 401
    assert _qtd(CODIGO_NOVO) is None


def test_post_produto_exclusivo_do_dashboard(client):
    rota = f"/produto/{CODIGO_NOVO}"
    dados = {"nome": "Teste"}
    assert client.post(rota, headers=HEADERS_PLACA, json=dados).status_code == 403
    assert _qtd(CODIGO_NOVO) is None
    assert client.post(rota, headers={"X-API-Key": "chave-dashboard-teste"}, json=dados).status_code == 200
    assert _qtd(CODIGO_NOVO) == 1


def test_upload_aceita_visualizador_e_rejeita_placa_com_id_errado(client):
    arquivo = {"file": ("foto.jpg", _jpeg_miojo(), "image/jpeg")}
    for headers in ({"X-API-Key": CHAVE}, {"X-API-Key": CHAVE, "X-ESP32-ID": "001122334455"}):
        assert client.post("/upload", headers=headers, files=arquivo).status_code == 401
    visualizador = {"X-API-Key": "chave-visualizador"}
    assert client.post("/upload", headers=visualizador, files=arquivo).status_code == 200
    assert client.get("/estoque", headers=visualizador).status_code == 401


def test_put_valida_nome(client):
    assert _put(client, CODIGO_NOVO, {"marca": "Sem nome"}).status_code == 422
    assert _put(client, CODIGO_NOVO, {"nome": "   "}).status_code == 422
    assert _put(client, CODIGO_NOVO, {"nome": "Ok", "quantidade": -1}).status_code == 422
