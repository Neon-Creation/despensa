"""Acesso ao SQLite usado pela API."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from api.config import settings
from api.schemas import ProdutoSugestao
from api.services.gtin import codigos_equivalentes

CAMPOS_PRODUTO = "codigo, nome, marca, conteudo, quantidade, foto_url, origem"


@contextmanager
def get_db():
    """Abre o banco em WAL e migra de forma segura bancos de versões anteriores."""
    conn = sqlite3.connect(settings.DATABASE_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS produtos (
                codigo TEXT PRIMARY KEY,
                nome TEXT NOT NULL,
                marca TEXT,
                conteudo TEXT,
                foto_url TEXT,
                quantidade INTEGER NOT NULL DEFAULT 1,
                origem TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS leituras (
                id INTEGER PRIMARY KEY,
                sessao TEXT UNIQUE,
                timestamp TEXT NOT NULL,
                codigo TEXT,
                produto_nome TEXT,
                acao TEXT NOT NULL,
                quantidade_apos INTEGER,
                lido INTEGER NOT NULL,
                origem TEXT,
                mensagem TEXT
            )
        """)

        migration = {"foto_url", "origem"}
        colunas = {row[1] for row in conn.execute("PRAGMA table_info(produtos)")}
        if migration - colunas:
            conn.execute("BEGIN IMMEDIATE")
            colunas = {row[1] for row in conn.execute("PRAGMA table_info(produtos)")}
            for coluna in sorted(migration - colunas):
                conn.execute(f"ALTER TABLE produtos ADD COLUMN {coluna} TEXT")
            conn.commit()
        yield conn
    finally:
        conn.close()


def health_check_db() -> bool:
    """Retorna True se o banco estiver acessível."""
    try:
        with get_db() as conn:
            conn.execute("SELECT 1")
        return True
    except sqlite3.Error:
        return False


def _localizar_produtos(conn, codigo: str) -> list[sqlite3.Row]:
    produto = conn.execute(
        "SELECT codigo, nome, quantidade, origem FROM produtos WHERE codigo = ?",
        (codigo,),
    ).fetchone()
    if produto is not None:
        return [produto]
    equivalentes = codigos_equivalentes(codigo)
    if not equivalentes:
        return []
    marcadores = ",".join("?" for _ in equivalentes)
    return conn.execute(
        f"SELECT codigo, nome, quantidade, origem FROM produtos WHERE codigo IN ({marcadores})",
        equivalentes,
    ).fetchall()


def tem_cadastro_para_leitura(codigo: str) -> bool:
    with get_db() as conn:
        return bool(_localizar_produtos(conn, codigo))


def obter_leitura_sessao(sessao: str) -> dict | None:
    with get_db() as conn:
        leitura = conn.execute(
            "SELECT * FROM leituras WHERE sessao = ?", (sessao,)
        ).fetchone()
        return dict(leitura) if leitura else None


def _aplicar_leitura(
    conn, codigo: str, sugestao: ProdutoSugestao | None, mensagem_busca: str | None
) -> tuple[str, str, sqlite3.Row | None, str | None]:
    produtos = _localizar_produtos(conn, codigo)
    if len(produtos) > 1:
        return codigo, "ambiguo", None, "Há mais de um cadastro para este GTIN"
    if not produtos and sugestao and sugestao.encontrado and sugestao.nome:
        produto = conn.execute(
            """
            INSERT INTO produtos (codigo, nome, marca, conteudo, foto_url, quantidade, origem)
            VALUES (?, ?, ?, ?, ?, 1, ?)
            RETURNING nome, quantidade, origem
            """,
            (codigo, sugestao.nome, sugestao.marca, sugestao.conteudo, sugestao.foto_url, sugestao.origem),
        ).fetchone()
        return codigo, "cadastrado_automaticamente", produto, None
    if not produtos:
        return (
            codigo,
            "nao_cadastrado",
            None,
            mensagem_busca or "Produto não cadastrado. Preencha os dados no dashboard.",
        )

    codigo = produtos[0]["codigo"]
    contado = conn.execute(
        """
        UPDATE produtos SET quantidade = quantidade + 1 WHERE codigo = ?
        RETURNING nome, quantidade, origem
        """,
        (codigo,),
    ).fetchone()
    return codigo, "contado", contado, None


