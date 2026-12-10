"""Baixas por leitura: resultado, limite zero e repetição segura."""

import sqlite3

from api.config import settings
from api.services import scanner
from api.services.database import get_db

CODIGO = "7891079013373"
CHAVE = {"X-API-Key": "chave-teste-123"}


def enviar(client, sessao, operacao="retirada"):
    return client.post(
        "/upload", headers=CHAVE,
        data={"sessao": sessao, "operacao": operacao},
        files={"file": ("foto.jpg", b"imagem", "image/jpeg")},
    )


def quantidade():
    with sqlite3.connect(settings.DATABASE_PATH) as conn:
        return conn.execute("SELECT quantidade FROM produtos WHERE codigo = ?", (CODIGO,)).fetchone()[0]


def test_retirada_uma_vez_e_estoque_zerado(client, monkeypatch):
    monkeypatch.setattr(scanner, "_ler_codigo", lambda _: (CODIGO, None, None))
    primeira = enviar(client, "retirada-1")
    assert primeira.status_code == 200
    assert primeira.json()["acao"] == "retirado"
    assert primeira.json()["quantidade"] == 0
    assert quantidade() == 0

    repetida = enviar(client, "retirada-1")
    assert repetida.json() == primeira.json()
    assert quantidade() == 0

    zerado = enviar(client, "retirada-2")
    assert zerado.json()["motivo"] == "estoque_zerado"
    assert zerado.json()["acao"] == "erro"
    assert quantidade() == 0
    historico = client.get("/leituras", headers={"X-API-Key": "chave-dashboard-teste"}).json()
    assert [linha["acao"] for linha in historico] == ["estoque_zerado", "retirado"]


def test_retirada_produto_ausente_nao_cria_cadastro(client, monkeypatch):
    monkeypatch.setattr(scanner, "_ler_codigo", lambda _: ("7899999999999", None, None))
    resposta = enviar(client, "retirada-ausente")
    assert resposta.status_code == 200
    assert resposta.json()["motivo"] == "retirada_nao_cadastrado"
    assert resposta.json()["acao"] == "erro"
    assert client.get("/estoque", headers=CHAVE).json()["total"] == 1


def test_sessao_de_entrada_nao_pode_ser_reutilizada_para_retirada(client, monkeypatch):
    monkeypatch.setattr(scanner, "_ler_codigo", lambda _: (CODIGO, None, None))
    assert enviar(client, "mesma-sessao", "entrada").json()["acao"] == "contado"
    assert enviar(client, "mesma-sessao").status_code == 409
    assert quantidade() == 2


def test_operacao_invalida_rejeitada(client):
    assert enviar(client, "invalida", "outra").status_code == 422


def test_retirada_exige_sessao(client):
    resposta = client.post(
        "/upload", headers=CHAVE, data={"operacao": "retirada"},
        files={"file": ("foto.jpg", b"imagem", "image/jpeg")},
    )
    assert resposta.status_code == 422


def test_migracao_preserva_sessao_antiga_como_entrada(tmp_path, monkeypatch):
    caminho = tmp_path / "legado.db"
    with sqlite3.connect(caminho) as conn:
        conn.execute(
            "CREATE TABLE leituras (id INTEGER PRIMARY KEY, sessao TEXT UNIQUE, timestamp TEXT NOT NULL, "
            "codigo TEXT, produto_nome TEXT, acao TEXT NOT NULL, quantidade_apos INTEGER, "
            "lido INTEGER NOT NULL, origem TEXT, mensagem TEXT)"
        )
        conn.execute(
            "INSERT INTO leituras (sessao, timestamp, acao, lido) VALUES ('antiga', '2026-01-01', 'sem_codigo', 0)"
        )
    monkeypatch.setattr(settings, "DATABASE_PATH", str(caminho))
    with get_db() as conn:
        assert conn.execute("SELECT operacao FROM leituras WHERE sessao = 'antiga'").fetchone()[0] == "entrada"
