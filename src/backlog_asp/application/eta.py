"""ETA Ingram: la fecha que se comunica a Apple, a las tiendas y en pantalla.

- Toda línea pendiente tiene una, siempre hoy o después y en día hábil.
- Queda fija en `cases.eta_ingram`: no se corre sola cada día. Solo cambia si venció, si la guía llega después de lo prometido
  o si una persona cambia la fecha de despacho.
- Todo cambio lleva su causa (`eta_causa`, catálogo CAUSAS_ETA). Cuando la fecha la mueve el sistema, la causa sale del punto en
  que va el caso y la persona la puede corregir; cuando la atrasa una persona, es obligatoria.
"""
from datetime import timedelta

from ..domain.calendario import d, fmt, iso
from ..domain.casos import CEVA
from ..domain.catalogos import ETA_ADELANTADA
from .auditoria import audit
from .correos import grupo_tienda, parametros_tienda

SIN_CAMBIO = (None, "", "Mantener", "In Transit")
SISTEMA = {"id": None, "username": "sistema"}


def _solucion(c) -> str | None:
    """La solución que manda: la del reemplazo, la propuesta por el equipo o la de Apple."""
    if c.get("aprobacion_cliente"):
        return c["aprobacion_cliente"]
    p = c.get("propuesta")
    return p if p not in (None, "", "Mantener") else c.get("option_jenny")


def en_bodega(c) -> bool:
    """La pieza está en Ingram: unidad asignada del inventario o caso en «Recibido». Tener fecha de recepción no basta: se ha
    registrado en casos cuya guía sigue en tránsito."""
    return bool(c.get("inventario")) or c.get("estado") == "Recibido"


def _piso(c, ctx):
    """Primer día en que se puede despachar lo que viene en una guía que aún no llega; None si no depende de una guía."""
    edd = d(c.get("kgb_edd"))
    if (c.get("option_jenny") == "In Transit" and c.get("propuesta") in SIN_CAMBIO and not en_bodega(c)
            and c.get("kgb_match") in ("guia_parte", "guia_sustituto") and edd and edd >= ctx.today):
        return ctx.cal.next_business_after(edd)
    return None


def _estimada(c, ctx) -> tuple:
    lim = d(c.get("limite_fr"))
    if lim and lim >= ctx.today:
        return ctx.cal.first_business_from(lim), "apple"
    if c.get("llegada_fuente") in ("KGB (guía)", "Compra CEVA", "Compra Miami") and not c.get("llegada_vencida") and c.get("despacho_posible"):
        return d(c["despacho_posible"]), "transito"
    sol = _solucion(c)
    if sol in ("WUR", "Sustituto"):                       # lo que se responde más rápido
        return ctx.cal.add_business_days(ctx.today, 2), "sin_eta"
    if sol in ("FG", "OH", "CEVA Colombia"):              # máximo 5 días
        f = ctx.today + timedelta(days=5)
        while not ctx.cal.is_business(f):
            f -= timedelta(days=1)
        return max(f, ctx.cal.first_business_from(ctx.today)), "sin_eta"
    return ctx.cal.add_business_days(ctx.today, int(ctx.settings.get("eta_sin_fecha_dias", "10"))), "sin_eta"


def _nueva(c, ctx, transito, horizonte) -> tuple:
    """(fecha, tipo) que corresponde hoy, sin mirar la que ya se había prometido."""
    if c.get("despacho_comprometido"):
        f, tipo = d(c["fecha_despacho"]), "comprometida"
    elif c.get("fecha_cliente") and not c.get("reemplazo_pendiente") and (en_bodega(c) or (c.get("llegada_fuente") != "Recibido"
                                                     and grupo_tienda(c, ctx, transito, horizonte) == "fecha")):
        f, tipo = d(c["fecha_cliente"]), "despacho"
    else:
        f, tipo = _estimada(c, ctx)
    piso = _piso(c, ctx)
    if piso and piso > f:
        f, tipo = piso, "transito"
    f = ctx.cal.first_business_from(max(f, ctx.today))
    if tipo != "comprometida" and iso(f) != c.get("eta_jenny"):      # si no es la fecha de Apple, nunca hoy ni mañana
        f = max(f, ctx.cal.first_business_from(ctx.today + timedelta(days=2)))
    return f, tipo


