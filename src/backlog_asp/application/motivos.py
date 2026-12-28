"""Motivo del backlog automático: se decide una vez, con los datos del día en que entra el caso, y queda congelado.

Se evalúa cuando el inventario, Open Orders y KGB cargados son del día en que entró el caso o posteriores (y hay TSL y
tabla ABCNO). Si a la parte le correspondía estar (TSL mayor que 0), no hay unidades y no aparece en Open Orders ni en
tránsito, queda como «Posible Miss»: sin motivo, para que lo decida una persona. Nunca cambia un motivo ya puesto.
«Sin faltante» (había unidad para el caso) no es un motivo: si el caso sigue abierto se vuelve a evaluar en cada carga, porque la
unidad pudo irse a otro caso y la línea quedaría sin Missed Reason para siempre.
"""
from collections import Counter

from ..domain.calendario import d, fmt
from ..domain.casos import POSIBLE_MISS, SIN_FALTANTE
from . import contexto
from .auditoria import audit, now_iso


NECESARIOS = {"inventario": "Inventario propio", "openorders": "Open Orders", "kgb": "KGB"}


def _fechas(conn) -> dict:
    return {r["kind"]: r["m"] for r in conn.execute("SELECT kind, MAX(file_date) m FROM loads GROUP BY kind")}


def sin_evaluar(conn, ctx, casos: list) -> str | None:
    """Aviso: líneas sin motivo que el sistema no ha podido evaluar, y qué archivo les falta."""
    fechas = _fechas(conn)
    faltan = [n for k, n in (*NECESARIOS.items(), ("tsl", "TSL"), ("abcno", "ABCNO")) if not fechas.get(k)]
    esperan = [c for c in casos if c["pendiente"] and not c.get("motivo") and c.get("motivo_auto") in (None, SIN_FALTANTE)]
    if faltan:
        return f"{len(esperan)} líneas sin motivo no se evalúan solas: falta cargar {', '.join(faltan)}." if esperan else None
    corte = min(fechas[k] for k in NECESARIOS)[:10]
    esperan = [c for c in esperan if (c.get("first_seen") or "9999")[:10] > corte]
    if not esperan:
        return None
    entro = max((c.get("first_seen") or "9999")[:10] for c in esperan)
    viejos = [f"{n} (el cargado es del {fmt(d(fechas[k]))})" for k, n in NECESARIOS.items() if fechas[k][:10] < entro]
    return f"{len(esperan)} líneas esperan el motivo automático: cargue un archivo más reciente de {', '.join(viejos)}."


def clasificar(conn, user) -> dict:
    fechas = _fechas(conn)
    if not all(fechas.get(k) for k in ("inventario", "openorders", "kgb", "tsl", "abcno")):
        return {}
    corte = min(fechas[k] for k in ("inventario", "openorders", "kgb"))[:10]
    conteo = Counter()
    for c in contexto.load_cases(conn, contexto.Context(conn)):
        if not c["pendiente"] or c.get("motivo") or c.get("motivo_auto") not in (None, SIN_FALTANTE) or (c.get("first_seen") or "9999")[:10] > corte:
            continue
        motivo = c["motivo_sugerido"]
        resultado = POSIBLE_MISS if c["posible_miss"] else motivo or SIN_FALTANTE
        if resultado == c.get("motivo_auto"):
            continue
        conn.defer("UPDATE cases SET motivo=?, motivo_auto=?, motivo_auto_at=?, motivo_auto_razon=? WHERE key_notif=?",
                   (motivo, resultado, now_iso(), (c["motivo_razon"] or "")[:250], c["key_notif"]))
        conteo[resultado] += 1
    if conteo:
        audit(conn, user, "motivo_automatico", None, dict(conteo))
    return dict(conteo)
