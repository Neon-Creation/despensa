"""Copia um banco local para um PostgreSQL vazio."""

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path

from api.config import settings
from api.services.database import CAMPOS_PRODUTO, bloquear_escritas, get_db, inicializar_banco

CAMPOS_LEITURA = "id, sessao, timestamp, codigo, produto_nome, acao, quantidade_apos, lido, origem, mensagem"


def _copiar_tabela(origem, destino, tabela: str, campos: str) -> tuple[int, int]:
    colunas = {linha["name"] for linha in origem.execute(f"PRAGMA table_info({tabela})")}
    if not colunas:
        return 0, 0

    nomes = campos.split(", ")
    # Bancos de versões antigas podem ainda não ter foto_url ou origem.
    selecao = ", ".join(nome if nome in colunas else f"NULL AS {nome}" for nome in nomes)
    parametros = ", ".join(f":{nome}" for nome in nomes)
    inserir = f"INSERT INTO {tabela} ({campos}) VALUES ({parametros})"
    total = ultimo_id = 0
    for linha in origem.execute(f"SELECT {selecao} FROM {tabela}"):
        destino.execute(inserir, dict(linha))
        total += 1
        if tabela == "leituras":
            ultimo_id = max(ultimo_id, linha["id"])
    return total, ultimo_id


def migrar(caminho: Path) -> tuple[int, int]:
    if not settings.DATABASE_URL:
        raise ValueError("Configure DATABASE_URL com a conexão PostgreSQL de destino.")

    uri = f"{caminho.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as origem:
        origem.row_factory = sqlite3.Row
        origem.execute("BEGIN")
        if not origem.execute("PRAGMA table_info(produtos)").fetchone():
            raise ValueError("O arquivo SQLite não contém a tabela produtos.")

        inicializar_banco()
        with get_db() as destino:
            bloquear_escritas(destino)
            ocupacao = destino.execute("""
                SELECT EXISTS (SELECT 1 FROM produtos UNION ALL SELECT 1 FROM leituras) AS ocupado
            """).fetchone()
            if ocupacao["ocupado"]:
                raise ValueError("O PostgreSQL já tem dados. Use um banco de destino vazio.")
            produtos, _ = _copiar_tabela(origem, destino, "produtos", CAMPOS_PRODUTO)
            leituras, ultimo_id = _copiar_tabela(origem, destino, "leituras", CAMPOS_LEITURA)
            if leituras:
                destino.execute(f"ALTER TABLE leituras ALTER COLUMN id RESTART WITH {ultimo_id + 1}")
    return produtos, leituras


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sqlite", type=Path, help="Caminho para o arquivo SQLite que será copiado.")
    args = parser.parse_args()
    try:
        produtos, leituras = migrar(args.sqlite)
    except (ValueError, sqlite3.Error) as erro:
        parser.exit(1, f"{erro}\n")
    print(f"Importação concluída. Produtos: {produtos}. Leituras: {leituras}.")


if __name__ == "__main__":
    main()
