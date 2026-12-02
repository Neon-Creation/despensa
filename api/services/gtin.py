"""Validação e comparação de códigos GTIN lidos ou retornados por catálogos."""

from __future__ import annotations

import re


def gtin_normalizado(codigo: object) -> str | None:
    """Retorna o GTIN de 14 posições quando formato e dígito são válidos."""
    if type(codigo) is int:
        codigo = str(codigo).zfill(14)
    if not isinstance(codigo, str) or not re.fullmatch(
        r"[0-9]{8}|[0-9]{12,14}", codigo
    ):
        return None
    if not int(codigo):
        return None
    soma = sum(
        int(n) * (3 if i % 2 == 0 else 1) for i, n in enumerate(reversed(codigo[:-1]))
    )
    return codigo.zfill(14) if (soma + int(codigo[-1])) % 10 == 0 else None


def codigos_equivalentes(codigo: str) -> list[str]:
    normalizado = gtin_normalizado(codigo)
    if normalizado is None:
        return []
    return [
        normalizado[-tamanho:]
        for tamanho in (8, 12, 13, 14)
        if normalizado[-tamanho:] != codigo
        and normalizado[:-tamanho] == "0" * (14 - tamanho)
    ]