def registrar_leitura(
    *, sessao: str | None, codigo: str | None, motivo: str | None, mensagem: str | None,
    sugestao: ProdutoSugestao | None = None,
) -> tuple[dict, bool]:
    """Persiste resultado e contagem na mesma transação e permite repetir a resposta."""
    with get_db() as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if sessao:
            existente = conn.execute(
                "SELECT * FROM leituras WHERE sessao = ?", (sessao,)
            ).fetchone()
            if existente:
                return dict(existente), False

        produto = None
        if codigo is not None and motivo is None:
            codigo, motivo, produto, mensagem = _aplicar_leitura(conn, codigo, sugestao, mensagem)
        leitura = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "codigo": codigo if motivo != "ambiguo" else None,
            "produto_nome": produto["nome"] if produto else None,
            "acao": motivo,
            "quantidade_apos": produto["quantidade"] if produto else None,
            "lido": motivo in ("contado", "cadastrado_automaticamente", "nao_cadastrado"),
            "origem": produto["origem"] if produto else None,
            "mensagem": mensagem,
        }
        conn.execute(
            """
            INSERT INTO leituras (
                sessao, timestamp, codigo, produto_nome, acao, quantidade_apos, lido, origem, mensagem
            ) VALUES (:sessao, :timestamp, :codigo, :produto_nome, :acao, :quantidade_apos, :lido, :origem, :mensagem)
            """,
            {"sessao": sessao, **leitura},
        )
        return leitura, True


def listar_leituras(limit: int, offset: int) -> list[dict]:
    with get_db() as conn:
        linhas = conn.execute(
            """
            SELECT id, timestamp, codigo, produto_nome, acao, quantidade_apos, lido, origem
            FROM leituras ORDER BY id DESC LIMIT ? OFFSET ?
            """,
            (limit, offset),
        )
        return [dict(linha) for linha in linhas]


def upsert_produto(
    codigo: str,
    nome: str,
    marca: str | None = None,
    conteudo: str | None = None,
    foto_url: str | None = None,
    quantidade: int | None = None,
    *,
    origem: str | None = None,
    alterar_origem: bool = False,
) -> dict:
    """Salva metadados, mantendo a quantidade atual quando não for informada."""
    with get_db() as conn, conn:
        linha = conn.execute(
            f"""
            INSERT INTO produtos (codigo, nome, marca, conteudo, foto_url, quantidade, origem)
            VALUES (:codigo, :nome, :marca, :conteudo, :foto_url, COALESCE(:quantidade, 1), :origem)
            ON CONFLICT(codigo) DO UPDATE SET
                nome = excluded.nome, marca = excluded.marca, conteudo = excluded.conteudo,
                foto_url = excluded.foto_url, quantidade = COALESCE(:quantidade, produtos.quantidade),
                origem = CASE WHEN :alterar_origem THEN excluded.origem ELSE produtos.origem END
            RETURNING {CAMPOS_PRODUTO}
            """,
            {
                "codigo": codigo.strip(),
                "nome": nome,
                "marca": marca,
                "conteudo": conteudo,
                "foto_url": foto_url,
                "quantidade": quantidade,
                "origem": origem,
                "alterar_origem": alterar_origem,
            },
        ).fetchone()
        return dict(linha)


def listar_todos_produtos() -> list[dict]:
    """Retorna todos os produtos ordenados por nome."""
    with get_db() as conn:
        linhas = conn.execute(f"SELECT {CAMPOS_PRODUTO} FROM produtos ORDER BY nome")
        return [dict(linha) for linha in linhas]


def buscar_produto_por_codigo(codigo: str) -> dict | None:
    """Retorna o produto cadastrado com o código informado."""
    with get_db() as conn:
        linha = conn.execute(
            f"SELECT {CAMPOS_PRODUTO} FROM produtos WHERE codigo = ?", (codigo,)
        ).fetchone()
        return dict(linha) if linha else None


def excluir_produto_por_codigo(codigo: str) -> bool:
    """Remove o registro de estoque e preserva as leituras associadas."""
    with get_db() as conn, conn:
        resultado = conn.execute("DELETE FROM produtos WHERE codigo = ?", (codigo,))
        return resultado.rowcount > 0