def causa_sugerida(c, ctx) -> tuple:
    """(causa, detalle) del atraso según el punto en que va el caso."""
    if c.get("aprobacion_cliente"):
        if c.get("estado") == "En cotización":
            return "La cotización se demoró", None
        if c.get("aprobacion_kam") != "Aprobada":
            return "La ACM se demoró en aprobar", None
        if c.get("confirmacion_cliente") == "Pendiente":
            return "El cliente se demoró en confirmar", None
        if c.get("apple_enviado") and not c.get("css_linea"):
            return "ALAC se demoró en responder", f"Correo a ALAC del {fmt(d(c['apple_enviado']))}, sin respuesta."
    compra = c.get("compra_miami") or {}
    if compra:
        return ("CEVA se demoró en despachar", None) if compra.get("proveedor") == CEVA else ("Miami se demoró en despachar", None)
    if en_bodega(c):
        return "Ingram se demoró en despachar", None
    sol = _solucion(c)
    if sol in ("FG", "OH", "CEVA Colombia"):
        return "La compra se demoró", None
    if sol == "Miami":
        return "Miami se demoró en despachar", None
    evento = (c.get("kgb_evento") or "").lower()
    if "custom" in evento or "aduana" in evento:
        return "Demora en aduana", None
    if _piso(c, ctx):
        return "La guía llega después de lo previsto", f"Llegada según el KGB: {fmt(d(c['kgb_edd']))}."
    if c.get("option_jenny") in ("To be Defined", "Refund"):
        return "Apple no ha definido la solución", None
    if c.get("pedida_apple") or sol == "In Transit":
        return "Apple se demoró en despachar", None
    return "Ingram se demoró en despachar" if sol == "Sustituto" else "La compra se demoró", None


def con_eta(casos: list, ctx) -> list:
    """Deja en cada caso `eta_ingram` y `eta_tipo`. Si la prometida ya no sirve, pone la nueva con su causa y marca
    `eta_por_guardar` (la fecha que había) para que `guardar` la escriba."""
    transito, horizonte = parametros_tienda(ctx)
    hoy = iso(ctx.today)
    for c in casos:
        if not c["pendiente"]:
            c["eta_tipo"] = None
            continue
        guardada = c.get("eta_ingram")
        nueva, tipo = _nueva(c, ctx, transito, horizonte)
        nueva = iso(nueva)
        piso = _piso(c, ctx)
        if (guardada and guardada >= hoy and ctx.cal.is_business(d(guardada))
                and (c.get("eta_manual") or not piso or d(guardada) >= piso)):
            c["eta_tipo"] = "comprometida" if guardada == c.get("fecha_despacho") else tipo
            continue
        antes = guardada or c.get("fecha_despacho") or c.get("fecha_comunicada")
        c.update(eta_ingram=nueva, eta_tipo=tipo, eta_por_guardar=guardada or "", eta_manual=0)
        if antes and antes != nueva:
            causa, detalle = causa_sugerida(c, ctx) if nueva > antes else (ETA_ADELANTADA, None)
            c.update(eta_anterior=antes, eta_causa=causa, eta_detalle=detalle, eta_cambio_at=hoy, eta_movida=True)
    return casos


CAMPOS = ("eta_ingram", "eta_anterior", "eta_causa", "eta_detalle", "eta_cambio_at", "eta_manual")


def guardar(conn, casos: list) -> int:
    """Escribe las ETA nuevas. No pisa la que alguien haya puesto mientras tanto."""
    n = 0
    for c in casos:
        if "eta_por_guardar" not in c:
            continue
        conn.defer(f"UPDATE cases SET {', '.join(f'{k}=?' for k in CAMPOS)} WHERE key_notif=? AND ISNULL(eta_ingram, '')=?",
                   (*[c.get(k) for k in CAMPOS], c["key_notif"], c["eta_por_guardar"]))
        if c.get("eta_movida"):
            audit(conn, SISTEMA, "case_update", c["key_notif"], {
                "eta_ingram": {"antes": c["eta_anterior"], "ahora": c["eta_ingram"]},
                "eta_causa": {"antes": None, "ahora": c["eta_causa"]}, "origen": c.get("eta_detalle") or "ajuste automático"})
        n += 1
    return n
