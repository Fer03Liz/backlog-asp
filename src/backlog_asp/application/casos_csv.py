"""Celdas seguras para los CSV que se abren en Excel."""


def celda(v) -> str:
    """Evita inyección de fórmulas."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s
