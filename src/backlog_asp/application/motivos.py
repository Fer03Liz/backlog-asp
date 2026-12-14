"""Motivo del backlog automático: se decide una vez, con los datos del día en que entra el caso, y queda congelado.

Se evalúa cuando el inventario, Open Orders y KGB cargados son del día en que entró el caso o posteriores (y hay TSL y
tabla ABCNO). Si a la parte le correspondía estar (TSL mayor que 0), no hay unidades y no aparece en Open Orders ni en
tránsito, queda como «Posible Miss»: sin motivo, para que lo decida una persona. Nunca cambia un motivo ya puesto.
"""
from collections import Counter

from ..domain.casos import POSIBLE_MISS, SIN_FALTANTE
from . import contexto
from .auditoria import audit, now_iso


def clasificar(conn, user) -> dict:
    fechas = {r["kind"]: r["m"] for r in conn.execute("SELECT kind, MAX(file_date) m FROM loads GROUP BY kind")}
    if not all(fechas.get(k) for k in ("inventario", "openorders", "kgb", "tsl", "abcno")):
        return {}
    corte = min(fechas[k] for k in ("inventario", "openorders", "kgb"))[:10]
    conteo = Counter()
    for c in contexto.load_cases(conn, contexto.Context(conn)):
        if not c["pendiente"] or c.get("motivo") or c.get("motivo_auto") or (c.get("first_seen") or "9999")[:10] > corte:
            continue
        motivo = c["motivo_sugerido"]
        resultado = POSIBLE_MISS if c["posible_miss"] else motivo or SIN_FALTANTE
        conn.defer("UPDATE cases SET motivo=?, motivo_auto=?, motivo_auto_at=?, motivo_auto_razon=? WHERE key_notif=?",
                   (motivo, resultado, now_iso(), (c["motivo_razon"] or "")[:250], c["key_notif"]))
        conteo[resultado] += 1
    if conteo:
        audit(conn, user, "motivo_automatico", None, dict(conteo))
    return dict(conteo)
